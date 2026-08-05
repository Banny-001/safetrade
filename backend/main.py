from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import db
import mpesa
from config import MPESA_SHORTCODE, VERIFY_TOKEN
from whatsapp import send_text, send_buttons
from bot import handle_message, mark_paid

app = FastAPI(title="SafeTrade")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def health():
    return {"status": "SafeTrade is running"}


async def _run_actions(actions: list):
    """Executes the side effects bot.py can't do itself (no I/O in that
    module by design - it just returns what's needed). Right now the only
    action is "stk_push"; failures are swallowed and logged rather than
    raised, so a broken/unconfigured M-Pesa integration never blocks the
    WhatsApp replies that already went out - the buyer's "reply PAID"
    fallback still works even if this fails.
    """
    for action in actions:
        if action.get("type") != "stk_push":
            continue
        try:
            resp = await mpesa.initiate_stk_push(action["phone"], action["amount"], action["tx_id"])
            checkout_id = resp.get("CheckoutRequestID")
            if checkout_id:
                db.update_transaction(action["tx_id"], mpesa_checkout_request_id=checkout_id)
        except Exception as e:
            print(f"STK push failed for {action.get('tx_id')}:", e)


# ---- Web chat (browser test client for the bot) ----
class ChatIn(BaseModel):
    session_id: str = "web"
    text: str


# ---- Dev-only reset for the browser test client ----
# The test client always reuses the same two fixed "phone numbers" for
# Seller/Buyer (see SafeTradeLiveChat.tsx). Real WhatsApp sessions persist in
# Supabase by design (so a real deal survives a restart) - but that means if
# a test run is ever abandoned mid-negotiation, the next visit resumes that
# stale session instead of starting fresh, and the two roles can end up
# pointed at two different, unrelated transactions (looks like the bot lost
# the thread / stopped relaying between them). This clears both sides back
# to a clean slate so a new DEAL always lands them on the same transaction.
class ResetIn(BaseModel):
    ids: list[str]


@app.post("/dev/reset")
def dev_reset(body: ResetIn):
    for wa_id in body.ids:
        db.clear_session(wa_id)
    return {"status": "reset", "ids": body.ids}


@app.post("/chat")
async def chat(body: ChatIn):
    # session_id is used as the wa_id directly (no "web:" prefix) so that two
    # browser tabs/roles can address each other by the same id a real
    # WhatsApp number would use - e.g. a seller entering "254700000002" as
    # the buyer's number will actually match a second test session using
    # that same id.
    #
    # NOTE: this endpoint deliberately does NOT call send_text()/the real
    # WhatsApp Graph API. It's the local browser test client talking to two
    # made-up demo numbers (see SELLER_ID/BUYER_ID in SafeTradeLiveChat.tsx)
    # that WhatsApp has never heard of - the frontend already renders
    # `notified` entries straight into the other role's thread itself, so
    # nothing needs to actually be sent over WhatsApp for the demo to work.
    # Previously this looped over `notify` and awaited send_text() for each
    # one, which meant every local test message triggered a real (and
    # doomed - fake numbers, unconfigured/expired token, etc.) call to
    # graph.facebook.com. That could hang for the full 20s httpx timeout or
    # throw, and since nothing below was wrapped in try/except, any of those
    # failures produced a bare 500 with no JSON body - the frontend's fetch
    # doesn't treat a non-2xx as an error, so it silently rendered nothing,
    # which is exactly the "I typed hi and nothing happened" symptom.
    try:
        result = handle_message(body.session_id, body.text)
        # notify entries are (to, msg) or (to, msg, buttons) - normalize to
        # the latter so the frontend always has a `buttons` key to check.
        notified = []
        for entry in result.get("notify", []):
            to, msg = entry[0], entry[1]
            btns = entry[2] if len(entry) > 2 else None
            notified.append({"to": to, "message": msg, "buttons": btns or []})
        await _run_actions(result.get("actions", []))
        return {"reply": result["reply"], "notified": notified, "buttons": result.get("buttons", [])}
    except Exception as e:
        print("Error handling /chat:", e)
        # Surface the failure as a bot message instead of a silent 500, so
        # the demo UI actually shows *something* went wrong (and what) - the
        # most common cause is Supabase not reachable/configured yet, e.g.
        # the migrations in backend/migrations/ haven't been run against the
        # project in SUPABASE_URL.
        return {
            "reply": f"⚠ Backend error: {e}",
            "notified": [],
            "buttons": [],
        }


