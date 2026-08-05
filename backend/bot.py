import re

import db
from ai import understand, phrase
from config import ADMIN_NUMBERS, FEE_FLAT, FEE_PERCENT, MPESA_SHORTCODE

# NOTE: conversation + transaction state now lives in Supabase (see db.py),
# not in an in-memory dict, so it survives restarts and lets the bot track
# the buyer and seller as two separate WhatsApp numbers on the same deal.

# Till/paybill shown as the manual fallback if the M-Pesa STK push isn't
# configured yet, or the buyer doesn't complete it. Sourced from config so
# there's one place to set the real shortcode once you have it.
PAYBILL = MPESA_SHORTCODE


def money(n):
    return f"KES {int(n or 0):,}"


def calc_fee(amount: int, shipping: int) -> int:
    pct = round((amount + shipping) * FEE_PERCENT / 100)
    return FEE_FLAT + pct


def normalize_phone(raw: str):
    """Light heuristic: strips non-digits, expands a leading 0 (07...) to
    254, and requires at least 10 digits left. Good enough for MVP; doesn't
    validate the number is real or on WhatsApp."""
    digits = re.sub(r"\D", "", raw or "")
    if not digits:
        return None
    if digits.startswith("0") and len(digits) == 10:
        digits = "254" + digits[1:]
    if 10 <= len(digits) <= 15:
        return digits
    return None


def mark_paid(tx_id: str, txn: dict | None = None) -> list:
    """Moves a WAITING_PAYMENT transaction to PAID and returns the WhatsApp
    notifications for both parties: [(phone, message), ...]. Shared by the
    buyer's manual "PAID" fallback and the M-Pesa STK push callback (see
    main.py's /mpesa/callback), so both paths notify identically regardless
    of which one actually confirmed the payment.
    """
    txn = txn or db.get_transaction(tx_id)
    if not txn or txn["status"] != "WAITING_PAYMENT":
        return []
    db.update_transaction(tx_id, status="PAID")
    db.save_session(txn["buyer_phone"], role="buyer", active_tx=tx_id, step="PAID", draft={})
    db.save_session(txn["seller_phone"], role="seller", active_tx=tx_id, step="PAID", draft={})
    return [
        (txn["buyer_phone"], "Payment received and held in escrow \U0001F512 Waiting for the seller to ship."),
        (
            txn["seller_phone"],
            f"Buyer paid for {tx_id} ✅ Please ship the item, then reply "
            "SHIPPED with the courier/waybill details.",
        ),
    ]


