import datetime

import bcrypt
import jwt
from flask import Blueprint, g, jsonify, request

from db.database import get_db, row_to_dict, rows_to_list
from middleware.auth import JWT_SECRET, authenticate

bp = Blueprint("auth", __name__, url_prefix="/api/auth")


@bp.post("/login")
def login():
    body = request.get_json(silent=True) or {}
    username = body.get("username")
    password = body.get("password")
    if not username or not password:
        return jsonify({"error": "Username and password required"}), 400

    db = get_db()
    user = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    if not user or not bcrypt.checkpw(password.encode("utf-8"), user["password_hash"].encode("utf-8")):
        return jsonify({"error": "Invalid username or password"}), 401
    if user["status"] == "suspended":
        return jsonify({"error": "This account has been suspended. Contact an administrator."}), 403

    payload = {
        "id": user["id"],
        "username": user["username"],
        "role": user["role"],
        "full_name": user["full_name"],
        "stage_id": user["stage_id"],
        "exp": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=12),
    }
    token = jwt.encode(payload, JWT_SECRET, algorithm="HS256")
    return jsonify(
        {
            "token": token,
            "user": {
                "id": user["id"],
                "username": user["username"],
                "role": user["role"],
                "full_name": user["full_name"],
                "stage_id": user["stage_id"],
            },
        }
    )


@bp.get("/me")
@authenticate
def me():
    return jsonify({"user": g.user})


# Admin-only: create staff/admin accounts
@bp.post("/users")
@authenticate
def create_user():
    if g.user["role"] != "admin":
        return jsonify({"error": "Admin access required"}), 403

    body = request.get_json(silent=True) or {}
    username = body.get("username")
    password = body.get("password")
    full_name = body.get("full_name")
    role = body.get("role")
    stage_id = body.get("stage_id")
    phone = body.get("phone")

    if not username or not password or not full_name or not role:
        return jsonify({"error": "All fields are required"}), 400
    if role not in ("admin", "staff"):
        return jsonify({"error": "Role must be admin or staff"}), 400

    db = get_db()
    try:
        password_hash = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
        cur = db.execute(
            "INSERT INTO users (username, password_hash, full_name, role, status, stage_id, phone) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (username, password_hash, full_name, role, "active", stage_id or None, phone or None),
        )
        db.commit()
        return jsonify({"id": cur.lastrowid, "username": username, "full_name": full_name, "role": role}), 201
    except Exception as err:  # noqa: BLE001 - mirrors the original's generic catch
        if "unique" in str(err).lower():
            return jsonify({"error": "Username already exists"}), 409
        return jsonify({"error": "Failed to create user"}), 500


# Admin-only: list all employee accounts with their stage
@bp.get("/users")
@authenticate
def list_users():
    if g.user["role"] != "admin":
        return jsonify({"error": "Admin access required"}), 403
    db = get_db()
    users = db.execute(
        """
        SELECT u.id, u.username, u.full_name, u.role, u.status, u.phone, u.stage_id,
               s.name as stage_name, s.phone as stage_phone, u.created_at
        FROM users u LEFT JOIN stages s ON s.id = u.stage_id
        ORDER BY u.full_name ASC
        """
    ).fetchall()
    return jsonify(rows_to_list(users))


# Admin-only: update an employee account (role, status, stage assignment, phone)
@bp.patch("/users/<int:user_id>")
@authenticate
def update_user(user_id):
    if g.user["role"] != "admin":
        return jsonify({"error": "Admin access required"}), 403

    db = get_db()
    existing = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not existing:
        return jsonify({"error": "User not found"}), 404

    body = request.get_json(silent=True) or {}
    full_name = body.get("full_name")
    role = body.get("role")
    status = body.get("status")
    stage_id = body.get("stage_id", "__unset__")
    phone = body.get("phone", "__unset__")

    if role and role not in ("admin", "staff"):
        return jsonify({"error": "Role must be admin or staff"}), 400
    if status and status not in ("active", "suspended"):
        return jsonify({"error": "Status must be active or suspended"}), 400
    if existing["role"] == "admin" and role == "staff" and existing["id"] == g.user["id"]:
        return jsonify({"error": "You can't demote your own account"}), 400

    db.execute(
        "UPDATE users SET full_name = ?, role = ?, status = ?, stage_id = ?, phone = ? WHERE id = ?",
        (
            full_name if full_name is not None else existing["full_name"],
            role if role is not None else existing["role"],
            status if status is not None else existing["status"],
            existing["stage_id"] if stage_id == "__unset__" else (stage_id or None),
            existing["phone"] if phone == "__unset__" else phone,
            user_id,
        ),
    )
    db.commit()
    updated = db.execute(
        """
        SELECT u.id, u.username, u.full_name, u.role, u.status, u.phone, u.stage_id, s.name as stage_name
        FROM users u LEFT JOIN stages s ON s.id = u.stage_id WHERE u.id = ?
        """,
        (user_id,),
    ).fetchone()
    return jsonify(row_to_dict(updated))
