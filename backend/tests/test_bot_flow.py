"""
Offline logic test for bot.py's state machine. Monkeypatches db.py's
Supabase-backed functions with an in-memory fake store, so this runs without
needing a live Supabase connection - useful for CI or a quick sanity check
after changing bot.py.

Run with: python3 tests/test_bot_flow.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db  # noqa: E402

# ---------------------------------------------------------------- fake store
_transactions = {}
_sessions = {}
_tx_counter = [1000]


def fake_get_session(wa_id):
    return dict(_sessions.get(
        wa_id,
        {"wa_id": wa_id, "role": "none", "active_tx": None, "step": "START", "draft": {}},
    ))


def fake_save_session(wa_id, role, active_tx, step, draft=None):
    _sessions[wa_id] = {
        "wa_id": wa_id, "role": role, "active_tx": active_tx, "step": step, "draft": draft or {},
    }


def fake_clear_session(wa_id):
    fake_save_session(wa_id, role="none", active_tx=None, step="START", draft={})


def fake_create_transaction(seller_phone):
    _tx_counter[0] += 1
    tx_id = f"TX{_tx_counter[0]}"
    row = {
        "tx_id": tx_id, "seller_phone": seller_phone, "buyer_phone": None,
        "item": None, "amount": None, "shipping": 0, "fee": 0, "total": None,
        "status": "NEGOTIATING", "seller_confirmed": False, "buyer_confirmed": False,
        "dispatch_proof": None, "dispute_note": None,
    }
    _transactions[tx_id] = row
    return dict(row)


def fake_get_transaction(tx_id):
    return dict(_transactions[tx_id]) if tx_id in _transactions else None


def fake_update_transaction(tx_id, **fields):
    _transactions[tx_id].update(fields)
    return dict(_transactions[tx_id])


def fake_find_open_transaction_between(seller_phone, buyer_phone):
    candidates = [
        row for row in _transactions.values()
        if row["seller_phone"] == seller_phone
        and row["buyer_phone"] == buyer_phone
        and row["status"] not in db.TERMINAL_STATUSES
    ]
    return dict(candidates[-1]) if candidates else None


db.get_session = fake_get_session
db.save_session = fake_save_session
db.clear_session = fake_clear_session
db.create_transaction = fake_create_transaction
db.get_transaction = fake_get_transaction
db.update_transaction = fake_update_transaction
db.find_open_transaction_between = fake_find_open_transaction_between
db.TERMINAL_STATUSES = {"COMPLETED", "REFUNDED", "CLOSED"}

import bot  # noqa: E402

SELLER = "254700000001"
BUYER = "254711111112"

failures = []


def check(label, cond):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {label}")
    if not cond:
        failures.append(label)


def send(wa_id, text):
    return bot.handle_message(wa_id, text)


def new_deal(initiator, other, initiator_role="SELLER"):
    """DEAL -> state role -> give the other party's number -> lands in
    NEGOTIATING (or resumes an existing open deal for this pair). Returns
    the initiator's tx_id."""
    send(initiator, "DEAL")
    send(initiator, initiator_role)
    r = send(initiator, other)
    return _sessions[initiator]["active_tx"], r


# ---- Full happy-path: negotiate, buyer pays, seller ships, buyer releases ----
r = send(SELLER, "DEAL")
check("DEAL asks which role the initiator is playing", "seller" in r["reply"].lower() and "buyer" in r["reply"].lower())

r = send(SELLER, "SELLER")
check("role select asks for the buyer's number", "buyer" in r["reply"].lower() and "number" in r["reply"].lower())

r = send(SELLER, BUYER)
tx_id = _sessions[SELLER]["active_tx"]
check("transaction created in NEGOTIATING", fake_get_transaction(tx_id)["status"] == "NEGOTIATING")
check("buyer gets an intro notification", len(r["notify"]) == 1 and r["notify"][0][0] == BUYER)
check(
    "buyer's intro says they were introduced by the seller and explains escrow",
    "introduced" in r["notify"][0][1].lower() and "seller" in r["notify"][0][1].lower() and "escrow" in r["notify"][0][1].lower(),
)
check("buyer session seeded before buyer ever messaged", _sessions[BUYER]["role"] == "buyer")

r = send(SELLER, "Bag 3000")
check("seller's stated item/price relayed to buyer", r["notify"][0][0] == BUYER and "Bag 3000" in r["notify"][0][1])
check("terms captured on the transaction", fake_get_transaction(tx_id)["item"] and fake_get_transaction(tx_id)["amount"] == 3000)

