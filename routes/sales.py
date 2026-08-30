import datetime

from flask import Blueprint, jsonify, request

from db.database import get_db, row_to_dict, rows_to_list
from middleware.auth import require_auth_blueprint

bp = Blueprint("sales", __name__, url_prefix="/api/sales")
require_auth_blueprint(bp)


# Daily sales summary. ?date=YYYY-MM-DD (defaults to today)
@bp.get("/daily")
def daily_summary():
    date = request.args.get("date") or datetime.date.today().isoformat()
    db = get_db()

    summary = db.execute(
        """
        SELECT
          COUNT(b.id) AS total_bookings,
          COALESCE(SUM(b.fare_amount), 0) AS total_revenue
        FROM bookings b
        JOIN trips t ON t.id = b.trip_id
        WHERE t.departure_date = ? AND b.payment_status = 'paid'
        """,
        (date,),
    ).fetchone()

    by_vehicle = db.execute(
        """
        SELECT v.id AS vehicle_id, v.car_model, v.number_plate, v.fleet_number,
               COUNT(b.id) AS bookings, COALESCE(SUM(b.fare_amount), 0) AS revenue
        FROM bookings b
        JOIN trips t ON t.id = b.trip_id
        JOIN vehicles v ON v.id = t.vehicle_id
        WHERE t.departure_date = ? AND b.payment_status = 'paid'
        GROUP BY v.id
        ORDER BY revenue DESC
        """,
        (date,),
    ).fetchall()

    by_route = db.execute(
        """
        SELECT t.from_place, t.destination,
               COUNT(b.id) AS bookings, COALESCE(SUM(b.fare_amount), 0) AS revenue
        FROM bookings b
        JOIN trips t ON t.id = b.trip_id
        WHERE t.departure_date = ? AND b.payment_status = 'paid'
        GROUP BY t.from_place, t.destination
        ORDER BY revenue DESC
        """,
        (date,),
    ).fetchall()

    result = {"date": date, **dict(summary), "byVehicle": rows_to_list(by_vehicle), "byRoute": rows_to_list(by_route)}
    return jsonify(result)


# Full passenger-level daily report for ONE vehicle — used to generate/print a
# separate report per car rather than one combined sheet for the whole fleet.
# ?date=YYYY-MM-DD (defaults to today)
@bp.get("/daily/vehicle/<int:vehicle_id>")
def daily_vehicle_report(vehicle_id):
    date = request.args.get("date") or datetime.date.today().isoformat()
    db = get_db()

    vehicle = db.execute(
        "SELECT id, car_model, number_plate, fleet_number FROM vehicles WHERE id = ?",
        (vehicle_id,),
    ).fetchone()
    if not vehicle:
        return jsonify({"error": "Vehicle not found"}), 404

    trips = db.execute(
        """
        SELECT id, from_place, destination, departure_time, fare_amount, status
        FROM trips WHERE vehicle_id = ? AND departure_date = ?
        ORDER BY departure_time ASC
        """,
        (vehicle_id, date),
    ).fetchall()

    trip_ids = [t["id"] for t in trips]
    bookings_by_trip = {}
    if trip_ids:
        placeholders = ",".join("?" * len(trip_ids))
        rows = db.execute(
            f"""
            SELECT b.*, u.full_name as booked_by_name
            FROM bookings b LEFT JOIN users u ON u.id = b.booked_by
            WHERE b.trip_id IN ({placeholders}) AND b.payment_status != 'cancelled'
            ORDER BY b.seat_number ASC
            """,
            trip_ids,
        ).fetchall()
        for r in rows:
            bookings_by_trip.setdefault(r["trip_id"], []).append(row_to_dict(r))

    result_trips = []
    total_revenue = 0
    total_bookings = 0
    for t in trips:
        bks = bookings_by_trip.get(t["id"], [])
        revenue = sum(b["fare_amount"] for b in bks if b["payment_status"] == "paid")
        total_revenue += revenue
        total_bookings += len(bks)
        result_trips.append({**dict(t), "bookings": bks, "revenue": revenue})

    return jsonify(
        {
            "date": date,
            "vehicle": dict(vehicle),
            "trips": result_trips,
            "total_bookings": total_bookings,
            "total_revenue": total_revenue,
        }
    )


