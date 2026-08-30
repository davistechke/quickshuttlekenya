import os
import secrets

from flask import Blueprint, current_app, g, jsonify, request
from werkzeug.utils import secure_filename

from db.database import get_db, row_to_dict, rows_to_list
from middleware.auth import require_admin, require_auth_blueprint

bp = Blueprint("fleet", __name__, url_prefix="/api/fleet")
require_auth_blueprint(bp)

ALLOWED_PHOTO_EXTS = {"jpg", "jpeg", "png", "webp", "gif"}


# Upload a vehicle photo (camera capture or file picker) - admin only.
# Returns a URL the client then sends back as photo_url when creating/updating a vehicle.
@bp.post("/photo")
@require_admin
def upload_vehicle_photo():
    file = request.files.get("photo")
    if not file or not file.filename:
        return jsonify({"error": "No photo file provided"}), 400

    ext = secure_filename(file.filename).rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in ALLOWED_PHOTO_EXTS:
        return jsonify({"error": "Photo must be a jpg, png, webp or gif image"}), 400

    upload_dir = os.path.join(current_app.static_folder, "uploads", "vehicles")
    os.makedirs(upload_dir, exist_ok=True)
    filename = f"{secrets.token_hex(8)}.{ext}"
    file.save(os.path.join(upload_dir, filename))
    return jsonify({"url": f"/uploads/vehicles/{filename}"}), 201


# List vehicles. Admins see everything (optionally filtered by ?stage_id=), staff/agents
# only ever see the cars onboarded to their own stage.
@bp.get("")
def list_vehicles():
    db = get_db()
    sql = """
        SELECT v.*, s.name as stage_name
        FROM vehicles v LEFT JOIN stages s ON s.id = v.stage_id
        WHERE 1=1
    """
    params = []
    if g.user["role"] == "admin":
        stage_id = request.args.get("stage_id")
        if stage_id:
            sql += " AND v.stage_id = ?"
            params.append(stage_id)
    else:
        sql += " AND v.stage_id = ?"
        params.append(g.user.get("stage_id"))
    sql += " ORDER BY v.id DESC"
    vehicles = db.execute(sql, params).fetchall()
    return jsonify(rows_to_list(vehicles))


# Add vehicle - admin only. registration number = number_plate, contact = driver/stage phone.
@bp.post("")
@require_admin
def create_vehicle():
    body = request.get_json(silent=True) or {}
    car_model = body.get("car_model")
    number_plate = body.get("number_plate")
    fleet_number = body.get("fleet_number")
    total_seats = body.get("total_seats")
    status = body.get("status")
    stage_id = body.get("stage_id")
    contact = body.get("contact")
    photo_url = body.get("photo_url")

    if not car_model or not number_plate or not fleet_number:
        return jsonify({"error": "car_model, number_plate and fleet_number are required"}), 400

    db = get_db()
    try:
        cur = db.execute(
            """INSERT INTO vehicles (car_model, number_plate, fleet_number, total_seats, status, stage_id, contact, photo_url)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                car_model,
                number_plate.upper(),
                fleet_number,
                total_seats or 14,
                status or "active",
                stage_id or None,
                contact or None,
                photo_url or None,
            ),
        )
        db.commit()
        row = db.execute(
            "SELECT v.*, s.name as stage_name FROM vehicles v LEFT JOIN stages s ON s.id = v.stage_id WHERE v.id = ?",
            (cur.lastrowid,),
        ).fetchone()
        return jsonify(row_to_dict(row)), 201
    except Exception as err:  # noqa: BLE001
        if "unique" in str(err).lower():
            return jsonify({"error": "Number plate or fleet number already exists"}), 409
        return jsonify({"error": "Failed to add vehicle"}), 500


# Update vehicle - admin only
@bp.put("/<int:vehicle_id>")
@require_admin
def update_vehicle(vehicle_id):
    db = get_db()
    existing = db.execute("SELECT * FROM vehicles WHERE id = ?", (vehicle_id,)).fetchone()
    if not existing:
        return jsonify({"error": "Vehicle not found"}), 404

    body = request.get_json(silent=True) or {}
    car_model = body.get("car_model")
    number_plate = body.get("number_plate")
    fleet_number = body.get("fleet_number")
    total_seats = body.get("total_seats")
    status = body.get("status")
    stage_id = body.get("stage_id", "__unset__")
    contact = body.get("contact", "__unset__")
    photo_url = body.get("photo_url", "__unset__")

    db.execute(
        """UPDATE vehicles SET car_model = ?, number_plate = ?, fleet_number = ?, total_seats = ?, status = ?,
           stage_id = ?, contact = ?, photo_url = ? WHERE id = ?""",
        (
            car_model if car_model is not None else existing["car_model"],
            (number_plate if number_plate is not None else existing["number_plate"]).upper(),
            fleet_number if fleet_number is not None else existing["fleet_number"],
            total_seats if total_seats is not None else existing["total_seats"],
            status if status is not None else existing["status"],
            existing["stage_id"] if stage_id == "__unset__" else (stage_id or None),
            existing["contact"] if contact == "__unset__" else contact,
            existing["photo_url"] if photo_url == "__unset__" else (photo_url or None),
            vehicle_id,
        ),
    )
    db.commit()
    row = db.execute(
        "SELECT v.*, s.name as stage_name FROM vehicles v LEFT JOIN stages s ON s.id = v.stage_id WHERE v.id = ?",
        (vehicle_id,),
    ).fetchone()
    return jsonify(row_to_dict(row))


# Delete vehicle - admin only
@bp.delete("/<int:vehicle_id>")
@require_admin
def delete_vehicle(vehicle_id):
    db = get_db()
    in_use = db.execute("SELECT COUNT(*) as c FROM trips WHERE vehicle_id = ?", (vehicle_id,)).fetchone()
    if in_use["c"] > 0:
        return jsonify({"error": "Cannot delete vehicle with existing trips. Set status to inactive instead."}), 409
    db.execute("DELETE FROM vehicles WHERE id = ?", (vehicle_id,))
    db.commit()
    return "", 204
