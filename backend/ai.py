"""
OpenAI-powered understanding + phrasing layer for the SafeTrade bot.

Two jobs, kept deliberately separate so money is never left up to the model:

1. understand() - reads the user's raw message (English, Swahili, or Sheng) plus
   the current conversation step, and returns structured JSON: an intent, and
   any item/amount/shipping the user mentioned (numbers can be words, e.g.
   "elfu tatu" -> 3000). This replaces the old rigid `"PAID" in text.upper()`
   keyword checks with real language understanding.

2. phrase() - takes a message Python already built (with the real numbers,
   transaction ID, and paybill baked in) and asks the model to rewrite it
   naturally in the user's language. It is explicitly told never to change any
   digits, so escrow amounts can't be hallucinated.

If OPENAI_API_KEY isn't set, or a call fails for any reason, both functions
fall back to simple rule-based behaviour so the bot keeps working (degraded,
English-only, keyword-based - the old behaviour).
"""
import json

from config import OPENAI_API_KEY

try:
    from openai import OpenAI
    _client = OpenAI(api_key=OPENAI_API_KEY) if OPENAI_API_KEY else None
except Exception as e:
    print("OpenAI client unavailable, using fallback rules:", e)
    _client = None

MODEL = "gpt-4o-mini"

VALID_INTENTS = {"GREETING", "START_DEAL", "PROVIDE", "AFFIRM", "STATUS", "QUESTION", "OTHER"}

UNDERSTAND_SYSTEM_PROMPT = """You are the language-understanding layer for SafeTrade, \
a WhatsApp escrow bot used by buyers and sellers in Kenya. Users write in English, \
Swahili, or Sheng (a mix of both), sometimes with typos or slang.

Given the current conversation step and the user's message, output ONLY a JSON object \
with these keys:
- "intent": one of GREETING, START_DEAL, PROVIDE, AFFIRM, STATUS, QUESTION, OTHER
- "item": string or null - only if the user is describing what they're selling
- "amount": integer or null - a price mentioned, converting number words (e.g. \
"elfu tatu", "three thousand") to digits. KES only, no currency symbols or commas.
- "shipping": integer or null - a shipping cost, same rules as amount. Use 0 if the \
user says there is no shipping / hakuna delivery / hamna, OR if they describe a \
pickup / in-person handover instead of delivery (e.g. "will pick it up", "wanaenda \
kupick up", "we'll meet up", "collecting it myself", "picked up somewhere").
- "answer": string or null - ONLY when intent is QUESTION: a short (1-3 sentence) \
helpful answer in the user's own language, using this knowledge about SafeTrade: it is \
a WhatsApp escrow service for Kenya. A seller starts a deal, the buyer pays the total \
(item price + shipping) to a paybill under a transaction code, the money is held/noted \
as paid, the seller ships, the buyer confirms receipt, then the money is released to \
the seller. This protects both sides: the buyer's money isn't released until they \
confirm the item arrived, and the seller can see proof of payment before shipping. If \
asked something you can't know (e.g. a specific real-time order status), suggest they \
ask for STATUS instead.
- "language": "en" or "sw" - the primary language of the user's message

Guidance on intent:
- GREETING: hi/hello/start/menu/hodi/mambo/niaje-type openers
- START_DEAL: wants to start a protected sale (e.g. "deal", "nataka kuuza", "let's start")
- PROVIDE: answering the current prompt with info (an item description, a price, or a \
shipping cost)
- AFFIRM: confirming an action already asked of them (paid, shipped, received/release, \
final yes) regardless of exact wording, e.g. "nimelipa" (I've paid), "nimetuma" (I've \
sent), "sawa" / "sawasawa" (ok), "ndio" (yes)
- STATUS: asking what's happening / progress check / "wapi pesa"
- QUESTION: a genuine question about how SafeTrade works, safety, fees, etc.
- OTHER: anything else / unclear

Only output the JSON object, nothing else."""


