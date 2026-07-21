from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from config import VERIFY_TOKEN
from whatsapp import send_text
from bot import handle_message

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


# ---- Web chat (browser test client for the bot) ----
class ChatIn(BaseModel):
    session_id: str = "web"
    text: str


@app.post("/chat")
def chat(body: ChatIn):
    reply = handle_message("web:" + body.session_id, body.text)
    return {"reply": reply}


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
        text = msg["text"]["body"] if msg.get("type") == "text" else ""

        reply = handle_message(wa_id, text)
        await send_text(wa_id, reply)
    except Exception as e:
        print("Error handling webhook:", e)
    return {"status": "received"}