def handle_message(wa_id: str, text: str) -> dict:
    """
    Returns {"reply": str, "notify": [...], "actions": [...], "buttons": [...]}.
    `reply` is sent back to wa_id (whoever just messaged); `notify` is zero or
    more extra WhatsApp sends to the *other* party in the transaction - each
    entry is either (other_wa_id, str) or (other_wa_id, str, buttons) - this
    is how the buyer and seller each get told about the other's actions.
    `actions` is zero or more side effects that need real I/O (e.g. an M-Pesa
    STK push) that this pure function can't perform itself - the caller
    (main.py) executes them after handling the WhatsApp sends. `buttons`, if
    present, is a list of {"id", "title"} reply buttons to attach to `reply`
    itself (WhatsApp interactive buttons; the browser test client renders
    them as clickable chips that send the button's id as if typed).
    """
    t = (text or "").strip()

    def result(msg, notify=None, actions=None, buttons=None):
        return {"reply": msg, "notify": notify or [], "actions": actions or [], "buttons": buttons or []}

    # ---- Admin commands: independent of any session, checked first ----
    if t.strip().upper().startswith("ADMIN "):
        return _handle_admin(wa_id, t)

    session = db.get_session(wa_id)
    role = session["role"]
    step = session["step"]
    active_tx = session["active_tx"]
    draft = session.get("draft") or {}

    txn = db.get_transaction(active_tx) if active_tx else None

    # ---- Dispute: either party on an active, non-final transaction can raise one ----
    if txn and t.strip().upper().startswith("DISPUTE") and txn["status"] not in db.TERMINAL_STATUSES:
        note = t[len("DISPUTE"):].strip() or "no reason given"
        db.update_transaction(txn["tx_id"], status="DISPUTE", dispute_note=note)
        other = txn["buyer_phone"] if role == "seller" else txn["seller_phone"]
        notify = (
            [(other, f"{txn['tx_id']} has been flagged for dispute review by the other party. An admin will follow up.")]
            if other
            else []
        )
        return result(f"{txn['tx_id']} has been flagged for dispute review. An admin will follow up.", notify=notify)

    if txn and txn["status"] == "DISPUTE":
        return result(f"{txn['tx_id']} is under dispute review. An admin will contact you shortly.")

    # AI understanding of the message (English/Swahili/Sheng). Python still
    # owns every number and state transition - the model never computes
    # totals, invents a transaction ID, or moves money.
    u = understand(step, t)
    intent = u.get("intent", "OTHER")
    lang = u.get("language", "en")

    def reply(msg_en: str) -> str:
        return phrase(msg_en, lang)

    # ---- Intents available from any step - EXCEPT while actively
    # negotiating. Once a deal is linked and the two parties are chatting
    # about item/price, the bot's job is to stay quiet and just relay (see
    # the NEGOTIATING block below) - it shouldn't jump in and answer on
    # either party's behalf. Without this guard, the AI classifier will
    # sometimes read completely ordinary negotiation chatter aimed at the
    # *other party* - e.g. a buyer asking the seller "how much was the bag?"
    # - as a QUESTION for the bot, and reply with a canned "how SafeTrade
    # works" blurb instead of relaying it, which looks exactly like the bot
    # butting into a conversation that isn't its business yet. STATUS is
    # deliberately left available even mid-negotiation below - typing the
    # literal word STATUS is an explicit, unambiguous request for a
    # progress check, not something that can be mistaken for banter aimed
    # at the other party.
    negotiating = bool(txn and txn["status"] == "NEGOTIATING")

    if not negotiating and intent == "GREETING":
        if active_tx and txn:
            return result(reply(
                f"You have an active transaction {txn['tx_id']} ({txn['status']}). "
                "Type STATUS to check it."
            ))
        db.clear_session(wa_id)
        return result(reply(
            "Hi, I'm SafeTrade \U0001F6E1 — I hold a buyer's money safely in escrow "
            "until they receive the item.\n\nType DEAL to start a protected deal, whether "
            "you're the buyer or the seller."
        ))

    if not negotiating and intent == "QUESTION" and u.get("answer"):
        return result(reply(u["answer"]))

    if intent == "STATUS":
        if txn and txn["status"] == "NEGOTIATING":
            item = txn.get("item") or "not yet stated"
            amt = money(txn["amount"]) if txn.get("amount") is not None else "not yet stated"
            return result(reply(
                f"{txn['tx_id']} — still agreeing on terms.\nItem: {item}\nPrice: {amt}\n"
                f"Confirmed — seller: {'yes' if txn.get('seller_confirmed') else 'no'}, "
                f"buyer: {'yes' if txn.get('buyer_confirmed') else 'no'}."
            ))
        if txn:
            return result(reply(
                f"{txn['tx_id']} — status {txn['status']}, total {money(txn.get('total'))}."
            ))
        return result(reply("No active deal yet. Type DEAL to start one."))

    # ---- Pre-transaction: either party can kick off a deal and introduce
    # the other side (no active_tx yet). The initiator says which role
    # they're playing, then gives the other party's number - the bot then
    # links both numbers into the same transaction, resuming an existing
    # open one between this exact pair if there is one, rather than always
    # minting a new tx_id when the same two people start talking again. ----
    if not active_tx:
        if step == "START":
            if intent == "START_DEAL":
                db.save_session(wa_id, role="none", active_tx=None, step="ROLE_SELECT", draft={})
                return result(reply(
                    "Let's set up a protected deal. Are you the SELLER or the BUYER?"
                ))
            return result(reply("Type DEAL to start a protected sale or purchase, or HI for the menu."))

        if step == "ROLE_SELECT":
            low = t.lower()
            if "sell" in low:
                my_role = "seller"
            elif "buy" in low:
                my_role = "buyer"
            else:
                return result(reply("Just reply SELLER or BUYER - which one are you in this deal?"))

            other_role = "buyer" if my_role == "seller" else "seller"
            db.save_session(wa_id, role=my_role, active_tx=None, step="OTHER_PHONE", draft={})
            return result(reply(
                f"Got it, you're the {my_role}. What's the {other_role}'s WhatsApp number? "
                "(e.g. 2547XXXXXXXX)"
            ))

        if step == "OTHER_PHONE":
            other_phone = normalize_phone(t)
            if not other_phone:
                return result(reply(
                    "That doesn't look like a valid number. Send it including the country "
                    "code, e.g. 2547XXXXXXXX."
                ))
            if other_phone == wa_id:
                return result(reply("That can't be your own number. Send the other party's WhatsApp number."))

            my_role = role  # set at the ROLE_SELECT step just now
            other_role = "buyer" if my_role == "seller" else "seller"
            seller_phone = wa_id if my_role == "seller" else other_phone
            buyer_phone = other_phone if my_role == "seller" else wa_id

            # Same two people already mid-deal? Resume it instead of minting
            # a new tx_id - otherwise the two sides could end up pointed at
            # two different transactions if one of them restarts DEAL.
            existing = db.find_open_transaction_between(seller_phone, buyer_phone)
            if existing:
                tx_id = existing["tx_id"]
                resumed_status = existing["status"]
            else:
                new_txn = db.create_transaction(seller_phone=seller_phone)
                db.update_transaction(new_txn["tx_id"], buyer_phone=buyer_phone)
                tx_id = new_txn["tx_id"]
                resumed_status = None

            resume_step = resumed_status if resumed_status in (
                "NEGOTIATING", "WAITING_PAYMENT", "PAID", "SHIPPED", "DELIVERED"
            ) else "NEGOTIATING"

            db.save_session(seller_phone, role="seller", active_tx=tx_id, step=resume_step, draft={})
            db.save_session(buyer_phone, role="buyer", active_tx=tx_id, step=resume_step, draft={})

            if existing:
                self_msg = (
                    f"Reconnected to your existing deal {tx_id} with the {other_role} "
                    f"({resumed_status}). Type STATUS to see where it's at."
                )
                other_msg = (
                    f"The {my_role} reconnected via SafeTrade \U0001F6E1 ({tx_id}). "
                    "Type STATUS to see where your deal's at."
                )
            else:
                self_msg = (
                    f"You're connected via SafeTrade \U0001F6E1 ({tx_id}) with the {other_role}. "
                    "I'll hold the buyer's payment safely in escrow until they confirm receipt. "
                    "Chat here about the item and price — once you both agree, I'll ask the "
                    "buyer to pay."
                )
                other_msg = (
                    f"Hi, you've been introduced by the {my_role} via SafeTrade \U0001F6E1 ({tx_id}) "
                    "— I'm the escrow bot: I hold the buyer's payment safely until they confirm "
                    "they've received the item, then release it to the seller. Chat here about "
                    "the item and price — once you both agree, I'll ask the buyer to pay."
                )
            return result(reply(self_msg), notify=[(other_phone, other_msg)])

        # Unrecognized step for a not-yet-created deal - reset rather than crash.
        db.clear_session(wa_id)
        return result(reply("Type HI for the menu."))

    # ---- Negotiating: bot relays messages between buyer and seller,
    # listens for item/price/shipping, and once all three are known, holds
    # the conversation on an explicit Confirm/Deny prompt before payment. ----
    if txn["status"] == "NEGOTIATING":
        tx_id = txn["tx_id"]
        seller_phone, buyer_phone = txn["seller_phone"], txn["buyer_phone"]
        other_phone = buyer_phone if role == "seller" else seller_phone
        confirm_id, deny_id = f"CONFIRM_{tx_id}", f"DENY_{tx_id}"
        raw = t.strip().upper()
        label = "Seller" if role == "seller" else "Buyer"

        # ---- DENY (button tap, or its literal text equivalent): explicit
        # rejection of the terms just shown - clears both confirmations and
        # drops everyone back into open bargaining. ----
        if raw in (deny_id, "DENY"):
            db.update_transaction(tx_id, seller_confirmed=False, buyer_confirmed=False)
            db.save_session(seller_phone, role="seller", active_tx=tx_id, step="NEGOTIATING", draft={})
            db.save_session(buyer_phone, role="buyer", active_tx=tx_id, step="NEGOTIATING", draft={})
            return result(
                reply("No problem - what would you like to change?"),
                notify=[(other_phone, f"The {label.lower()} didn't accept those terms — over to you two to work it out.")],
            )

        # ---- CONFIRM (button tap, or its literal text equivalent): the
        # *only* way seller_confirmed/buyer_confirmed ever get set now - a
        # stray "ok"/"sawa" typed mid-chat no longer silently counts as
        # agreeing to a price. Only valid once this party has actually been
        # shown the Confirm/Deny prompt (step == AWAITING_CONFIRM). ----
        if raw in (confirm_id, "CONFIRM"):
            if step != "AWAITING_CONFIRM":
                return result(reply(
                    "There's nothing to confirm yet - once the item, price and shipping "
                    "are all set I'll show you both a Confirm/Deny prompt."
                ))
            flag = "seller_confirmed" if role == "seller" else "buyer_confirmed"
            txn = db.update_transaction(tx_id, **{flag: True})
            db.save_session(wa_id, role=role, active_tx=tx_id, step="NEGOTIATING", draft={})

            if not (txn.get("seller_confirmed") and txn.get("buyer_confirmed")):
                return result(
                    reply("Locked in your side ✅ Waiting for the other party to confirm too."),
                    notify=[(other_phone, f"The {label.lower()} confirmed the terms ✅ Your turn - tap Confirm or Deny above.")],
                )

            # Both confirmed - finalize and move to payment.
            shipping = txn.get("shipping") or 0
            amount = txn["amount"]
            fee = calc_fee(amount, shipping)
            total = amount + shipping + fee
            db.update_transaction(tx_id, shipping=shipping, fee=fee, total=total, status="WAITING_PAYMENT")
            db.save_session(seller_phone, role="seller", active_tx=tx_id, step="WAITING_PAYMENT", draft={})
            db.save_session(buyer_phone, role="buyer", active_tx=tx_id, step="WAITING_PAYMENT", draft={})

            fee_line = f"\n• Fee: {money(fee)}" if fee else ""
            summary = (
                f"Both parties agreed ✅ ({tx_id})\n\n"
                f"• Item: {txn['item']}\n• Price: {money(amount)}\n• Shipping: {money(shipping)}{fee_line}\n"
                f"• Total: {money(total)}\n\n"
            )
            mpesa_phone = txn.get("mpesa_phone") or buyer_phone
            buyer_msg = summary + (
                f"Buyer, sending an M-Pesa prompt to {mpesa_phone} for {money(total)} — "
                "enter your PIN to pay. SafeTrade holds it in escrow until you confirm receipt.\n\n"
                f"Paying from a different number? Just reply with that M-Pesa number and I'll "
                f"resend the prompt there.\n\n"
                f"Didn't get the prompt? Reply PAID once you've sent {money(total)} to "
                f"Till {PAYBILL}, Account {tx_id}."
            )
            seller_msg = summary + "Waiting for the buyer to pay."

            sender_msg = seller_msg if role == "seller" else buyer_msg
            other_msg = buyer_msg if role == "seller" else seller_msg
            notify = [(other_phone, other_msg)]
            # Bot doesn't send M-Pesa requests itself (no I/O here) - it just
            # signals what's needed; main.py does the actual STK push after
            # sending these WhatsApp messages, and falls back silently to
            # the "reply PAID" path above if M-Pesa isn't configured or the
            # push call fails.
            actions = [{"type": "stk_push", "tx_id": tx_id, "phone": mpesa_phone, "amount": total}]
            return result(reply(sender_msg), notify=notify, actions=actions)

        # ---- Ordinary chat ----
        fields = {}
        if u.get("item"):
            fields["item"] = u["item"]
        if u.get("amount") is not None:
            fields["amount"] = int(u["amount"])
        if u.get("shipping") is not None:
            fields["shipping"] = int(u["shipping"])
        terms_changed = bool(fields)

        # A prompt is already up for this party (step == AWAITING_CONFIRM)
        # and this message isn't Confirm/Deny or a genuine change to the
        # terms - hold it back instead of relaying, so the conversation
        # can't just drift past an unresolved yes/no. A real renegotiation
        # attempt (new price, different item, etc.) still goes through and
        # implicitly reopens bargaining, same as an explicit Deny would.
        if step == "AWAITING_CONFIRM" and not terms_changed:
            return result(reply(
                "Tap Confirm or Deny above first - once you've responded you can keep chatting."
            ))

        if terms_changed:
            # Terms changed (or were just stated) - any earlier confirmation
            # no longer applies to the new numbers.
            fields["seller_confirmed"] = False
            fields["buyer_confirmed"] = False
            txn = db.update_transaction(tx_id, **fields)
            db.save_session(seller_phone, role="seller", active_tx=tx_id, step="NEGOTIATING", draft={})
            db.save_session(buyer_phone, role="buyer", active_tx=tx_id, step="NEGOTIATING", draft={})

        # Shipping has to be *explicitly* known - a real cost, or 0 for a
        # pickup/no-delivery deal - never silently assumed. Treating "not
        # mentioned yet" as "0" (or worse, letting a misread number slide
        # straight into the total) is how a deal used to reach the payment
        # step with a shipping figure neither side actually agreed to.
        have_terms = (
            bool(txn.get("item"))
            and txn.get("amount") is not None
            and txn.get("shipping") is not None
        )

        # Relay the message labeled with who actually said it. On real
        # WhatsApp every message either party receives comes from the same
        # "SafeTrade" business number no matter what - there's no way to
        # make it look like it's from the other person's own number - so
        # without a label it reads as if the bot itself is asking "how much
        # was the bag?" on the seller's behalf. The label is what makes it
        # legible as a forwarded message instead.
        notify = [(other_phone, f"{label}: {t}")] if other_phone else []

        # Whenever the terms actually change, proactively recap them to
        # BOTH sides in one clear, structured message. Once all three
        # (item/price/shipping) are known, this comes with a real
        # Confirm/Deny prompt and BOTH sessions move to AWAITING_CONFIRM -
        # that's what blocks further idle chat above until one is tapped.
        recap_for_sender, buttons = "", None
        if terms_changed:
            item_line = txn.get("item") or "not yet stated"
            price_line = money(txn["amount"]) if txn.get("amount") is not None else "not yet stated"
            if txn.get("shipping") is not None:
                shipping_line = money(txn["shipping"])
            else:
                shipping_line = (
                    'not yet stated - reply a cost, or "no shipping"/"pickup" if there isn\'t one'
                )
            recap = (
                f"\U0001F4CB {tx_id} terms so far:\n"
                f"• Item: {item_line}\n• Price: {price_line}\n• Shipping: {shipping_line}\n\n"
            )
            if have_terms:
                recap += "Tap Confirm if this is right, or Deny to keep bargaining."
                buttons = [
                    {"id": confirm_id, "title": "✅ Confirm"},
                    {"id": deny_id, "title": "❌ Deny"},
                ]
                db.save_session(seller_phone, role="seller", active_tx=tx_id, step="AWAITING_CONFIRM", draft={})
                db.save_session(buyer_phone, role="buyer", active_tx=tx_id, step="AWAITING_CONFIRM", draft={})
            else:
                recap += "Once all three are set, I'll show you both a Confirm/Deny prompt."
            if other_phone:
                notify.append((other_phone, recap, buttons))
            recap_for_sender = recap

        return result(
            reply(recap_for_sender) if recap_for_sender else "",
            notify=notify,
            buttons=buttons,
        )

    # ---- Post-transaction: branch on transaction status + this user's role ----
    status = txn["status"]
    tx_id = txn["tx_id"]
    total = txn.get("total")

    if status == "WAITING_PAYMENT":
        if role == "buyer":
            if intent == "AFFIRM":
                # Manual fallback for when the buyer pays before/without the
                # STK push completing (push not configured, missed it,
                # etc.) - mark_paid() is the same path the M-Pesa callback
                # uses, so both ways of confirming payment notify identically.
                notifications = mark_paid(tx_id, txn)
                buyer_msg = next((m for p, m in notifications if p == wa_id), "Payment noted.")
                others = [(p, m) for p, m in notifications if p != wa_id]
                return result(reply(buyer_msg), notify=others)

            # Buyer volunteering a different M-Pesa number than the WhatsApp
            # number they're chatting from (e.g. a shared/family WhatsApp
            # line but a personal M-Pesa line) - recognized by just being a
            # valid phone number on its own, distinct from their own wa_id.
            # Re-fires the STK push to the new number instead of the old one.
            mpesa_phone = normalize_phone(t)
            if mpesa_phone and mpesa_phone != wa_id:
                db.update_transaction(tx_id, mpesa_phone=mpesa_phone)
                return result(
                    reply(
                        f"Got it - sending the M-Pesa prompt for {money(total)} to "
                        f"{mpesa_phone} instead."
                    ),
                    actions=[{"type": "stk_push", "tx_id": tx_id, "phone": mpesa_phone, "amount": total}],
                )

            return result(reply(f"Waiting for your payment of {money(total)} for {tx_id}. Reply PAID once sent."))
        return result(reply(f"Waiting for the buyer to pay {money(total)} for {tx_id}."))

    if status == "PAID":
        if role == "seller":
            if intent == "AFFIRM":
                db.update_transaction(tx_id, status="SHIPPED", dispatch_proof=t)
                db.save_session(wa_id, role="seller", active_tx=tx_id, step="SHIPPED", draft={})
                db.save_session(txn["buyer_phone"], role="buyer", active_tx=tx_id, step="SHIPPED", draft={})
                return result(
                    reply("Dispatch noted. The buyer's been asked to confirm receipt."),
                    notify=[(
                        txn["buyer_phone"],
                        f"Your item for {tx_id} has shipped \U0001F4E6\nDetails: {t}\n\n"
                        "Once you receive and check it, reply RELEASE to pay the seller.",
                    )],
                )
            return result(reply("Reply SHIPPED with the courier/waybill details once you've sent the item."))
        return result(reply(f"Payment received for {tx_id}. Waiting for the seller to ship."))

    if status == "SHIPPED":
        if role == "buyer":
            if intent == "AFFIRM":
                db.update_transaction(tx_id, status="DELIVERED")
                db.save_session(wa_id, role="buyer", active_tx=tx_id, step="DELIVERED", draft={})
                return result(reply(f"Confirm: reply YES to release {money(total)} to the seller."))
            return result(reply("Reply RELEASE once you've received and checked the item."))
        return result(reply(f"Waiting for the buyer to confirm receipt of {tx_id}."))

    if status == "DELIVERED":
        if role == "buyer":
            if intent == "AFFIRM":
                db.update_transaction(tx_id, status="COMPLETED")
                db.clear_session(wa_id)
                db.clear_session(txn["seller_phone"])
                return result(
                    reply(f"Done ✅ Funds released to the seller. {tx_id} is complete.\n\nType DEAL to start another protected sale."),
                    notify=[(
                        txn["seller_phone"],
                        f"Buyer confirmed receipt and released payment ✅ {tx_id} is complete "
                        f"— {money(total)} is on its way to you.",
                    )],
                )
            return result(reply(f"Reply YES to release {money(total)} to the seller."))
        return result(reply(f"Waiting for the buyer's final release confirmation for {tx_id}."))

    # COMPLETED / REFUNDED / CLOSED shouldn't normally be reachable (sessions
    # get cleared on completion), but guard against stale sessions anyway.
    db.clear_session(wa_id)
    return result(reply(f"{tx_id} is already closed. Type DEAL to start a new one."))


