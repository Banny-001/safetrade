-- Lets the buyer route the M-Pesa STK push to a different number than the
-- WhatsApp number they're chatting from (e.g. a shared family phone for
-- WhatsApp but a personal line for M-Pesa). Nullable - falls back to
-- buyer_phone when not set. Run this once in the Supabase SQL Editor.

alter table transactions add column if not exists mpesa_phone text;
