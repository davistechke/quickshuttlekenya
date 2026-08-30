import os
from functools import wraps

import jwt
from flask import g, jsonify, request

from db.database import get_db

JWT_SECRET = os.environ.get("JWT_SECRET", "carco-dev-secret-change-me")
JWT_ALGORITHM = "HS256"


def _check_auth():
    """Verifies the Bearer token and sets g.user. Returns a Flask response tuple on
    failure, or None on success -- usable both as a before_request hook and inside the
    `authenticate` decorator below."""
    header = request.headers.get("Authorization", "")
    token = header[7:] if header.startswith("Bearer ") else None
    if not token:
        return jsonify({"error": "No token provided"}), 401
    try:
        g.user = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.PyJWTError:
        return jsonify({"error": "Invalid or expired token"}), 401

    # Customer tokens are signed with the same secret but carry "type": "customer"
    # and have no "role" -- without this check one could slip through here (e.g. if
    # its numeric id happens to also match a staff user row) and then crash
    # elsewhere expecting g.user["role"] to exist. Treat it the same as any other
    # token that isn't valid for this route.
    if g.user.get("type") == "customer":
        return jsonify({"error": "Invalid or expired token"}), 401

    # Re-check current status on every request so a suspended account is locked out
    # immediately, not just at next login.
    db = get_db()
    row = db.execute("SELECT status FROM users WHERE id = ?", (g.user["id"],)).fetchone()
    if not row or row["status"] == "suspended":
        return jsonify({"error": "This account has been suspended."}), 403
    return None


def authenticate(fn):
    """Route decorator version of the auth check (for routers where only some
    endpoints require login, e.g. auth.py)."""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        failure = _check_auth()
        if failure is not None:
            return failure
        return fn(*args, **kwargs)

    return wrapper


def require_auth_blueprint(bp):
    """Applies the auth check to every route on a blueprint (equivalent to
    `router.use(authenticate)` in the original Express app)."""
    bp.before_request(_check_auth)
    return bp


def require_admin(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if g.user["role"] != "admin":
            return jsonify({"error": "Admin access required"}), 403
        return fn(*args, **kwargs)

    return wrapper


# ---------- Customer accounts (separate table + separate token "type") ----------
def _decode_customer_token():
    """Returns the decoded payload if the Authorization header holds a valid
    customer token, else None. Never raises."""
    header = request.headers.get("Authorization", "")
    token = header[7:] if header.startswith("Bearer ") else None
    if not token:
        return None
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.PyJWTError:
        return None
    if payload.get("type") != "customer":
        return None
    return payload


def authenticate_customer(fn):
    """Route decorator requiring a logged-in customer (customers table, not staff)."""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        payload = _decode_customer_token()
        if payload is None:
            return jsonify({"error": "No token provided"}), 401
        db = get_db()
        row = db.execute("SELECT * FROM customers WHERE id = ?", (payload["id"],)).fetchone()
        if not row:
            return jsonify({"error": "Account not found"}), 404
        g.customer = dict(row)
        return fn(*args, **kwargs)

    return wrapper


def optional_customer_id():
    """Best-effort: if a valid customer Bearer token is present, return that customer's
    id so a public booking/parcel can be linked to their account. Returns None for
    guest checkouts — this never blocks the request."""
    payload = _decode_customer_token()
    return payload["id"] if payload else None
