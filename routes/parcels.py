from flask import Blueprint, g, jsonify, request

from db.database import get_db, row_to_dict, rows_to_list
from lib.refs import gen_ref
from middleware.auth import require_auth_blueprint

bp = Blueprint("parcels", __name__, url_prefix="/api/parcels")
require_auth_blueprint(bp)

STATUSES = ("booked", "picked_up", "in_transit", "arrived", "delivered", "cancelled")


# List parcels, optionally filtered by status/date
@bp.get("")
def list_parcels():
    status = request.args.get("status")
    date = request.args.get("date")
    sql = """
        SELECT p.*, u1.full_name as booked_by_name, u2.full_name as handled_by_name
        FROM parcels p
        LEFT JOIN users u1 ON u1.id = p.booked_by
        LEFT JOIN users u2 ON u2.id = p.handled_by
        WHERE 1=1
    """
    params = []
    if status:
        sql += " AND p.status = ?"
        params.append(status)
    if date:
        sql += " AND date(p.created_at) = ?"
        params.append(date)
    sql += " ORDER BY p.created_at DESC"
    db = get_db()
    return jsonify(rows_to_list(db.execute(sql, params).fetchall()))


# Staff can also create a parcel booking on behalf of a walk-in customer (paid on the spot, e.g. cash)
@bp.post("")
def create_parcel():
    body = request.get_json(silent=True) or {}
    required = ["sender_name", "sender_phone", "receiver_name", "receiver_phone", "pickup_place", "destination", "fare_amount"]
    if any(not body.get(f) for f in required):
        return jsonify(
            {"error": "sender_name, sender_phone, receiver_name, receiver_phone, pickup_place, destination and fare_amount are required"}
        ), 400

    db = get_db()
    tracking_code = gen_ref("PCL")
    cur = db.execute(
        """
        INSERT INTO parcels (tracking_code, sender_name, sender_phone, receiver_name, receiver_phone,
          pickup_place, destination, description, fare_amount, payment_status, payment_method, status, booked_by, handled_by)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'cash', 'booked', ?, ?)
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
            "paid" if body.get("payment_status") == "paid" else "pending",
            g.user["id"],
            g.user["id"],
        ),
    )
    parcel_id = cur.lastrowid
    db.execute(
        "INSERT INTO parcel_events (parcel_id, status, note, updated_by) VALUES (?, 'booked', 'Booked at counter', ?)",
        (parcel_id, g.user["id"]),
    )
    db.commit()
    row = db.execute("SELECT * FROM parcels WHERE id = ?", (parcel_id,)).fetchone()
    return jsonify(row_to_dict(row)), 201


@bp.get("/<int:parcel_id>")
def get_parcel(parcel_id):
    db = get_db()
    parcel = db.execute("SELECT * FROM parcels WHERE id = ?", (parcel_id,)).fetchone()
    if not parcel:
        return jsonify({"error": "Parcel not found"}), 404
    events = db.execute(
        """SELECT pe.*, u.full_name as updated_by_name FROM parcel_events pe
           LEFT JOIN users u ON u.id = pe.updated_by WHERE pe.parcel_id = ? ORDER BY pe.created_at ASC""",
        (parcel_id,),
    ).fetchall()
    result = dict(parcel)
    result["events"] = rows_to_list(events)
    return jsonify(result)


# Update status / current location — this is what drives "real-time tracking" (staff-reported)
@bp.patch("/<int:parcel_id>/status")
def update_parcel_status(parcel_id):
    body = request.get_json(silent=True) or {}
    status = body.get("status")
    location = body.get("location")
    note = body.get("note")
    if status not in STATUSES:
        return jsonify({"error": "Invalid status"}), 400

    db = get_db()
    parcel = db.execute("SELECT * FROM parcels WHERE id = ?", (parcel_id,)).fetchone()
    if not parcel:
        return jsonify({"error": "Parcel not found"}), 404

    db.execute(
        "UPDATE parcels SET status = ?, current_location = ?, handled_by = ?, updated_at = datetime('now') WHERE id = ?",
        (status, location or parcel["current_location"], g.user["id"], parcel_id),
    )
    db.execute(
        "INSERT INTO parcel_events (parcel_id, status, location, note, updated_by) VALUES (?, ?, ?, ?, ?)",
        (parcel_id, status, location or None, note or None, g.user["id"]),
    )
    db.commit()
    row = db.execute("SELECT * FROM parcels WHERE id = ?", (parcel_id,)).fetchone()
    return jsonify(row_to_dict(row))


# Record proof of delivery and mark delivered
@bp.patch("/<int:parcel_id>/deliver")
def deliver_parcel(parcel_id):
    body = request.get_json(silent=True) or {}
    pod_receiver_name = body.get("pod_receiver_name")
    pod_note = body.get("pod_note")
    if not pod_receiver_name:
        return jsonify({"error": "pod_receiver_name is required as proof of delivery"}), 400

    db = get_db()
    parcel = db.execute("SELECT * FROM parcels WHERE id = ?", (parcel_id,)).fetchone()
    if not parcel:
        return jsonify({"error": "Parcel not found"}), 404

    db.execute(
        """UPDATE parcels SET status = 'delivered', pod_receiver_name = ?, pod_note = ?, pod_at = datetime('now'),
           handled_by = ?, updated_at = datetime('now') WHERE id = ?""",
        (pod_receiver_name, pod_note or None, g.user["id"], parcel_id),
    )
    note = f"Received by {pod_receiver_name}" + (f" — {pod_note}" if pod_note else "")
    db.execute(
        "INSERT INTO parcel_events (parcel_id, status, note, updated_by) VALUES (?, 'delivered', ?, ?)",
        (parcel_id, note, g.user["id"]),
    )
    db.commit()
    row = db.execute("SELECT * FROM parcels WHERE id = ?", (parcel_id,)).fetchone()
    return jsonify(row_to_dict(row))


# Mark a pending parcel as paid in cash (front-desk / admin confirmation).
@bp.patch("/<int:parcel_id>/mark-cash")
def mark_cash_paid(parcel_id):
    db = get_db()
    parcel = db.execute("SELECT * FROM parcels WHERE id = ?", (parcel_id,)).fetchone()
    if not parcel:
        return jsonify({"error": "Parcel not found"}), 404
    db.execute(
        "UPDATE parcels SET payment_status = 'paid', payment_method = 'cash', updated_at = datetime('now') WHERE id = ?",
        (parcel_id,),
    )
    db.commit()
    row = db.execute("SELECT * FROM parcels WHERE id = ?", (parcel_id,)).fetchone()
    return jsonify(row_to_dict(row))


@bp.patch("/<int:parcel_id>/cancel")
def cancel_parcel(parcel_id):
    db = get_db()
    parcel = db.execute("SELECT * FROM parcels WHERE id = ?", (parcel_id,)).fetchone()
    if not parcel:
        return jsonify({"error": "Parcel not found"}), 404
    db.execute("UPDATE parcels SET status = 'cancelled', updated_at = datetime('now') WHERE id = ?", (parcel_id,))
    db.execute("INSERT INTO parcel_events (parcel_id, status, updated_by) VALUES (?, 'cancelled', ?)", (parcel_id, g.user["id"]))
    db.commit()
    return jsonify({"message": "Parcel cancelled"})
