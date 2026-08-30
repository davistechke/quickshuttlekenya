from flask import Blueprint, g, jsonify, request

from db.database import get_db, row_to_dict, rows_to_list
from middleware.auth import require_auth_blueprint

bp = Blueprint("trips", __name__, url_prefix="/api/trips")
require_auth_blueprint(bp)


# List trips, optional filter by date/status, with seat availability + vehicle info
@bp.get("")
def list_trips():
    date = request.args.get("date")
    status = request.args.get("status")
    sql = """
        SELECT t.*, v.car_model, v.number_plate, v.fleet_number,
          (SELECT COUNT(*) FROM bookings b WHERE b.trip_id = t.id AND b.payment_status != 'cancelled') AS seats_booked
        FROM trips t
        JOIN vehicles v ON v.id = t.vehicle_id
        WHERE 1=1
    """
    params = []
    # Staff/agents only see trips run by their own stage's vehicles; admins see all.
    if g.user["role"] != "admin":
        sql += " AND v.stage_id = ?"
        params.append(g.user.get("stage_id"))
    if date:
        sql += " AND t.departure_date = ?"
        params.append(date)
    if status:
        sql += " AND t.status = ?"
        params.append(status)
    sql += " ORDER BY t.departure_date DESC, t.departure_time DESC"
    db = get_db()
    return jsonify(rows_to_list(db.execute(sql, params).fetchall()))


# Get single trip with its bookings (boarding list)
@bp.get("/<int:trip_id>")
def get_trip(trip_id):
    db = get_db()
    trip = db.execute(
        """SELECT t.*, v.car_model, v.number_plate, v.fleet_number
           FROM trips t JOIN vehicles v ON v.id = t.vehicle_id WHERE t.id = ?""",
        (trip_id,),
    ).fetchone()
    if not trip:
        return jsonify({"error": "Trip not found"}), 404
    bookings = db.execute(
        """SELECT b.*, u.full_name as booked_by_name FROM bookings b
           LEFT JOIN users u ON u.id = b.booked_by
           WHERE b.trip_id = ? ORDER BY b.seat_number ASC""",
        (trip_id,),
    ).fetchall()
    result = dict(trip)
    result["bookings"] = rows_to_list(bookings)
    return jsonify(result)


# Create trip
@bp.post("")
def create_trip():
    body = request.get_json(silent=True) or {}
    vehicle_id = body.get("vehicle_id")
    from_place = body.get("from_place")
    destination = body.get("destination")
    departure_date = body.get("departure_date")
    departure_time = body.get("departure_time")
    fare_amount = body.get("fare_amount")

    if not vehicle_id or not from_place or not destination or not departure_date or not departure_time or fare_amount is None:
        return jsonify(
            {"error": "vehicle_id, from_place, destination, departure_date, departure_time, fare_amount are required"}
        ), 400

    db = get_db()
    vehicle = db.execute("SELECT * FROM vehicles WHERE id = ?", (vehicle_id,)).fetchone()
    if not vehicle:
        return jsonify({"error": "Vehicle not found"}), 404
    if g.user["role"] != "admin" and vehicle["stage_id"] != g.user.get("stage_id"):
        return jsonify({"error": "You can only schedule trips for vehicles onboarded to your own stage"}), 403

    cur = db.execute(
        """INSERT INTO trips (vehicle_id, from_place, destination, departure_date, departure_time, fare_amount, total_seats, created_by)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (vehicle_id, from_place, destination, departure_date, departure_time, fare_amount, vehicle["total_seats"], g.user["id"]),
    )
    db.commit()
    row = db.execute("SELECT * FROM trips WHERE id = ?", (cur.lastrowid,)).fetchone()
    return jsonify(row_to_dict(row)), 201


# Update trip status (e.g. mark departed / cancelled)
@bp.patch("/<int:trip_id>/status")
def update_trip_status(trip_id):
    body = request.get_json(silent=True) or {}
    status = body.get("status")
    if status not in ("scheduled", "departed", "completed", "cancelled"):
        return jsonify({"error": "Invalid status"}), 400
    db = get_db()
    trip = db.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
    if not trip:
        return jsonify({"error": "Trip not found"}), 404
    db.execute("UPDATE trips SET status = ? WHERE id = ?", (status, trip_id))
    db.commit()
    row = db.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
    return jsonify(row_to_dict(row))
