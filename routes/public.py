# Customer-facing routes. No login required — customers are identified by phone number
# and given a booking reference / parcel tracking code to look themselves up again.
import os

from flask import Blueprint, jsonify, request

from db.database import get_db, row_to_dict, rows_to_list
from lib import payhero
from lib.refs import gen_ref
from middleware.auth import optional_customer_id

bp = Blueprint("public", __name__, url_prefix="/api/public")


# ---------- CLIENT CONFIG (lets the frontend know which optional features, like
# "Continue with Google", are actually turned on for this deployment) ----------
@bp.get("/config")
def config():
    return jsonify({"google_client_id": os.environ.get("GOOGLE_CLIENT_ID") or None})


# ---------- STAGES (for boarding-place suggestions) ----------
@bp.get("/stages")
def list_stages():
    db = get_db()
    rows = db.execute("SELECT name, location FROM stages ORDER BY name ASC").fetchall()
    return jsonify(rows_to_list(rows))


# ---------- TRIP SEARCH ----------
@bp.get("/trips")
def search_trips():
    from_place = request.args.get("from")
    to_place = request.args.get("to")
    date = request.args.get("date")

    sql = """
        SELECT t.id, t.from_place, t.destination, t.departure_date, t.departure_time, t.fare_amount,
               t.total_seats, v.car_model, v.fleet_number,
               (SELECT COUNT(*) FROM bookings b WHERE b.trip_id = t.id AND b.payment_status NOT IN ('cancelled','failed')) AS seats_taken
        FROM trips t
        JOIN vehicles v ON v.id = t.vehicle_id
        WHERE t.status = 'scheduled'
    """
    params = []
    if from_place:
        sql += " AND t.from_place LIKE ?"
        params.append(f"%{from_place}%")
    if to_place:
        sql += " AND t.destination LIKE ?"
        params.append(f"%{to_place}%")
    if date:
        sql += " AND t.departure_date = ?"
        params.append(date)
    sql += " ORDER BY t.departure_date ASC, t.departure_time ASC"

    db = get_db()
    trips = [dict(r) for r in db.execute(sql, params).fetchall() if r["seats_taken"] < r["total_seats"]]
    return jsonify(trips)


# Trip detail + seat availability (no passenger names exposed publicly)
@bp.get("/trips/<int:trip_id>")
def trip_detail(trip_id):
    db = get_db()
    trip = db.execute(
        """
        SELECT t.id, t.from_place, t.destination, t.departure_date, t.departure_time, t.fare_amount,
               t.total_seats, t.status, v.car_model, v.fleet_number
        FROM trips t JOIN vehicles v ON v.id = t.vehicle_id WHERE t.id = ?
        """,
        (trip_id,),
    ).fetchone()
    if not trip:
        return jsonify({"error": "Trip not found"}), 404
    taken_seats = [
        r["seat_number"]
        for r in db.execute(
            "SELECT seat_number FROM bookings WHERE trip_id = ? AND payment_status NOT IN ('cancelled','failed')",
            (trip_id,),
        ).fetchall()
    ]
    result = dict(trip)
    result["takenSeats"] = taken_seats
    return jsonify(result)