r = send(BUYER, "sawa")
check("buyer agreement relayed to seller, not yet finalized", r["notify"][0][0] == SELLER)
check("buyer_confirmed set, seller_confirmed still false", fake_get_transaction(tx_id)["buyer_confirmed"] and not fake_get_transaction(tx_id)["seller_confirmed"])
check("still negotiating (seller hasn't confirmed yet)", fake_get_transaction(tx_id)["status"] == "NEGOTIATING")

r = send(SELLER, "yes")
check("both confirmed -> moves to WAITING_PAYMENT", fake_get_transaction(tx_id)["status"] == "WAITING_PAYMENT")
check("seller gets a summary reply", "agreed" in r["reply"].lower())
check("buyer gets payment instructions", any("pay" in msg.lower() for _, msg in r["notify"]))
check(
    "agreement triggers an stk_push action for the buyer's total",
    r.get("actions") == [{"type": "stk_push", "tx_id": tx_id, "phone": BUYER, "amount": fake_get_transaction(tx_id)["total"]}],
)

r = send(BUYER, "PAID")
check("buyer PAID -> status PAID", fake_get_transaction(tx_id)["status"] == "PAID")
check("seller notified of payment", r["notify"][0][0] == SELLER)
check("PAID fallback returns no further actions", r.get("actions") == [])

r = send(SELLER, "SHIPPED G4S WB4471")
check("seller SHIPPED -> status SHIPPED", fake_get_transaction(tx_id)["status"] == "SHIPPED")
check("dispatch proof captured", fake_get_transaction(tx_id)["dispatch_proof"] == "SHIPPED G4S WB4471")
check("buyer notified of shipment", r["notify"][0][0] == BUYER)

r = send(BUYER, "RELEASE")
check("buyer RELEASE -> status DELIVERED", fake_get_transaction(tx_id)["status"] == "DELIVERED")

r = send(BUYER, "YES")
check("final YES -> status COMPLETED", fake_get_transaction(tx_id)["status"] == "COMPLETED")
check("seller notified funds released", r["notify"][0][0] == SELLER)
check("both sessions cleared after completion", _sessions[SELLER]["active_tx"] is None and _sessions[BUYER]["active_tx"] is None)

# ---- mark_paid() is the shared path used by both the buyer's manual PAID
# fallback (above) and the M-Pesa STK push callback (main.py) - exercise it
# directly the way the callback route does, with no wa_id "actor" involved.
tx4, _ = new_deal(SELLER, BUYER)
send(SELLER, "Watch 1000")
send(BUYER, "sawa")
send(SELLER, "yes")
check("tx4 waiting on payment before mpesa callback", fake_get_transaction(tx4)["status"] == "WAITING_PAYMENT")
notifications = bot.mark_paid(tx4)
check("mark_paid moves status to PAID", fake_get_transaction(tx4)["status"] == "PAID")
check("mark_paid notifies both buyer and seller", {p for p, _ in notifications} == {BUYER, SELLER})
check("mark_paid is a no-op if called again (already PAID)", bot.mark_paid(tx4) == [])
# Clean up so tx4 doesn't leak into the next section's fresh deal - PAID is
# non-terminal, and later sections re-use SELLER/BUYER, so leaving it open
# would make find_open_transaction_between() resume tx4 instead of minting
# a fresh transaction for those sections.
db.update_transaction(tx4, status="CLOSED")
db.clear_session(SELLER)
db.clear_session(BUYER)

# ---- mpesa.parse_callback() reads Daraja's async STK callback shape ----
import mpesa  # noqa: E402

success_payload = {
    "Body": {
        "stkCallback": {
            "CheckoutRequestID": "ws_CO_123",
            "ResultCode": 0,
            "ResultDesc": "The service request is processed successfully.",
            "CallbackMetadata": {
                "Item": [
                    {"Name": "Amount", "Value": 1000},
                    {"Name": "MpesaReceiptNumber", "Value": "NLJ7RT61SV"},
                    {"Name": "PhoneNumber", "Value": 254712345678},
                ]
            },
        }
    }
}
parsed = mpesa.parse_callback(success_payload)
check("parse_callback reads success + receipt", parsed["success"] and parsed["receipt"] == "NLJ7RT61SV")
check("parse_callback reads checkout id", parsed["checkout_request_id"] == "ws_CO_123")

