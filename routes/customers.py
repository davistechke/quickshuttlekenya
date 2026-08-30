# Customer accounts. Separate from routes/auth.py (staff/admin) on purpose — customers
# are identified by phone + password, get a "type": "customer" JWT, and can only ever
# see their own bookings/parcels. Booking/parcel creation itself stays in routes/public.py
# (works with or without an account); this blueprint is just registration, login, and
# "my trips / my tickets".
import datetime
import os

import bcrypt
import jwt
from flask import Blueprint, g, jsonify, request
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token

from db.database import get_db, row_to_dict, rows_to_list
from middleware.auth import JWT_SECRET, authenticate, authenticate_customer, require_admin

bp = Blueprint("customers", __name__, url_prefix="/api/customers")

GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID")


def _issue_token(customer):
    payload = {
        "id": customer["id"],
        "phone": customer["phone"],
        "full_name": customer["full_name"],
        "type": "customer",
        "exp": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=30),
    }
    token = jwt.encode(payload, JWT_SECRET, algorithm="HS256")
    return {
        "token": token,
        "customer": {
            "id": customer["id"],
            "full_name": customer["full_name"],
            "phone": customer["phone"],
            "email": customer["email"],
        },
    }


@bp.post("/register")
def register():
    body = request.get_json(silent=True) or {}
    full_name = (body.get("full_name") or "").strip()
    phone = (body.get("phone") or "").strip()
    password = body.get("password") or ""

    if not full_name or not phone or not password:
        return jsonify({"error": "full_name, phone and password are required"}), 400
    if len(password) < 4:
        return jsonify({"error": "Password must be at least 4 characters"}), 400

    db = get_db()
    try:
        password_hash = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
        cur = db.execute(
            "INSERT INTO customers (full_name, phone, password_hash) VALUES (?, ?, ?)",
            (full_name, phone, password_hash),
        )
        db.commit()
    except Exception as err:  # noqa: BLE001
        if "unique" in str(err).lower():
            return jsonify({"error": "An account with this phone number already exists"}), 409
        return jsonify({"error": "Failed to create account"}), 500

    customer = db.execute("SELECT * FROM customers WHERE id = ?", (cur.lastrowid,)).fetchone()
    return jsonify(_issue_token(customer)), 201


@bp.post("/login")
def login():
    body = request.get_json(silent=True) or {}
    phone = (body.get("phone") or "").strip()
    password = body.get("password") or ""
    if not phone or not password:
        return jsonify({"error": "Phone and password are required"}), 400

    db = get_db()
    customer = db.execute("SELECT * FROM customers WHERE phone = ?", (phone,)).fetchone()
    try:
        password_ok = bool(customer and customer["password_hash"]) and bcrypt.checkpw(
            password.encode("utf-8"), customer["password_hash"].encode("utf-8")
        )
    except ValueError:
        password_ok = False  # corrupted/legacy hash -- treat as a failed login, not a 500
    if not password_ok:
        return jsonify({"error": "Invalid phone number or password"}), 401

    return jsonify(_issue_token(customer))


@bp.post("/google")
def google_login():
    """Sign in (or silently register) a customer from a Google Identity Services
    ID token. The frontend gets this token from the "Continue with Google" button
    and just forwards it here — we verify it ourselves rather than trusting it."""
    if not GOOGLE_CLIENT_ID:
        return jsonify({"error": "Google sign-in isn't configured on this server yet."}), 501

    body = request.get_json(silent=True) or {}
    credential = body.get("credential")
    if not credential:
        return jsonify({"error": "Missing Google credential"}), 400

    try:
        claims = google_id_token.verify_oauth2_token(credential, google_requests.Request(), GOOGLE_CLIENT_ID)
    except ValueError:
        return jsonify({"error": "Invalid Google credential"}), 401

    google_id = claims.get("sub")
    email = claims.get("email")
    full_name = claims.get("name") or (email.split("@")[0] if email else "Google user")
    if not google_id:
        return jsonify({"error": "Invalid Google credential"}), 401

    db = get_db()
    customer = db.execute("SELECT * FROM customers WHERE google_id = ?", (google_id,)).fetchone()

    if not customer and email:
        # Someone who previously signed up with phone/password using the same email
        # -- link the Google account to it instead of creating a duplicate.
        existing = db.execute("SELECT * FROM customers WHERE email = ?", (email,)).fetchone()
        if existing:
            db.execute("UPDATE customers SET google_id = ? WHERE id = ?", (google_id, existing["id"]))
            db.commit()
            customer = db.execute("SELECT * FROM customers WHERE id = ?", (existing["id"],)).fetchone()

    if not customer:
        cur = db.execute(
            "INSERT INTO customers (full_name, email, google_id) VALUES (?, ?, ?)",
            (full_name, email, google_id),
        )
        db.commit()
        customer = db.execute("SELECT * FROM customers WHERE id = ?", (cur.lastrowid,)).fetchone()

    return jsonify(_issue_token(customer))


@bp.get("/me")
@authenticate_customer
def me():
    c = g.customer
    return jsonify({"id": c["id"], "full_name": c["full_name"], "phone": c["phone"], "email": c["email"]})


@bp.get("/my-bookings")
@authenticate_customer
def my_bookings():
    db = get_db()
    rows = db.execute(
        """
        SELECT b.*, t.from_place, t.destination, t.departure_date, t.departure_time,
               v.car_model, v.number_plate
        FROM bookings b
        JOIN trips t ON t.id = b.trip_id
        JOIN vehicles v ON v.id = t.vehicle_id
        WHERE b.customer_id = ?
        ORDER BY b.created_at DESC
        """,
        (g.customer["id"],),
    ).fetchall()
    return jsonify(rows_to_list(rows))


@bp.get("/my-parcels")
@authenticate_customer
def my_parcels():
    db = get_db()
    rows = db.execute(
        "SELECT * FROM parcels WHERE customer_id = ? ORDER BY created_at DESC",
        (g.customer["id"],),
    ).fetchall()
    return jsonify(rows_to_list(rows))


# ---------- Admin: view all registered customer accounts ----------
# Staff/admin-facing, not customer-facing -- uses the staff @authenticate + role
# check (same as routes/auth.py's user management), not @authenticate_customer.
@bp.get("")
@authenticate
@require_admin
def list_customers():
    db = get_db()
    rows = db.execute(
        """
        SELECT c.id, c.full_name, c.phone, c.email, c.google_id, c.created_at,
               (SELECT COUNT(*) FROM bookings b WHERE b.customer_id = c.id) AS booking_count,
               (SELECT COUNT(*) FROM parcels p WHERE p.customer_id = c.id) AS parcel_count
        FROM customers c
        ORDER BY c.created_at DESC
        """
    ).fetchall()
    customers = []
    for r in rows:
        d = row_to_dict(r)
        d["signed_up_via"] = "Google" if d.get("google_id") else "Phone & password"
        d.pop("google_id", None)
        customers.append(d)
    return jsonify(customers)