# ---------- CUSTOMER TRIP BOOKING ----------
# Creates a pending booking, then kicks off an M-Pesa STK push. Seat is held (unique constraint)
# as soon as the row is created so two customers can't pay for the same seat at once.
@bp.post("/bookings")
def create_public_booking():
    body = request.get_json(silent=True) or {}
    trip_id = body.get("trip_id")
    customer_name = body.get("customer_name")
    phone = body.get("phone")
    gender = body.get("gender")
    seat_number = body.get("seat_number")
    boarding_place = body.get("boarding_place")

    if not trip_id or not customer_name or not phone or not gender or not seat_number:
        return jsonify({"error": "trip_id, customer_name, phone, gender and seat_number are required"}), 400
    if gender not in ("male", "female", "other"):
        return jsonify({"error": "gender must be male, female or other"}), 400

    db = get_db()
    trip = db.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
    if not trip:
        return jsonify({"error": "Trip not found"}), 404
    if trip["status"] != "scheduled":
        return jsonify({"error": "This trip is no longer accepting bookings"}), 409
    if seat_number < 1 or seat_number > trip["total_seats"]:
        return jsonify({"error": f"Seat number must be between 1 and {trip['total_seats']}"}), 400

    taken = db.execute(
        "SELECT id FROM bookings WHERE trip_id = ? AND seat_number = ? AND payment_status NOT IN ('cancelled','failed')",
        (trip_id, seat_number),
    ).fetchone()
    if taken:
        return jsonify({"error": f"Seat {seat_number} was just taken — pick another seat"}), 409

    booking_ref = gen_ref("CC")
    customer_id = optional_customer_id()
    cur = db.execute(
        """
        INSERT INTO bookings (trip_id, customer_name, phone, gender, seat_number, fare_amount, payment_status, boarding_place, source, booking_ref, customer_id)
        VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, 'customer', ?, ?)
        """,
        (
            trip_id,
            customer_name,
            phone,
            gender,
            seat_number,
            trip["fare_amount"],
            boarding_place or trip["from_place"],
            booking_ref,
            customer_id,
        ),
    )
    booking_id = cur.lastrowid
    db.commit()

    try:
        stk = payhero.initiate_stk_push(
            amount=trip["fare_amount"],
            phone=phone,
            customer_name=customer_name,
            reference_type="booking",
            reference_id=booking_id,
        )
        db.execute(
            "UPDATE bookings SET checkout_request_id = ?, payment_method = ? WHERE id = ?",
            (stk["checkout_request_id"], "mpesa", booking_id),
        )
        db.execute(
            """
            INSERT INTO payments (reference_type, reference_id, amount, phone, checkout_request_id, merchant_request_id)
            VALUES ('booking', ?, ?, ?, ?, ?)
            """,
            (booking_id, trip["fare_amount"], phone, stk["checkout_request_id"], stk["merchant_request_id"]),
        )
        db.commit()
        return jsonify(
            {
                "booking_ref": booking_ref,
                "booking_id": booking_id,
                "checkout_request_id": stk["checkout_request_id"],
                "message": "Check your phone and enter your M-Pesa PIN to complete payment.",
            }
        ), 201
    except Exception as err:  # noqa: BLE001 - PayHeroNotConfigured / PayHeroRequestError / network errors
        # Booking stays "pending" — seat is held but unpaid; staff can see it and follow up,
        # or the customer can retry payment from the receipt/status page.
        return jsonify(
            {
                "booking_ref": booking_ref,
                "booking_id": booking_id,
                "payment_error": str(err),
                "message": "Seat reserved, but we could not reach M-Pesa right now. You can retry payment.",
            }
        ), 202


# Retry payment for an existing pending booking
@bp.post("/bookings/<ref>/pay")
def retry_booking_payment(ref):
    db = get_db()
    booking = db.execute("SELECT * FROM bookings WHERE booking_ref = ?", (ref,)).fetchone()
    if not booking:
        return jsonify({"error": "Booking not found"}), 404
    if booking["payment_status"] == "paid":
        return jsonify({"error": "This booking is already paid"}), 409

    body = request.get_json(silent=True) or {}
    phone = body.get("phone") or booking["phone"]
    try:
        stk = payhero.initiate_stk_push(
            amount=booking["fare_amount"],
            phone=phone,
            customer_name=booking["customer_name"],
            reference_type="booking",
            reference_id=booking["id"],
        )
        db.execute(
            "UPDATE bookings SET checkout_request_id = ?, payment_method = ?, payment_status = ?, phone = ? WHERE id = ?",
            (stk["checkout_request_id"], "mpesa", "pending", phone, booking["id"]),
        )
        db.execute(
            """
            INSERT INTO payments (reference_type, reference_id, amount, phone, checkout_request_id, merchant_request_id)
            VALUES ('booking', ?, ?, ?, ?, ?)
            """,
            (booking["id"], booking["fare_amount"], phone, stk["checkout_request_id"], stk["merchant_request_id"]),
        )
        db.commit()
        return jsonify({"message": "Check your phone to complete payment.", "checkout_request_id": stk["checkout_request_id"]})
    except Exception as err:  # noqa: BLE001
        return jsonify({"error": str(err)}), 502


# Receipt / status lookup by booking ref
@bp.get("/bookings/<ref>")
def booking_receipt(ref):
    db = get_db()
    booking = db.execute(
        """
        SELECT b.*, t.from_place, t.destination, t.departure_date, t.departure_time, t.fare_amount as trip_fare,
               v.car_model, v.number_plate
        FROM bookings b JOIN trips t ON t.id = b.trip_id JOIN vehicles v ON v.id = t.vehicle_id
        WHERE b.booking_ref = ?
        """,
        (ref,),
    ).fetchone()
    if not booking:
        return jsonify({"error": "Booking not found"}), 404
    return jsonify(row_to_dict(booking))


