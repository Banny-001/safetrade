-- Adds fields needed to reconcile the async M-Pesa STK Push callback back to
-- a transaction: Daraja returns a CheckoutRequestID immediately when the
-- push is initiated, then POSTs the real result later, keyed by that id.
alter table transactions add column if not exists mpesa_checkout_request_id text;
alter table transactions add column if not exists mpesa_receipt text;

create index if not exists transactions_mpesa_checkout_request_id_idx
    on transactions (mpesa_checkout_request_id);
