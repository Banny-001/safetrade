"""
Supabase-backed persistence for transactions and per-number conversation
sessions. Replaces the old in-memory `sessions = {}` dict in bot.py so state
survives a server restart and two different WhatsApp numbers (buyer/seller)
can each have their own place in the same transaction.

Run migrations/001_create_escrow_tables.sql in the Supabase SQL Editor once
before using this.
"""
import random

from supabase import create_client, Client

from config import SUPABASE_URL, SUPABASE_KEY

_client: Client | None = None

TERMINAL_STATUSES = {"COMPLETED", "REFUNDED", "CLOSED"}


def get_client() -> Client:
    global _client
    if _client is None:
        if not SUPABASE_URL or not SUPABASE_KEY:
            raise RuntimeError(
                "SUPABASE_URL / SUPABASE_KEY not set - check .env and "
                "config.py."
            )
        _client = create_client(SUPABASE_URL, SUPABASE_KEY)
    return _client


# ---------------------------------------------------------------- sessions

def get_session(wa_id: str) -> dict:
    """Returns the session row for wa_id, or a fresh default if none exists."""
    res = get_client().table("sessions").select("*").eq("wa_id", wa_id).execute()
    if res.data:
        row = res.data[0]
        row.setdefault("draft", {})
        return row
    return {"wa_id": wa_id, "role": "none", "active_tx": None, "step": "START", "draft": {}}


def save_session(
    wa_id: str,
    role: str,
    active_tx: str | None,
    step: str,
    draft: dict | None = None,
) -> None:
    get_client().table("sessions").upsert(
        {
            "wa_id": wa_id,
            "role": role,
            "active_tx": active_tx,
            "step": step,
            "draft": draft or {},
        }
    ).execute()


def clear_session(wa_id: str) -> None:
    save_session(wa_id, role="none", active_tx=None, step="START", draft={})


# ----------------------------------------------------------- transactions

def _new_tx_id() -> str:
    """Random TXxxxx id, retried on the rare collision."""
    client = get_client()
    for _ in range(10):
        candidate = "TX" + str(random.randint(1000, 9999))
        existing = client.table("transactions").select("tx_id").eq(
            "tx_id", candidate
        ).execute()
        if not existing.data:
            return candidate
    raise RuntimeError("Could not generate a unique transaction id")


def create_transaction(seller_phone: str) -> dict:
    """Creates the shell of a deal as soon as the seller names the buyer's
    number. Item/amount/shipping are unknown yet - they're filled in as the
    two sides negotiate (see bot.py's NEGOTIATING handling)."""
    tx_id = _new_tx_id()
    row = {
        "tx_id": tx_id,
        "seller_phone": seller_phone,
        "buyer_phone": None,
        "item": None,
        "amount": None,
        "shipping": 0,
        "fee": 0,
        "total": None,
        "status": "NEGOTIATING",
        "seller_confirmed": False,
        "buyer_confirmed": False,
    }
    get_client().table("transactions").insert(row).execute()
    return row


def get_transaction(tx_id: str) -> dict | None:
    res = get_client().table("transactions").select("*").eq("tx_id", tx_id).execute()
    return res.data[0] if res.data else None


def update_transaction(tx_id: str, **fields) -> dict | None:
    """Updates arbitrary columns (e.g. status=..., buyer_phone=..., dispatch_proof=...)."""
    from datetime import datetime, timezone

    fields["updated_at"] = datetime.now(timezone.utc).isoformat()
    res = (
        get_client()
        .table("transactions")
        .update(fields)
        .eq("tx_id", tx_id)
        .execute()
    )
    return res.data[0] if res.data else None


def find_transaction_by_checkout_id(checkout_request_id: str) -> dict | None:
    """Looks up the transaction an M-Pesa STK push callback belongs to, by
    the CheckoutRequestID Daraja returned when the push was initiated."""
    if not checkout_request_id:
        return None
    res = (
        get_client()
        .table("transactions")
        .select("*")
        .eq("mpesa_checkout_request_id", checkout_request_id)
        .execute()
    )
    return res.data[0] if res.data else None


def find_open_transaction_between(seller_phone: str, buyer_phone: str) -> dict | None:
    """Most recent non-terminal transaction between this exact seller/buyer
    pair. Used so that when the same two people start a deal again (either
    one of them typing DEAL), the bot resumes the existing transaction
    instead of minting a new tx_id and leaving the two sides pointed at
    different transactions."""
    res = (
        get_client()
        .table("transactions")
        .select("*")
        .eq("seller_phone", seller_phone)
        .eq("buyer_phone", buyer_phone)
        .order("created_at", desc=True)
        .execute()
    )
    for row in res.data or []:
        if row["status"] not in TERMINAL_STATUSES:
            return row
    return None


def find_active_transaction(phone: str) -> dict | None:
    """Most recent non-terminal transaction where `phone` is buyer or seller."""
    client = get_client()
    res = (
        client.table("transactions")
        .select("*")
        .or_(f"seller_phone.eq.{phone},buyer_phone.eq.{phone}")
        .order("created_at", desc=True)
        .execute()
    )
    for row in res.data or []:
        if row["status"] not in TERMINAL_STATUSES:
            return row
    return None