# Sales over a date range, grouped by day - for charts (bookings + parcels combined)
@bp.get("/range")
def range_summary():
    date_from = request.args.get("from")
    date_to = request.args.get("to")
    if not date_from or not date_to:
        return jsonify({"error": "from and to query params (YYYY-MM-DD) are required"}), 400

    db = get_db()
    booking_rows = db.execute(
        """
        SELECT t.departure_date AS date,
               COUNT(b.id) AS total_bookings,
               COALESCE(SUM(b.fare_amount), 0) AS total_revenue
        FROM bookings b
        JOIN trips t ON t.id = b.trip_id
        WHERE t.departure_date BETWEEN ? AND ? AND b.payment_status = 'paid'
        GROUP BY t.departure_date
        ORDER BY t.departure_date ASC
        """,
        (date_from, date_to),
    ).fetchall()

    parcel_rows = db.execute(
        """
        SELECT date(p.created_at) AS date,
               COUNT(p.id) AS total_bookings,
               COALESCE(SUM(p.fare_amount), 0) AS total_revenue
        FROM parcels p
        WHERE date(p.created_at) BETWEEN ? AND ? AND p.payment_status = 'paid'
        GROUP BY date(p.created_at)
        ORDER BY date(p.created_at) ASC
        """,
        (date_from, date_to),
    ).fetchall()

    by_date = {}
    for r in booking_rows:
        by_date[r["date"]] = {"date": r["date"], "total_bookings": r["total_bookings"], "total_revenue": r["total_revenue"]}
    for r in parcel_rows:
        entry = by_date.setdefault(r["date"], {"date": r["date"], "total_bookings": 0, "total_revenue": 0})
        entry["total_bookings"] += r["total_bookings"]
        entry["total_revenue"] += r["total_revenue"]

    result = sorted(by_date.values(), key=lambda r: r["date"])
    return jsonify(result)


# Headline totals for the admin dashboard: today / this week / this month / all time,
# combining trip bookings and parcels. Powers the "Total Sales" stat cards.
@bp.get("/totals")
def totals():
    db = get_db()
    today = datetime.date.today()
    today_s = today.isoformat()
    week_start = (today - datetime.timedelta(days=today.weekday())).isoformat()
    month_start = today.replace(day=1).isoformat()

    def combined(date_from=None):
        b_sql = "SELECT COUNT(b.id) AS c, COALESCE(SUM(b.fare_amount),0) AS r FROM bookings b JOIN trips t ON t.id=b.trip_id WHERE b.payment_status='paid'"
        p_sql = "SELECT COUNT(p.id) AS c, COALESCE(SUM(p.fare_amount),0) AS r FROM parcels p WHERE p.payment_status='paid'"
        params_b, params_p = [], []
        if date_from:
            b_sql += " AND t.departure_date >= ?"
            params_b.append(date_from)
            p_sql += " AND date(p.created_at) >= ?"
            params_p.append(date_from)
        b = db.execute(b_sql, params_b).fetchone()
        p = db.execute(p_sql, params_p).fetchone()
        return {
            "bookings": b["c"] + p["c"],
            "revenue": b["r"] + p["r"],
            "trip_bookings": b["c"],
            "trip_revenue": b["r"],
            "parcel_bookings": p["c"],
            "parcel_revenue": p["r"],
        }

    return jsonify(
        {
            "today": combined(today_s),
            "week": combined(week_start),
            "month": combined(month_start),
            "all_time": combined(None),
            "cash_pending": _pending_count(db),
        }
    )


def _pending_count(db):
    b = db.execute("SELECT COUNT(*) AS c FROM bookings WHERE payment_status = 'pending'").fetchone()
    p = db.execute("SELECT COUNT(*) AS c FROM parcels WHERE payment_status = 'pending'").fetchone()
    return b["c"] + p["c"]


# Sales + activity per employee (bookings they made + parcels they booked/handled), for a date or range
@bp.get("/employees")
def employee_summary():
    today = datetime.date.today().isoformat()
    date_from = request.args.get("from") or today
    date_to = request.args.get("to") or date_from

    db = get_db()
    booking_sales = db.execute(
        """
        SELECT u.id as user_id, u.full_name, u.role, s.name as stage_name,
          COUNT(b.id) as trip_bookings, COALESCE(SUM(CASE WHEN b.payment_status='paid' THEN b.fare_amount ELSE 0 END), 0) as trip_revenue
        FROM users u
        LEFT JOIN stages s ON s.id = u.stage_id
        LEFT JOIN bookings b ON b.booked_by = u.id AND date(b.created_at) BETWEEN ? AND ?
        GROUP BY u.id
        """,
        (date_from, date_to),
    ).fetchall()

    parcel_sales = db.execute(
        """
        SELECT booked_by as user_id, COUNT(*) as parcel_bookings,
          COALESCE(SUM(CASE WHEN payment_status='paid' THEN fare_amount ELSE 0 END), 0) as parcel_revenue
        FROM parcels
        WHERE booked_by IS NOT NULL AND date(created_at) BETWEEN ? AND ?
        GROUP BY booked_by
        """,
        (date_from, date_to),
    ).fetchall()
    parcel_by_user = {p["user_id"]: p for p in parcel_sales}

    rows = []
    for row in booking_sales:
        row = dict(row)
        p = parcel_by_user.get(row["user_id"])
        parcel_bookings = p["parcel_bookings"] if p else 0
        parcel_revenue = p["parcel_revenue"] if p else 0
        row["parcel_bookings"] = parcel_bookings
        row["parcel_revenue"] = parcel_revenue
        row["total_revenue"] = row["trip_revenue"] + parcel_revenue
        row["total_activity"] = row["trip_bookings"] + parcel_bookings
        rows.append(row)
    rows.sort(key=lambda r: r["total_revenue"], reverse=True)

    return jsonify({"from": date_from, "to": date_to, "employees": rows})


