"""
Safaricom Daraja API integration for M-Pesa STK Push ("Lipa na M-Pesa
Online"). This is what lets the bot push a payment prompt straight to the
buyer's phone once both sides agree on terms, instead of showing a till
number and trusting a self-reported "PAID".

Two calls happen against Daraja:
  1. OAuth - exchange consumer key/secret for a short-lived access token.
  2. STK push - ask Daraja to prompt the buyer's phone for their PIN. Daraja
     replies immediately with a CheckoutRequestID (not a result - the
     buyer hasn't paid yet), then POSTs the actual result asynchronously to
     MPESA_CALLBACK_URL once the buyer enters their PIN or the prompt times
     out. main.py's /mpesa/callback route handles that second part.

Needs MPESA_CONSUMER_KEY, MPESA_CONSUMER_SECRET, MPESA_SHORTCODE,
MPESA_PASSKEY and MPESA_CALLBACK_URL set in .env - see config.py. Until
those are set, initiate_stk_push() raises RuntimeError and callers should
fall back to the manual "reply PAID" flow.
"""
import base64
from datetime import datetime

import httpx

from config import (
    MPESA_CALLBACK_URL,
    MPESA_CONSUMER_KEY,
    MPESA_CONSUMER_SECRET,
    MPESA_ENV,
    MPESA_PASSKEY,
    MPESA_SHORTCODE,
)

BASE_URL = (
    "https://api.safaricom.co.ke"
    if MPESA_ENV == "production"
    else "https://sandbox.safaricom.co.ke"
)


def configured() -> bool:
    """Whether enough Daraja credentials are present to attempt a push."""
    return bool(
        MPESA_CONSUMER_KEY and MPESA_CONSUMER_SECRET and MPESA_SHORTCODE and MPESA_PASSKEY
    )


async def get_access_token() -> str:
    if not (MPESA_CONSUMER_KEY and MPESA_CONSUMER_SECRET):
        raise RuntimeError(
            "MPESA_CONSUMER_KEY / MPESA_CONSUMER_SECRET not set - check .env."
        )
    auth = base64.b64encode(f"{MPESA_CONSUMER_KEY}:{MPESA_CONSUMER_SECRET}".encode()).decode()
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.get(
            f"{BASE_URL}/oauth/v1/generate?grant_type=client_credentials",
            headers={"Authorization": f"Basic {auth}"},
        )
        r.raise_for_status()
        return r.json()["access_token"]


def _password_and_timestamp() -> tuple[str, str]:
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    raw = f"{MPESA_SHORTCODE}{MPESA_PASSKEY}{timestamp}"
    password = base64.b64encode(raw.encode()).decode()
    return password, timestamp


async def initiate_stk_push(phone: str, amount: int, tx_id: str) -> dict:
    """Pushes an STK prompt to `phone` for `amount`, tagged with `tx_id` as
    the account reference. Returns Daraja's immediate response dict, which
    includes CheckoutRequestID - callers should store that so the async
    callback can be matched back to this transaction.

    Raises RuntimeError if Daraja credentials aren't configured, or
    httpx.HTTPStatusError if Daraja rejects the request.
    """
    if not configured():
        raise RuntimeError(
            "M-Pesa isn't configured yet - set MPESA_CONSUMER_KEY, "
            "MPESA_CONSUMER_SECRET, MPESA_SHORTCODE and MPESA_PASSKEY in .env."
        )
    if not MPESA_CALLBACK_URL:
        raise RuntimeError(
            "MPESA_CALLBACK_URL not set - Daraja needs a public HTTPS URL to "
            "POST the payment result to."
        )

    token = await get_access_token()
    password, timestamp = _password_and_timestamp()
    payload = {
        "BusinessShortCode": MPESA_SHORTCODE,
        "Password": password,
        "Timestamp": timestamp,
        "TransactionType": "CustomerPayBillOnline",
        "Amount": int(amount),
        "PartyA": phone,
        "PartyB": MPESA_SHORTCODE,
        "PhoneNumber": phone,
        "CallBackURL": MPESA_CALLBACK_URL,
        "AccountReference": tx_id,
        "TransactionDesc": f"SafeTrade {tx_id}",
    }
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post(
            f"{BASE_URL}/mpesa/stkpush/v1/processrequest",
            headers={"Authorization": f"Bearer {token}"},
            json=payload,
        )
        print("STK push:", r.status_code, r.text)
        r.raise_for_status()
        return r.json()


def parse_callback(data: dict) -> dict:
    """Extracts what bot.py/main.py care about from Daraja's async STK
    callback POST body. Returns:
      {checkout_request_id, success, result_desc, amount, receipt, phone}
    `amount`/`receipt`/`phone` are only populated when success is True -
    Daraja omits CallbackMetadata on failure/cancellation.
    """
    stk = (data.get("Body") or {}).get("stkCallback") or {}
    out = {
        "checkout_request_id": stk.get("CheckoutRequestID"),
        "success": stk.get("ResultCode") == 0,
        "result_desc": stk.get("ResultDesc"),
        "amount": None,
        "receipt": None,
        "phone": None,
    }
    items = ((stk.get("CallbackMetadata") or {}).get("Item")) or []
    for item in items:
        name, value = item.get("Name"), item.get("Value")
        if name == "Amount":
            out["amount"] = value
        elif name == "MpesaReceiptNumber":
            out["receipt"] = value
        elif name == "PhoneNumber":
            out["phone"] = value
    return out