# ---------- PARCEL BOOKING ----------
@bp.post("/parcels")
def create_public_parcel():
    body = request.get_json(silent=True) or {}
    required = ["sender_name", "sender_phone", "receiver_name", "receiver_phone", "pickup_place", "destination", "fare_amount"]
    if any(not body.get(f) for f in required):
        return jsonify(
            {"error": "sender_name, sender_phone, receiver_name, receiver_phone, pickup_place, destination and fare_amount are required"}
        ), 400

    db = get_db()
    tracking_code = gen_ref("PCL")
    customer_id = optional_customer_id()
    cur = db.execute(
        """
        INSERT INTO parcels (tracking_code, sender_name, sender_phone, receiver_name, receiver_phone,
          pickup_place, destination, description, fare_amount, payment_status, status, customer_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 'booked', ?)
        """,
        (
            tracking_code,
            body["sender_name"],
            body["sender_phone"],
            body["receiver_name"],
            body["receiver_phone"],
            body["pickup_place"],
            body["destination"],
            body.get("description") or None,
            body["fare_amount"],
            customer_id,
        ),
    )
    parcel_id = cur.lastrowid
    db.execute(
        "INSERT INTO parcel_events (parcel_id, status, note) VALUES (?, 'booked', 'Parcel booked online, awaiting payment')",
        (parcel_id,),
    )
    db.commit()

    try:
        stk = payhero.initiate_stk_push(
            amount=body["fare_amount"],
            phone=body["sender_phone"],
            customer_name=body["sender_name"],
            reference_type="parcel",
            reference_id=parcel_id,
        )
        db.execute(
            "UPDATE parcels SET checkout_request_id = ?, payment_method = ? WHERE id = ?",
            (stk["checkout_request_id"], "mpesa", parcel_id),
        )
        db.execute(
            """
            INSERT INTO payments (reference_type, reference_id, amount, phone, checkout_request_id, merchant_request_id)
            VALUES ('parcel', ?, ?, ?, ?, ?)
            """,
            (parcel_id, body["fare_amount"], body["sender_phone"], stk["checkout_request_id"], stk["merchant_request_id"]),
        )
        db.commit()
        return jsonify(
            {
                "tracking_code": tracking_code,
                "parcel_id": parcel_id,
                "checkout_request_id": stk["checkout_request_id"],
                "message": "Check your phone and enter your M-Pesa PIN to complete payment.",
            }
        ), 201
    except Exception as err:  # noqa: BLE001
        return jsonify(
            {
                "tracking_code": tracking_code,
                "parcel_id": parcel_id,
                "payment_error": str(err),
                "message": "Parcel booked, but we could not reach M-Pesa right now. You can retry payment.",
            }
        ), 202


@bp.post("/parcels/<code>/pay")
def retry_parcel_payment(code):
    db = get_db()
    parcel = db.execute("SELECT * FROM parcels WHERE tracking_code = ?", (code,)).fetchone()
    if not parcel:
        return jsonify({"error": "Parcel not found"}), 404
    if parcel["payment_status"] == "paid":
        return jsonify({"error": "This parcel is already paid for"}), 409

    try:
        stk = payhero.initiate_stk_push(
            amount=parcel["fare_amount"],
            phone=parcel["sender_phone"],
            customer_name=parcel["sender_name"],
            reference_type="parcel",
            reference_id=parcel["id"],
        )
        db.execute(
            "UPDATE parcels SET checkout_request_id = ?, payment_method = ?, payment_status = ? WHERE id = ?",
            (stk["checkout_request_id"], "mpesa", "pending", parcel["id"]),
        )
        db.execute(
            """
            INSERT INTO payments (reference_type, reference_id, amount, phone, checkout_request_id, merchant_request_id)
            VALUES ('parcel', ?, ?, ?, ?, ?)
            """,
            (parcel["id"], parcel["fare_amount"], parcel["sender_phone"], stk["checkout_request_id"], stk["merchant_request_id"]),
        )
        db.commit()
        return jsonify({"message": "Check your phone to complete payment.", "checkout_request_id": stk["checkout_request_id"]})
    except Exception as err:  # noqa: BLE001
        return jsonify({"error": str(err)}), 502


# Public tracking — status timeline + proof of delivery once delivered
@bp.get("/parcels/<code>")
def track_parcel(code):
    db = get_db()
    parcel = db.execute("SELECT * FROM parcels WHERE tracking_code = ?", (code,)).fetchone()
    if not parcel:
        return jsonify({"error": "Parcel not found"}), 404
    events = db.execute(
        """
        SELECT pe.status, pe.location, pe.note, pe.created_at, u.full_name as updated_by_name
        FROM parcel_events pe LEFT JOIN users u ON u.id = pe.updated_by
        WHERE pe.parcel_id = ? ORDER BY pe.created_at ASC
        """,
        (parcel["id"],),
    ).fetchall()
    result = dict(parcel)
    result["events"] = rows_to_list(events)
    return jsonify(result)


# ---------- PAYMENT STATUS POLL ----------
# Frontend polls this while waiting for the STK push callback to land.
@bp.get("/payments/<checkout_request_id>/status")
def payment_status(checkout_request_id):
    db = get_db()
    payment = db.execute(
        "SELECT * FROM payments WHERE checkout_request_id = ? ORDER BY id DESC LIMIT 1",
        (checkout_request_id,),
    ).fetchone()
    if not payment:
        return jsonify({"error": "Payment not found"}), 404
    return jsonify({"status": payment["status"], "mpesa_receipt": payment["mpesa_receipt"]})