cancelled_payload = {
    "Body": {
        "stkCallback": {
            "CheckoutRequestID": "ws_CO_456",
            "ResultCode": 1032,
            "ResultDesc": "Request cancelled by user.",
        }
    }
}
parsed2 = mpesa.parse_callback(cancelled_payload)
check("parse_callback reads cancellation as not success", not parsed2["success"])
check("parse_callback has no receipt on cancellation", parsed2["receipt"] is None)

# ---- Either side can initiate: buyer starts DEAL and introduces the seller ----
send(BUYER, "DEAL")
r = send(BUYER, "BUYER")
check("buyer role-select asks for the seller's number", "seller" in r["reply"].lower() and "number" in r["reply"].lower())
r = send(BUYER, SELLER)
tx5 = _sessions[BUYER]["active_tx"]
check("buyer-initiated deal lands both parties on the same tx_id", _sessions[SELLER]["active_tx"] == tx5)
check(
    "seller phone/buyer phone assigned correctly even though buyer initiated",
    fake_get_transaction(tx5)["seller_phone"] == SELLER and fake_get_transaction(tx5)["buyer_phone"] == BUYER,
)
check(
    "seller's intro says they were introduced by the buyer",
    "introduced" in r["notify"][0][1].lower() and "buyer" in r["notify"][0][1].lower(),
)
db.update_transaction(tx5, status="CLOSED")
db.clear_session(SELLER)
db.clear_session(BUYER)

# ---- Resuming an existing open transaction instead of minting a new tx_id ----
tx6, _ = new_deal(SELLER, BUYER)
send(SELLER, "Hat 800")
# Simulate the seller's side losing its session (page reload, Reset demo,
# server restart mid-test, etc.) while the buyer is still sitting on the
# open transaction - re-linking the same pair should resume tx6, not
# create a new transaction that leaves the two sides desynced.
db.clear_session(SELLER)
send(SELLER, "DEAL")
send(SELLER, "SELLER")
r = send(SELLER, BUYER)
check("re-linking the same pair resumes the existing transaction", _sessions[SELLER]["active_tx"] == tx6)
check("resumed reply says reconnected", "reconnected" in r["reply"].lower())
check("buyer's tx_id still matches after seller resumes", _sessions[BUYER]["active_tx"] == tx6)
db.update_transaction(tx6, status="CLOSED")
db.clear_session(SELLER)
db.clear_session(BUYER)

# ---- Terms change resets confirmation ----
tx2, _ = new_deal(SELLER, BUYER)
send(SELLER, "Phone 5000")
send(BUYER, "sawa")
check("buyer confirmed the 5000 phone", fake_get_transaction(tx2)["buyer_confirmed"])
send(SELLER, "actually 4500")
check("changing the price resets buyer's confirmation", not fake_get_transaction(tx2)["buyer_confirmed"])
check("new amount recorded", fake_get_transaction(tx2)["amount"] == 4500)
db.update_transaction(tx2, status="CLOSED")
db.clear_session(SELLER)
db.clear_session(BUYER)

# ---- Dispute path ----
tx3, _ = new_deal(SELLER, BUYER)
send(SELLER, "Shoes 2000")
send(BUYER, "sawa")
send(SELLER, "yes")
send(BUYER, "PAID")
r = send(SELLER, "DISPUTE item was fake")
check("dispute freezes transaction", fake_get_transaction(tx3)["status"] == "DISPUTE")
check("dispute note captured", fake_get_transaction(tx3)["dispute_note"] == "item was fake")
r = send(BUYER, "STATUS")
check("frozen transaction blocks normal flow", "dispute" in r["reply"].lower())

# ---- Admin path (unauthorized) ----
r = send("999999", f"ADMIN RELEASE {tx3}")
check("non-admin number rejected", "not authorized" in r["reply"].lower())

# ---- Admin path (authorized) ----
import config  # noqa: E402
config.ADMIN_NUMBERS = {"254799999999"}
import importlib  # noqa: E402
importlib.reload(bot)
db.get_session = fake_get_session
db.save_session = fake_save_session
db.clear_session = fake_clear_session
db.create_transaction = fake_create_transaction
db.get_transaction = fake_get_transaction
db.update_transaction = fake_update_transaction

r = bot.handle_message("254799999999", f"ADMIN RELEASE {tx3}")
check("admin release resolves the dispute", fake_get_transaction(tx3)["status"] == "COMPLETED")
check("admin notifies both parties", len(r["notify"]) == 2)

print()
if failures:
    print(f"{len(failures)} check(s) FAILED:", failures)
    sys.exit(1)
print("All checks passed.")
