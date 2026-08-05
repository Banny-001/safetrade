-- SafeTrade escrow bot schema
-- Run this once in the Supabase SQL Editor (Project > SQL Editor > New query).

create table if not exists transactions (
    tx_id           text primary key,
    seller_phone    text not null,
    buyer_phone     text,
    item            text,
    amount          integer,
    shipping        integer not null default 0,
    fee             integer not null default 0,
    total           integer,
    status          text not null default 'CREATED',
    dispatch_proof  text,
    dispute_note    text,
    created_at      timestamptz not null default now(),
    updated_at      timestamptz not null default now()
);

create table if not exists sessions (
    wa_id       text primary key,
    role        text not null default 'none',   -- 'buyer' | 'seller' | 'none'
    active_tx   text references transactions(tx_id),
    step        text not null default 'START',
    draft       jsonb not null default '{}'::jsonb,  -- item/amount/shipping being collected before the tx row exists
    updated_at  timestamptz not null default now()
);

create index if not exists idx_transactions_status on transactions(status);
create index if not exists idx_transactions_seller on transactions(seller_phone);
create index if not exists idx_transactions_buyer on transactions(buyer_phone);

-- The bot talks to Supabase with the anon key from server-side code only
-- (never exposed to a browser), so RLS is disabled rather than policy-gated.
alter table transactions disable row level security;
alter table sessions disable row level security;
