from flask import Blueprint, jsonify, request

from db.database import get_db, row_to_dict, rows_to_list
from middleware.auth import require_admin, require_auth_blueprint

bp = Blueprint("stages", __name__, url_prefix="/api/stages")
require_auth_blueprint(bp)


# Any logged-in user can view stages (needed for assigning/looking up)
@bp.get("")
def list_stages():
    db = get_db()
    rows = db.execute(
        """
        SELECT s.*, (SELECT COUNT(*) FROM users u WHERE u.stage_id = s.id) as employee_count
        FROM stages s ORDER BY s.name ASC
        """
    ).fetchall()
    return jsonify(rows_to_list(rows))


@bp.post("")
@require_admin
def create_stage():
    body = request.get_json(silent=True) or {}
    name = body.get("name")
    if not name:
        return jsonify({"error": "name is required"}), 400
    db = get_db()
    cur = db.execute(
        "INSERT INTO stages (name, location, phone) VALUES (?, ?, ?)",
        (name, body.get("location") or None, body.get("phone") or None),
    )
    db.commit()
    row = db.execute("SELECT * FROM stages WHERE id = ?", (cur.lastrowid,)).fetchone()
    return jsonify(row_to_dict(row)), 201


@bp.put("/<int:stage_id>")
@require_admin
def update_stage(stage_id):
    db = get_db()
    existing = db.execute("SELECT * FROM stages WHERE id = ?", (stage_id,)).fetchone()
    if not existing:
        return jsonify({"error": "Stage not found"}), 404
    body = request.get_json(silent=True) or {}
    db.execute(
        "UPDATE stages SET name = ?, location = ?, phone = ? WHERE id = ?",
        (
            body.get("name", existing["name"]),
            body.get("location", existing["location"]),
            body.get("phone", existing["phone"]),
            stage_id,
        ),
    )
    db.commit()
    row = db.execute("SELECT * FROM stages WHERE id = ?", (stage_id,)).fetchone()
    return jsonify(row_to_dict(row))


@bp.delete("/<int:stage_id>")
@require_admin
def delete_stage(stage_id):
    db = get_db()
    in_use = db.execute("SELECT COUNT(*) as c FROM users WHERE stage_id = ?", (stage_id,)).fetchone()
    if in_use["c"] > 0:
        return jsonify({"error": "Cannot delete a stage with employees assigned to it"}), 409
    db.execute("DELETE FROM stages WHERE id = ?", (stage_id,))
    db.commit()
    return "", 204
