-- Adds fields needed for "listen mode": the bot relays messages between
-- buyer and seller while they negotiate item/price, and tracks whether each
-- side has confirmed the currently-stated terms.
alter table transactions add column if not exists seller_confirmed boolean not null default false;
alter table transactions add column if not exists buyer_confirmed boolean not null default false;
