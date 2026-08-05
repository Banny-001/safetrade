import httpx
from config import WHATSAPP_TOKEN, PHONE_NUMBER_ID, GRAPH_API_VERSION

BASE_URL = f"https://graph.facebook.com/{GRAPH_API_VERSION}/{PHONE_NUMBER_ID}/messages"


async def send_text(to: str, body: str):
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "text",
        "text": {"body": body},
    }
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post(BASE_URL, headers=headers, json=payload)
        print("WA send:", r.status_code, r.text)
        return r


async def send_buttons(to: str, body: str, buttons: list[dict]):
    """Sends a WhatsApp "reply button" interactive message - up to 3
    tappable buttons under a text body. `buttons` is a list of
    {"id": ..., "title": ...}; WhatsApp caps titles at 20 characters, so
    button titles used by the bot are kept short (e.g. "✅ Confirm").

    The reply comes back on the webhook as a message of type "interactive"
    with interactive.button_reply.id set to whichever button's "id" was
    tapped - see main.py's webhook handler.
    """
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "interactive",
        "interactive": {
            "type": "button",
            "body": {"text": body},
            "action": {
                "buttons": [
                    {"type": "reply", "reply": {"id": b["id"], "title": b["title"][:20]}}
                    for b in buttons[:3]
                ]
            },
        },
    }
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post(BASE_URL, headers=headers, json=payload)
        print("WA send (buttons):", r.status_code, r.text)
        return r