# ---- WhatsApp webhook ----
@app.get("/webhook")
def verify(request: Request):
    p = request.query_params
    if p.get("hub.mode") == "subscribe" and p.get("hub.verify_token") == VERIFY_TOKEN:
        return Response(content=p.get("hub.challenge"), media_type="text/plain")
    return Response(status_code=403)


@app.post("/webhook")
async def receive(request: Request):
    data = await request.json()
    try:
        value = data["entry"][0]["changes"][0]["value"]
        messages = value.get("messages")
        if not messages:
            return {"status": "ignored"}

        msg = messages[0]
        wa_id = msg["from"]
        if msg.get("type") == "text":
            text = msg["text"]["body"]
        elif msg.get("type") == "interactive":
            # A tap on one of send_buttons()'s Confirm/Deny reply buttons -
            # WhatsApp reports it as an "interactive" message, not "text",
            # with the tapped button's id here. bot.py treats that id
            # (e.g. "CONFIRM_TX1234") exactly like the user typing it.
            text = (msg.get("interactive") or {}).get("button_reply", {}).get("id", "")
        else:
            text = ""

        result = handle_message(wa_id, text)
        # In "listen mode" the bot often has nothing to say back to whoever
        # just messaged (it's silently relaying to the other party instead),
        # so an empty reply is skipped rather than sent as a blank message.
        if result.get("reply"):
            if result.get("buttons"):
                await send_buttons(wa_id, result["reply"], result["buttons"])
            else:
                await send_text(wa_id, result["reply"])
        for entry in result.get("notify", []):
            to, notify_msg = entry[0], entry[1]
            btns = entry[2] if len(entry) > 2 else None
            if btns:
                await send_buttons(to, notify_msg, btns)
            else:
                await send_text(to, notify_msg)
        await _run_actions(result.get("actions", []))
    except Exception as e:
        print("Error handling webhook:", e)
    return {"status": "received"}


# ---- M-Pesa (Daraja) STK Push callback ----
# Safaricom POSTs here asynchronously once the buyer enters their PIN (or
# cancels/times out) - this is the actual payment confirmation, separate
# from and more trustworthy than the buyer's self-reported "PAID" text.
# Point MPESA_CALLBACK_URL (see config.py) at this route's public URL.
@app.post("/mpesa/callback")
async def mpesa_callback(request: Request):
    data = await request.json()
    try:
        info = mpesa.parse_callback(data)
        txn = db.find_transaction_by_checkout_id(info["checkout_request_id"])
        if not txn:
            print("M-Pesa callback: no transaction matches", info["checkout_request_id"])
            return {"ResultCode": 0, "ResultDesc": "Accepted"}

        if info["success"]:
            if info.get("receipt"):
                db.update_transaction(txn["tx_id"], mpesa_receipt=info["receipt"])
            for to, msg in mark_paid(txn["tx_id"]):
                await send_text(to, msg)
        elif txn["status"] == "WAITING_PAYMENT":
            # Prompt was cancelled, timed out, or failed - don't leave the
            # buyer stuck; point them at the manual fallback.
            await send_text(
                txn["buyer_phone"],
                f"The M-Pesa prompt for {txn['tx_id']} wasn't completed "
                f"({info.get('result_desc') or 'cancelled'}). Reply PAID once "
                f"you've sent it manually to Till {MPESA_SHORTCODE}, Account {txn['tx_id']}.",
            )
    except Exception as e:
        print("Error handling M-Pesa callback:", e)
    # Daraja expects a 200 + this shape regardless of outcome, or it'll retry.
    return {"ResultCode": 0, "ResultDesc": "Accepted"}
