"""PayHero (https://payhero.co.ke) M-Pesa STK Push helper.

Required env vars (see .env.example):
  PAYHERO_API_USERNAME  - from your PayHero API credentials (older deployments may
                            have this set as PAYHERO_USERNAME instead -- both work)
  PAYHERO_API_PASSWORD  - from your PayHero API credentials (or PAYHERO_PASSWORD)
  PAYHERO_CHANNEL_ID    - your registered payment channel ID (Payment Channels -> My Payment Channels)

Optional env vars:
  PUBLIC_BASE_URL   - publicly reachable base URL of this server, used to build the callback URL.
                       Not required in production: if it's unset, the callback URL is built
                       automatically from whatever domain the request actually came in on, so this
                       keeps working no matter which domain the site is live on. Only set it
                       manually for local development behind a tunnel (like ngrok), where the
                       domain PayHero must call back on isn't the same one you're browsing.
  PAYHERO_BASE_URL  - PayHero API base URL (defaults to https://backend.payhero.co.ke/api/v2)
  PAYHERO_PROVIDER  - payment provider PayHero should use (defaults to "m-pesa")

If the required vars aren't set, initiate_stk_push() raises a clear error instead of silently
failing, and the booking/parcel is left in "pending" payment status so staff can see it needs
manual follow-up.
"""
import base64
import os
import re
import time

import requests
from flask import has_request_context, request

DEFAULT_PAYHERO_BASE = "https://backend.payhero.co.ke/api/v2"


class PayHeroNotConfigured(Exception):
    code = "PAYHERO_NOT_CONFIGURED"


class PayHeroRequestError(Exception):
    def __init__(self, message, raw=None):
        super().__init__(message)
        self.raw = raw


def _base_url():
    return (os.environ.get("PAYHERO_BASE_URL") or DEFAULT_PAYHERO_BASE).rstrip("/")


def _provider():
    return os.environ.get("PAYHERO_PROVIDER") or "m-pesa"


def _username():
    return os.environ.get("PAYHERO_API_USERNAME") or os.environ.get("PAYHERO_USERNAME")


def _password():
    return os.environ.get("PAYHERO_API_PASSWORD") or os.environ.get("PAYHERO_PASSWORD")


def is_configured():
    return bool(_username() and _password() and os.environ.get("PAYHERO_CHANNEL_ID"))


def _resolve_public_base_url():
    """Where PayHero should send its callback. PUBLIC_BASE_URL, if set, always wins
    (useful for local dev behind a tunnel). Otherwise, whatever domain this request
    actually came in on is used automatically -- so this keeps working with no manual
    config no matter which domain the site ends up live on (custom domain, a Render
    subdomain, a staging URL, etc.)."""
    explicit = os.environ.get("PUBLIC_BASE_URL")
    if explicit:
        return explicit.rstrip("/")
    if has_request_context():
        return request.host_url.rstrip("/")
    return None


def _auth_header():
    token = base64.b64encode(f"{_username()}:{_password()}".encode("utf-8")).decode("utf-8")
    return f"Basic {token}"


def normalize_phone(phone):
    """Normalizes Kenyan numbers (07xx, 01xx, +254xx, 254xx) to the 2547xxxxxxxx /
    2541xxxxxxxx form PayHero expects."""
    p = re.sub(r"\s+", "", str(phone or ""))
    p = p.lstrip("+")
    if p.startswith("0"):
        p = "254" + p[1:]
    if p.startswith("7") or p.startswith("1"):
        p = "254" + p
    return p


def initiate_stk_push(amount, phone, customer_name, reference_type, reference_id):
    """Initiates an STK push and returns a dict with checkout_request_id, merchant_request_id,
    external_reference and raw. reference_type/reference_id let the callback route know which
    record to update."""
    if not is_configured():
        raise PayHeroNotConfigured(
            "M-Pesa payment is not configured on this server yet (missing PAYHERO_* env vars)."
        )
    base_url = _resolve_public_base_url()
    if not base_url:
        raise PayHeroNotConfigured(
            "Could not determine this site's public URL for the payment callback. "
            "Set PUBLIC_BASE_URL, or make sure this is called from a live web request."
        )

    external_ref = f"{reference_type.upper()}-{reference_id}-{int(time.time() * 1000)}"
    callback_url = base_url + "/api/mpesa/callback"

    body = {
        "amount": round(float(amount)),
        "phone_number": normalize_phone(phone),
        "channel_id": int(os.environ["PAYHERO_CHANNEL_ID"]),
        "provider": _provider(),
        "external_reference": external_ref,
        "customer_name": customer_name or None,
        "callback_url": callback_url,
    }

    resp = requests.post(
        f"{_base_url()}/payments",
        json=body,
        headers={"Content-Type": "application/json", "Authorization": _auth_header()},
        timeout=30,
    )
    try:
        data = resp.json()
    except ValueError:
        data = {}

    if not resp.ok:
        raise PayHeroRequestError(
            data.get("error") or data.get("message") or f"PayHero request failed ({resp.status_code})",
            raw=data,
        )

    return {
        "checkout_request_id": data.get("CheckoutRequestID") or data.get("checkout_request_id") or data.get("reference") or external_ref,
        "merchant_request_id": data.get("MerchantRequestID") or data.get("merchant_request_id"),
        "external_reference": external_ref,
        "raw": data,
    }


def parse_callback(body):
    """PayHero's callback payload shape has varied across integrations; this reads defensively
    from either a top-level object or a nested "response" object."""
    body = body or {}
    r = body.get("response") if isinstance(body.get("response"), dict) else body
    status = str(r.get("Status") or r.get("status") or r.get("ResultDesc") or "").lower()
    result_code = r.get("ResultCode")
    success = "success" in status or str(result_code) == "0" or r.get("status") == "Success"

    # M-Pesa's ResultCode 1032 (and "cancelled by user" in the description) means the customer
    # backed out of the PIN prompt themselves, as opposed to a network/timeout/other failure.
    cancelled = (not success) and (
        str(result_code) == "1032"
        or "cancel" in status
    )

    if success:
        outcome = "success"
    elif cancelled:
        outcome = "cancelled"
    else:
        outcome = "failed"

    return {
        "success": success,
        "cancelled": cancelled,
        "outcome": outcome,
        "checkout_request_id": r.get("CheckoutRequestID") or r.get("checkout_request_id"),
        "merchant_request_id": r.get("MerchantRequestID") or r.get("merchant_request_id"),
        "mpesa_receipt": r.get("MpesaReceiptNumber") or r.get("mpesa_receipt") or r.get("receipt_number"),
        "amount": r.get("Amount") or r.get("amount"),
        "external_reference": r.get("ExternalReference") or r.get("external_reference"),
        "raw": body,
    }