def _fallback_understand(step: str, text: str) -> dict:
    """Rule-based backup used when OpenAI isn't configured or a call fails.

    NOTE: this is deliberately limited. It can catch simple digit-only prices
    and a fixed list of agreement words, but it cannot really parse free-form
    negotiation ("the bag is 3000, delivery 300") the way the OpenAI path
    can - item/amount extraction during NEGOTIATE is a best-effort guess, not
    real language understanding. For the "listen mode" negotiation flow to
    work reliably, OPENAI_API_KEY needs to actually be working (check with
    `pip show openai` inside the venv that's running uvicorn).
    """
    import re

    t = (text or "").strip()
    up = t.upper()
    digs = "".join(c for c in t if c.isdigit())

    if up in ("HI", "HELLO", "START", "MENU", "HODI"):
        intent = "GREETING"
    elif step == "START" and "DEAL" in up:
        intent = "START_DEAL"
    elif "STATUS" in up:
        intent = "STATUS"
    elif any(
        w in up
        for w in (
            "PAID", "SHIP", "RELEASE", "YES", "SAWA", "NIMELIPA", "NIMETUMA",
            "DEAL", "AGREE", "AGREED", "OK", "OKAY", "CONFIRM", "SURE", "FINE", "NDIO",
        )
    ):
        intent = "AFFIRM"
    elif t:
        intent = "PROVIDE"
    else:
        intent = "OTHER"

    item = None
    amount = None
    shipping = None

    if step == "ITEM" and intent == "PROVIDE":
        item = t
    elif step == "AMOUNT":
        amount = int(digs) if digs else None
    elif step == "SHIPPING":
        shipping = int(digs) if digs else 0
    elif step == "NEGOTIATING":
        # Rough heuristic only (see note above): treat any number found as a
        # price/shipping-adjacent amount, and whatever's left as a possible
        # item description.
        if digs:
            amount = int(digs)
        leftover = re.sub(r"[\d,]+", "", t).strip(" .,-")
        if leftover and intent not in ("AFFIRM", "GREETING", "STATUS"):
            item = leftover
        if any(
            w in up
            for w in (
                "NO SHIPPING", "NO DELIVERY", "HAKUNA", "HAMNA", "PICKUP",
                "PICK UP", "PICKING UP", "PICKED UP", "COLLECT", "MEET UP", "MEETUP",
            )
        ):
            shipping = 0

    return {
        "intent": intent,
        "item": item,
        "amount": amount,
        "shipping": shipping,
        "answer": None,
        "language": "en",
    }


def understand(step: str, text: str) -> dict:
    if _client is None:
        return _fallback_understand(step, text)
    try:
        resp = _client.chat.completions.create(
            model=MODEL,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": UNDERSTAND_SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps({"step": step, "message": text})},
            ],
        )
        data = json.loads(resp.choices[0].message.content)
        if data.get("intent") not in VALID_INTENTS:
            data["intent"] = "OTHER"
        return data
    except Exception as e:
        print("OpenAI understand() error, falling back to rules:", e)
        return _fallback_understand(step, text)


PHRASE_SYSTEM_PROMPT = """You rewrite SafeTrade WhatsApp messages so they sound natural \
in the requested language (en = English, sw = Swahili). Keep it short, warm, and keep any \
emojis. Do NOT change, translate, remove, or re-format any numbers, transaction codes, \
paybill numbers, or account numbers - copy those characters exactly as given in the \
original message. Output only the rewritten message, nothing else."""


def phrase(base_message: str, language: str = "en") -> str:
    """Rewrite an already-composed (fact-correct) message into the user's language."""
    if _client is None or language == "en":
        return base_message
    try:
        resp = _client.chat.completions.create(
            model=MODEL,
            temperature=0.3,
            messages=[
                {"role": "system", "content": PHRASE_SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps({"language": language, "message": base_message})},
            ],
        )
        return resp.choices[0].message.content.strip()
    except Exception as e:
        print("OpenAI phrase() error, falling back to English:", e)
        return base_message
