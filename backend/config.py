import os
from dotenv import load_dotenv

load_dotenv()

WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN")
PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_ID")
VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "safetrade_verify_123")
GRAPH_API_VERSION = os.getenv("GRAPH_API_VERSION", "v21.0")

# Used by ai.py for natural-language understanding + English/Swahili replies.
# If unset, the bot falls back to plain keyword matching (English only).
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
