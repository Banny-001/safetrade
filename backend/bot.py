import random

from ai import understand, phrase

# In-memory sessions keyed by WhatsApp id (phone).
# NOTE: this resets when the server restarts. Replace with Supabase for real use.
sessions = {}

PAYBILL = "4001234"


def money(n):
    return f"KES {int(n):,}"


def new_tx():
    return "TX" + str(random.randint(1000, 9999))


def handle_message(wa_id: str, text: str) -> str:
    t = (text or "").strip()
    s = sessions.get(wa_id, {"step": "START", "deal": {}})
    step = s["step"]
    deal = s["deal"]

    # OpenAI figures out what the user means (English/Swahili/Sheng, natural
    # phrasing) and pulls out any item/amount/shipping they mentioned. Python
    # still owns every number and state transition below - the model never
    # computes totals or invents a transaction ID.
    u = understand(step, t)
    intent = u.get("intent", "OTHER")
    lang = u.get("language", "en")

    def reply(msg_en: str) -> str:
        return phrase(msg_en, lang)

    # ---- Intents available from any step ----
    if intent == "GREETING":
        sessions[wa_id] = {"step": "START", "deal": {}}
        return reply(
            "Hi, I'm SafeTrade \U0001F6E1 — I hold a buyer's money safely in escrow "
            "until they receive the item.\n\nSeller, type DEAL to start a protected sale."
        )

    if intent == "QUESTION" and u.get("answer"):
        return reply(u["answer"])

    if intent == "STATUS":
        if deal.get("tx"):
            return reply(
                f"{deal['tx']} — currently at step {step}, "
                f"total {money(deal.get('total', deal.get('amount', 0)))}."
            )
        return reply("No active deal yet. Type DEAL to start one.")

    # ---- Step-specific flow ----
    if step == "START":
        if intent == "START_DEAL":
            s["step"] = "ITEM"
            sessions[wa_id] = s
            return reply("Let's protect this sale. What are you selling? (item description)")
        return reply("Type DEAL to start a protected sale, or HI for the menu.")

    if step == "ITEM":
        item = u.get("item") or t
        if not item:
            return reply("What are you selling? (item description)")
        deal["item"] = item
        s["step"] = "AMOUNT"
        sessions[wa_id] = s
        return reply(f'Got it — "{item}". What is the price? (KES)')

    if step == "AMOUNT":
        amt = u.get("amount")
        if amt is None:
            return reply("Please send the price as a number, e.g. 3000.")
        deal["amount"] = int(amt)
        s["step"] = "SHIPPING"
        sessions[wa_id] = s
        return reply("Any shipping cost? Send the amount in KES, or 0 if none.")

    if step == "SHIPPING":
        ship = u.get("shipping")
        if ship is None:
            return reply("Please send the shipping cost in KES, or 0 if none.")
        deal["shipping"] = int(ship)
        deal["tx"] = new_tx()
        deal["total"] = deal["amount"] + deal["shipping"]
        s["step"] = "AWAIT_PAYMENT"
        sessions[wa_id] = s
        return reply(
            f"Transaction {deal['tx']} created ✅\n\n"
            f"• Item: {deal['item']}\n"
            f"• Price: {money(deal['amount'])}\n"
            f"• Shipping: {money(deal['shipping'])}\n"
            f"• Total: {money(deal['total'])}\n\n"
            f"Buyer pays to hold the money safely:\n"
            f"Paybill: {PAYBILL}\nAccount: {deal['tx']}\nAmount: {money(deal['total'])}\n\n"
            "Reply PAID once the buyer has sent it."
        )

    if step == "AWAIT_PAYMENT":
        if intent == "AFFIRM":
            s["step"] = "AWAIT_SHIP"
            sessions[wa_id] = s
            return reply(
                "Payment noted and held in escrow \U0001F512\n\n"
                "Seller, ship the item then reply SHIPPED with the courier / waybill number."
            )
        return reply(
            f"Waiting for payment of {money(deal.get('total', 0))}. "
            "Reply PAID once sent, or ask for the STATUS."
        )

    if step == "AWAIT_SHIP":
        if intent == "AFFIRM":
            s["step"] = "AWAIT_RELEASE"
            sessions[wa_id] = s
            return reply(
                "Dispatch noted. The buyer has been asked to confirm receipt.\n\n"
                "Buyer, once you receive and check the item, reply RELEASE to pay the seller."
            )
        return reply("Reply SHIPPED once you've sent the item.")

    if step == "AWAIT_RELEASE":
        if intent == "AFFIRM":
            s["step"] = "CONFIRM_RELEASE"
            sessions[wa_id] = s
            return reply(f"Confirm: reply YES to release {money(deal.get('total', 0))} to the seller.")
        return reply("Reply RELEASE once you've received the item.")

    if step == "CONFIRM_RELEASE":
        if intent == "AFFIRM":
            tx = deal.get("tx")
            sessions[wa_id] = {"step": "START", "deal": {}}
            return reply(
                f"Done ✅ Funds released to the seller. {tx} is complete.\n\n"
                "Type DEAL to start another protected sale."
            )
        return reply("Reply YES to release the funds.")

    return reply("Type HI for the menu.")
