# SafeTrade Escrow Bot — Implementation Plan

## 1. Where things stand today

The running bot (`bot.py`) is a single-party rehearsal of the flow: whoever
messages the number walks through every step themselves (DEAL → item →
amount → shipping → PAID → SHIPPED → RELEASE → YES), and state lives in an
in-memory dict (`sessions = {}`) that's wiped every time uvicorn restarts.
There's no database, no distinction between the buyer's and seller's WhatsApp
numbers, no admin commands, and no messages sent to "the other side."

Supabase is already installed (`requirements.txt`) and provisioned — the URL,
anon key, and DB password are sitting in `.env` unused. That's the natural
backing store; no need to evaluate Firebase/Mongo/Excel further.

This plan covers the rebuild needed to match the project brief.

## 2. Data model (Supabase / Postgres)

One table, `transactions`, is enough for the MVP:

| column | type | notes |
|---|---|---|
| `tx_id` | text, PK | e.g. `TX1234` |
| `seller_phone` | text | WhatsApp ID, E.164 |
| `buyer_phone` | text | WhatsApp ID, E.164, nullable until seller shares it |
| `item` | text | |
| `amount` | integer | item price, KES |
| `shipping` | integer | KES, default 0 |
| `fee` | integer | SafeTrade's cut, computed at creation |
| `total` | integer | amount + shipping + fee (buyer pays this) |
| `status` | text | see state machine below |
| `dispatch_proof` | text | WhatsApp media ID or courier/waybill text |
| `dispute_note` | text | nullable, filled if status = DISPUTE |
| `created_at` | timestamptz | default now() |
| `updated_at` | timestamptz | bumped on every status change |

A second table, `sessions`, replaces the in-memory dict: `wa_id` (PK),
`role` (`buyer`/`seller`/`none`), `active_tx` (FK to transactions), `step`.
This is what makes state survive a restart and lets two different phone
numbers each have their own place in the same transaction.

## 3. Status state machine

The brief lists two overlapping sets of statuses (`PAID`/`Confirmed`,
`DELIVERED`/`Shipped`/`Refunded` appearing separately). Recommend collapsing
to one canonical list so the bot's logic and the DB agree:

`CREATED → WAITING_PAYMENT → PAID → SHIPPED → DELIVERED → COMPLETED`

with `DISPUTE` and `REFUNDED` reachable as side-exits from `PAID`, `SHIPPED`,
or `DELIVERED`. ("DELIVERED" = buyer confirms receipt; "COMPLETED" = funds
released to seller — these are currently the same step in the brief and
worth keeping separate so a buyer can confirm receipt before funds move,
matching the RELEASE flow already in `bot.py`.)

Open question for you: should DISPUTE freeze the transaction for admin
review only, or should either party be able to trigger it any time before
COMPLETED?

## 4. Two-party message routing (the biggest behavioral change)

Today the bot answers whoever texts, using their own conversation step.
Instead, incoming messages need to be routed by **role in the active
transaction**:

- Seller texts DEAL → collects item/amount/shipping → asks for seller's
  confirmation of the total (new step, per brief item 6) → asks for the
  buyer's phone number → creates the `transactions` row as `CREATED`.
- Bot then proactively messages the **buyer's** number with the payment
  instructions (paybill/account/amount) and moves status to
  `WAITING_PAYMENT`.
- Buyer replies PAID (or admin marks it — see §6) → status `PAID` → bot
  notifies **both** buyer and seller.
- Seller replies SHIPPED + dispatch proof → status `SHIPPED` → bot notifies
  buyer.
- Buyer replies RELEASE → YES → status `DELIVERED` then `COMPLETED` → bot
  notifies seller with release confirmation.

Every transition sends a WhatsApp message to whichever party didn't just
act — that's the "notifications at every transition" requirement (brief
item 8), and it's the part most missing from the current single-party
build.

## 5. Fees & terms (brief item 9)

Simplest version: a flat fee or percentage, shown to the seller at the
"confirm total" step and baked into `total` so the buyer sees one number.
Needs a decision from you: flat KES fee, percentage, and whether the seller
or buyer absorbs it.

## 6. Admin control (brief item, "Admin Control")

WhatsApp commands, gated by a hardcoded allow-list of admin phone numbers in
`config.py` (e.g. `ADMIN_NUMBERS`), separate from the buyer/seller flow
entirely — checked before normal routing:

- `ADMIN PAID <TX>` — force status to PAID
- `ADMIN RELEASE <TX>` — force status to COMPLETED
- `ADMIN CLOSE <TX>` — close/cancel regardless of state
- `ADMIN STATUS <TX>` — look up any transaction

A dashboard is a nice v2, not needed to hit the MVP brief.

## 7. Dispatch proof (brief item 7)

Capture whatever the seller sends after SHIPPED — text (courier + waybill
number) at minimum; if it's a photo, store the WhatsApp media ID in
`dispatch_proof` (downloading/hosting the image itself can wait).

## 8. Suggested build order

1. Supabase schema (`transactions`, `sessions`) + a small `db.py` wrapper.
2. Swap `bot.py`'s in-memory dict for `sessions` table reads/writes; no
   behavior change yet, just persistence.
3. Split the flow so seller and buyer are distinct phone numbers, and add
   the proactive "message the other party" sends at each transition.
4. Add seller total-confirmation step, fee calculation, dispatch proof
   capture.
5. Add admin commands.
6. Polish notification copy and the DISPUTE/REFUNDED side-exits.

## 9. Things I need a decision on before coding

- Fee: flat amount or %, and who pays it.
- Dispute handling: freeze for admin only, or user-triggered too?
- Admin phone number(s) to hardcode as allow-listed.
- Whether "DELIVERED" and "COMPLETED" should really be two separate
  buyer-confirms / funds-released steps (recommended) or collapsed to one.
