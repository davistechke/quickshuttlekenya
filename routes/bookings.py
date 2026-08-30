from flask import Blueprint, g, jsonify, request

from db.database import get_db, row_to_dict, rows_to_list
from lib import payhero
from lib.refs import gen_ref
from middleware.auth import require_auth_blueprint

bp = Blueprint("bookings", __name__, url_prefix="/api/bookings")
require_auth_blueprint(bp)


# List bookings (optionally filter by trip_id or date)
@bp.get("")
def list_bookings():
    trip_id = request.args.get("trip_id")
    date = request.args.get("date")
    sql = """
        SELECT b.*, t.from_place, t.destination, t.departure_date, t.departure_time,
               v.car_model, v.number_plate, u.full_name as booked_by_name
        FROM bookings b
        JOIN trips t ON t.id = b.trip_id
        JOIN vehicles v ON v.id = t.vehicle_id
        LEFT JOIN users u ON u.id = b.booked_by
        WHERE 1=1
    """
    params = []
    # Staff/agents only see bookings on trips run by their own stage's vehicles.
    if g.user["role"] != "admin":
        sql += " AND v.stage_id = ?"
        params.append(g.user.get("stage_id"))
    if trip_id:
        sql += " AND b.trip_id = ?"
        params.append(trip_id)
    if date:
        sql += " AND t.departure_date = ?"
        params.append(date)
    sql += " ORDER BY b.created_at DESC"
    db = get_db()
    return jsonify(rows_to_list(db.execute(sql, params).fetchall()))


# Create a booking / order (physical/staff booking at the counter).
# customer_name, seat_number, trip_id (from_place/destination/fare/time come from the trip)
# payment_method: 'cash' (default) marks it paid immediately, or 'mpesa' sends an STK
# push to `phone` and leaves it pending until the customer completes payment.
@bp.post("")
def create_booking():
    body = request.get_json(silent=True) or {}
    trip_id = body.get("trip_id")
    customer_name = body.get("customer_name")
    phone = body.get("phone")
    seat_number = body.get("seat_number")
    fare_amount = body.get("fare_amount")
    payment_method = body.get("payment_method") or "cash"

    if not trip_id or not customer_name or not seat_number:
        return jsonify({"error": "trip_id, customer_name and seat_number are required"}), 400
    if payment_method not in ("cash", "mpesa"):
        return jsonify({"error": "payment_method must be cash or mpesa"}), 400
    if payment_method == "mpesa" and not phone:
        return jsonify({"error": "A phone number is required to send an M-Pesa prompt"}), 400

    db = get_db()
    trip = db.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
    if not trip:
        return jsonify({"error": "Trip not found"}), 404
    if trip["status"] == "cancelled":
        return jsonify({"error": "This trip is cancelled"}), 409

    if seat_number < 1 or seat_number > trip["total_seats"]:
        return jsonify({"error": f"Seat number must be between 1 and {trip['total_seats']}"}), 400

    taken = db.execute(
        "SELECT id FROM bookings WHERE trip_id = ? AND seat_number = ? AND payment_status != 'cancelled'",
        (trip_id, seat_number),
    ).fetchone()
    if taken:
        return jsonify({"error": f"Seat {seat_number} is already booked"}), 409

    fare = fare_amount if fare_amount is not None else trip["fare_amount"]
    payment_status = "pending" if payment_method == "mpesa" else "paid"
    booking_ref = gen_ref("CC")

    cur = db.execute(
        """INSERT INTO bookings
           (trip_id, customer_name, phone, seat_number, fare_amount, payment_status, payment_method,
            booked_by, booking_ref, boarding_place, source)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'staff')""",
        (
            trip_id,
            customer_name,
            phone or None,
            seat_number,
            fare,
            payment_status,
            payment_method,
            g.user["id"],
            booking_ref,
            trip["from_place"],
        ),
    )
    booking_id = cur.lastrowid
    db.commit()
    row = db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()

    if payment_method != "mpesa":
        return jsonify(row_to_dict(row)), 201

    try:
        stk = payhero.initiate_stk_push(
            amount=fare,
            phone=phone,
            customer_name=customer_name,
            reference_type="booking",
            reference_id=booking_id,
        )
        db.execute("UPDATE bookings SET checkout_request_id = ? WHERE id = ?", (stk["checkout_request_id"], booking_id))
        db.execute(
            """INSERT INTO payments (reference_type, reference_id, amount, phone, checkout_request_id, merchant_request_id)
               VALUES ('booking', ?, ?, ?, ?, ?)""",
            (booking_id, fare, phone, stk["checkout_request_id"], stk["merchant_request_id"]),
        )
        db.commit()
        row = db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
        result = dict(row)
        result["checkout_request_id"] = stk["checkout_request_id"]
        return jsonify(result), 201
    except Exception as err:  # noqa: BLE001 - PayHeroNotConfigured / PayHeroRequestError / network errors
        result = dict(row)
        result["payment_error"] = str(err)
        return jsonify(result), 202