def _handle_admin(wa_id: str, t: str) -> dict:
    def result(msg, notify=None):
        return {"reply": msg, "notify": notify or []}

    if wa_id not in ADMIN_NUMBERS:
        return result("You're not authorized to run admin commands.")

    parts = t.split()
    if len(parts) < 3:
        return result("Usage: ADMIN <PAID|SHIPPED|RELEASE|REFUND|CLOSE|STATUS> <TX_ID>")

    cmd = parts[1].upper()
    tx_id = parts[2].upper()
    txn = db.get_transaction(tx_id)
    if not txn:
        return result(f"No transaction found with id {tx_id}.")

    buyer, seller = txn.get("buyer_phone"), txn["seller_phone"]

    if cmd == "STATUS":
        return result(
            f"{tx_id}\nStatus: {txn['status']}\nItem: {txn.get('item')}\n"
            f"Amount: {money(txn.get('amount'))}  Shipping: {money(txn.get('shipping'))}  "
            f"Fee: {money(txn.get('fee'))}  Total: {money(txn.get('total'))}\n"
            f"Seller: {seller}  Buyer: {buyer}\n"
            f"Dispatch proof: {txn.get('dispatch_proof') or '-'}\n"
            f"Dispute note: {txn.get('dispute_note') or '-'}"
        )

    if cmd == "PAID":
        db.update_transaction(tx_id, status="PAID")
        notify = [(p, f"Admin marked {tx_id} as PAID.") for p in (buyer, seller) if p]
        return result(f"{tx_id} marked PAID.", notify=notify)

    if cmd == "SHIPPED":
        db.update_transaction(tx_id, status="SHIPPED")
        notify = [(p, f"Admin marked {tx_id} as SHIPPED.") for p in (buyer, seller) if p]
        return result(f"{tx_id} marked SHIPPED.", notify=notify)

    if cmd == "RELEASE":
        db.update_transaction(tx_id, status="COMPLETED")
        if buyer:
            db.clear_session(buyer)
        if seller:
            db.clear_session(seller)
        notify = [(p, f"Admin released funds for {tx_id}. Transaction complete.") for p in (buyer, seller) if p]
        return result(f"{tx_id} marked COMPLETED, funds released.", notify=notify)

    if cmd == "REFUND":
        db.update_transaction(tx_id, status="REFUNDED")
        if buyer:
            db.clear_session(buyer)
        if seller:
            db.clear_session(seller)
        notify = [(p, f"Admin refunded {tx_id}. The buyer's payment has been returned.") for p in (buyer, seller) if p]
        return result(f"{tx_id} marked REFUNDED.", notify=notify)

    if cmd == "CLOSE":
        db.update_transaction(tx_id, status="CLOSED")
        if buyer:
            db.clear_session(buyer)
        if seller:
            db.clear_session(seller)
        notify = [(p, f"Admin closed {tx_id}.") for p in (buyer, seller) if p]
        return result(f"{tx_id} closed.", notify=notify)

    return result("Unknown admin command. Use PAID, SHIPPED, RELEASE, REFUND, CLOSE, or STATUS.")
