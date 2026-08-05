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

# ---- Supabase (transactions + sessions persistence) ----
# The Python client wants the bare project URL, not the /rest/v1/ path some
# dashboards show - strip it here so either form works in .env.
SUPABASE_URL = os.getenv("SUPABASE_URL", "").split("/rest/v1")[0].rstrip("/")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

# ---- Escrow fee ----
# No fee amount was specified yet, so this defaults to 0 (buyer pays exactly
# item + shipping, same as today). Set one or both in .env once you decide:
#   FEE_FLAT=50        -> flat KES 50 per transaction
#   FEE_PERCENT=2.5     -> 2.5% of (amount + shipping)
# If both are set, flat + percent are added together.
FEE_FLAT = int(os.getenv("FEE_FLAT", "0"))
FEE_PERCENT = float(os.getenv("FEE_PERCENT", "0"))

# ---- Admin numbers ----
# Comma-separated WhatsApp IDs (E.164, no "+", e.g. "2547XXXXXXXX") allowed to
# run ADMIN commands. Empty by default - nobody has admin access until you
# add your own number here.
ADMIN_NUMBERS = {
    n.strip() for n in os.getenv("ADMIN_NUMBERS", "").split(",") if n.strip()
}

# ---- M-Pesa (Daraja) STK Push ----
# Pushes a "Lipa na M-Pesa" payment prompt straight to the buyer's phone once
# both sides agree on terms, instead of just showing a till number and
# trusting a self-reported "PAID". Until MPESA_CONSUMER_KEY/SECRET/PASSKEY
# are set, mpesa.py's initiate_stk_push() raises and bot.py falls back to
# the manual "reply PAID" flow automatically - nothing breaks by leaving
# these unset for now.
MPESA_ENV = os.getenv("MPESA_ENV", "sandbox")  # "sandbox" or "production"
MPESA_CONSUMER_KEY = os.getenv("MPESA_CONSUMER_KEY")
MPESA_CONSUMER_SECRET = os.getenv("MPESA_CONSUMER_SECRET")
# Till/paybill (Daraja "BusinessShortCode"). Placeholder until you provide
# the real one - also used as the till number shown in the manual fallback.
MPESA_SHORTCODE = os.getenv("MPESA_SHORTCODE", "4001234")
MPESA_PASSKEY = os.getenv("MPESA_PASSKEY")
# Public HTTPS URL Safaricom will POST the payment result to, e.g.
# https://yourdomain.com/mpesa/callback - must be reachable from the internet
# (Daraja can't call localhost), so this needs a deployed URL or an ngrok
# tunnel for testing.
MPESA_CALLBACK_URL = os.getenv("MPESA_CALLBACK_URL")