# Resend an M-Pesa prompt for a staff booking that's still pending payment.
@bp.post("/<int:booking_id>/pay")
def pay_booking(booking_id):
    db = get_db()
    booking = db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    if not booking:
        return jsonify({"error": "Booking not found"}), 404
    if booking["payment_status"] == "paid":
        return jsonify({"error": "This booking is already paid"}), 409

    body = request.get_json(silent=True) or {}
    phone = body.get("phone") or booking["phone"]
    if not phone:
        return jsonify({"error": "A phone number is required"}), 400

    try:
        stk = payhero.initiate_stk_push(
            amount=booking["fare_amount"],
            phone=phone,
            customer_name=booking["customer_name"],
            reference_type="booking",
            reference_id=booking_id,
        )
        db.execute(
            "UPDATE bookings SET checkout_request_id = ?, payment_method = 'mpesa', phone = ? WHERE id = ?",
            (stk["checkout_request_id"], phone, booking_id),
        )
        db.execute(
            """INSERT INTO payments (reference_type, reference_id, amount, phone, checkout_request_id, merchant_request_id)
               VALUES ('booking', ?, ?, ?, ?, ?)""",
            (booking_id, booking["fare_amount"], phone, stk["checkout_request_id"], stk["merchant_request_id"]),
        )
        db.commit()
        return jsonify({"message": "Check the customer's phone to complete payment.", "checkout_request_id": stk["checkout_request_id"]})
    except Exception as err:  # noqa: BLE001
        return jsonify({"error": str(err)}), 502


# Mark a pending booking as paid in cash (front-desk confirmation).
@bp.patch("/<int:booking_id>/mark-cash")
def mark_cash_paid(booking_id):
    db = get_db()
    booking = db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    if not booking:
        return jsonify({"error": "Booking not found"}), 404
    db.execute(
        "UPDATE bookings SET payment_status = 'paid', payment_method = 'cash' WHERE id = ?",
        (booking_id,),
    )
    db.commit()
    row = db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    return jsonify(row_to_dict(row))


# Mark passenger as boarded / un-boarded
@bp.patch("/<int:booking_id>/board")
def board_booking(booking_id):
    body = request.get_json(silent=True) or {}
    db = get_db()
    booking = db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    if not booking:
        return jsonify({"error": "Booking not found"}), 404
    db.execute("UPDATE bookings SET boarded = ? WHERE id = ?", (1 if body.get("boarded") else 0, booking_id))
    db.commit()
    row = db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    return jsonify(row_to_dict(row))


# Cancel a booking (frees the seat)
@bp.patch("/<int:booking_id>/cancel")
def cancel_booking(booking_id):
    db = get_db()
    booking = db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    if not booking:
        return jsonify({"error": "Booking not found"}), 404
    db.execute("UPDATE bookings SET payment_status = 'cancelled' WHERE id = ?", (booking_id,))
    db.commit()
    return jsonify({"message": "Booking cancelled"})