# All customer receipts (trip bookings + parcels) with M-Pesa reference, for admin oversight.
# Optional filters: from/to (date range, matches trip departure date / parcel created date),
# status (payment_status), q (search booking ref / tracking code / phone / mpesa receipt).
@bp.get("/receipts")
def receipts():
    date_from = request.args.get("from")
    date_to = request.args.get("to")
    status = request.args.get("status")
    q = request.args.get("q")

    db = get_db()

    booking_sql = """
        SELECT 'trip' as type, b.id, b.booking_ref as reference, b.customer_name, b.phone, b.gender,
               b.fare_amount as amount, b.payment_status, b.mpesa_receipt, b.created_at,
               (t.from_place || ' -> ' || t.destination) as route, t.departure_date
        FROM bookings b JOIN trips t ON t.id = b.trip_id
        WHERE 1=1
    """
    params = []
    if date_from:
        booking_sql += " AND t.departure_date >= ?"
        params.append(date_from)
    if date_to:
        booking_sql += " AND t.departure_date <= ?"
        params.append(date_to)
    if status:
        booking_sql += " AND b.payment_status = ?"
        params.append(status)
    if q:
        booking_sql += " AND (b.booking_ref LIKE ? OR b.phone LIKE ? OR b.customer_name LIKE ? OR b.mpesa_receipt LIKE ?)"
        params += [f"%{q}%"] * 4

    parcel_sql = """
        SELECT 'parcel' as type, p.id, p.tracking_code as reference, p.sender_name as customer_name, p.sender_phone as phone,
               NULL as gender, p.fare_amount as amount, p.payment_status, p.mpesa_receipt, p.created_at,
               (p.pickup_place || ' -> ' || p.destination) as route, date(p.created_at) as departure_date
        FROM parcels p
        WHERE 1=1
    """
    pparams = []
    if date_from:
        parcel_sql += " AND date(p.created_at) >= ?"
        pparams.append(date_from)
    if date_to:
        parcel_sql += " AND date(p.created_at) <= ?"
        pparams.append(date_to)
    if status:
        parcel_sql += " AND p.payment_status = ?"
        pparams.append(status)
    if q:
        parcel_sql += " AND (p.tracking_code LIKE ? OR p.sender_phone LIKE ? OR p.sender_name LIKE ? OR p.mpesa_receipt LIKE ?)"
        pparams += [f"%{q}%"] * 4

    bookings = rows_to_list(db.execute(booking_sql, params).fetchall())
    parcels = rows_to_list(db.execute(parcel_sql, pparams).fetchall())

    combined = bookings + parcels
    combined.sort(key=lambda r: r["created_at"], reverse=True)
    return jsonify(combined)
@bp.get("/activity")
def activity_feed():
    try:
        limit = min(int(request.args.get("limit", 50)), 200)
    except (TypeError, ValueError):
        limit = 50

    db = get_db()
    rows = db.execute(
        """
        SELECT 'booking' as type, b.id, b.created_at, u.full_name as user_name,
          ('Booked seat ' || b.seat_number || ' on ' || t.from_place || ' -> ' || t.destination) as description,
          b.fare_amount as amount, b.source
        FROM bookings b JOIN trips t ON t.id = b.trip_id LEFT JOIN users u ON u.id = b.booked_by
        UNION ALL
        SELECT 'parcel' as type, pe.id, pe.created_at, u.full_name as user_name,
          ('Parcel ' || p.tracking_code || ' -> ' || pe.status) as description,
          NULL as amount, 'staff' as source
        FROM parcel_events pe JOIN parcels p ON p.id = pe.parcel_id LEFT JOIN users u ON u.id = pe.updated_by
        ORDER BY 3 DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return jsonify(rows_to_list(rows))
