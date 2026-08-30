# PayHero calls this URL when a payment's status changes. No auth — PayHero can't send a
# bearer token — so we only trust it to update rows matched by checkout_request_id.
import json

from flask import Blueprint, jsonify, request

from db.database import get_db
from lib import payhero

bp = Blueprint("mpesa", __name__, url_prefix="/api/mpesa")


@bp.post("/callback")
def callback():
    body = request.get_json(silent=True) or {}
    parsed = payhero.parse_callback(body)
    # Always ack PayHero quickly so it doesn't retry pointlessly, even if we can't match the payment.
    response = jsonify({"received": True})

    checkout_request_id = parsed.get("checkout_request_id")
    if not checkout_request_id:
        return response

    db = get_db()
    payment = db.execute(
        "SELECT * FROM payments WHERE checkout_request_id = ? ORDER BY id DESC LIMIT 1",
        (checkout_request_id,),
    ).fetchone()
    if not payment:
        return response

    new_status = parsed["outcome"]  # 'success' | 'cancelled' | 'failed'
    db.execute(
        "UPDATE payments SET status = ?, mpesa_receipt = ?, raw_callback = ?, updated_at = datetime('now') WHERE id = ?",
        (new_status, parsed.get("mpesa_receipt"), json.dumps(parsed.get("raw")), payment["id"]),
    )

    if payment["reference_type"] == "booking":
        booking_status = "paid" if parsed["success"] else ("cancelled" if parsed["cancelled"] else "failed")
        db.execute(
            "UPDATE bookings SET payment_status = ?, mpesa_receipt = ? WHERE id = ?",
            (booking_status, parsed.get("mpesa_receipt"), payment["reference_id"]),
        )
    elif payment["reference_type"] == "parcel":
        parcel_status = "paid" if parsed["success"] else ("cancelled" if parsed["cancelled"] else "failed")
        db.execute(
            "UPDATE parcels SET payment_status = ?, mpesa_receipt = ?, updated_at = datetime('now') WHERE id = ?",
            (parcel_status, parsed.get("mpesa_receipt"), payment["reference_id"]),
        )
        if parsed["success"]:
            db.execute(
                "INSERT INTO parcel_events (parcel_id, status, note) VALUES (?, 'booked', 'Payment received')",
                (payment["reference_id"],),
            )
    db.commit()

    return response
