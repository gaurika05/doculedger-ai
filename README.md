# DocuLedger AI

Minimal usage-based billing demo: a FastAPI webhook receiver for Stripe that credits customers after checkout.

## Live demo

- URL: https://doculedger-ai.onrender.com
- Test card: `4242 4242 4242 4242`, any future expiry date, any CVC
- Interactive API docs: https://doculedger-ai.onrender.com/docs

## Environment variables

| Variable | Purpose |
|---|---|
| `STRIPE_WEBHOOK_SECRET` | Signing secret (`whsec_...`) used to verify `POST /webhooks/stripe` |
| `STRIPE_SECRET_KEY` | Stripe secret key (`sk_test_...`) used to create customers and report meter usage |
| `ADMIN_TOKEN` | Shared secret required in the `x-admin-token` header for `POST /admin/credit` |

Set these in your shell or in a git-ignored `.env` file. Never commit real values.

## Run locally (port 8000)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export STRIPE_WEBHOOK_SECRET=whsec_...   # from `stripe listen` output (never commit it)
export ADMIN_TOKEN=...                   # shared secret for POST /admin/credit (x-admin-token header)
export STRIPE_SECRET_KEY=sk_test_...      # test-mode key; used to create customers and report meter usage
uvicorn main:app --port 8000
```

Check a balance: `curl localhost:8000/credits/cus_123`

## Forward Stripe events

In a second terminal:

```bash
stripe listen --events checkout.session.completed --forward-to localhost:8000/webhooks/stripe
```

It prints a signing secret (`whsec_...`). Use that as `STRIPE_WEBHOOK_SECRET` and restart the server.

## Resend a test event

```bash
stripe events resend <id>
```

Find `<id>` (`evt_...`) in the `stripe listen` output. Resending the same event ID is skipped as a duplicate, so the balance does not change twice.

## Credits

Credits added = `metadata.credits` on the Checkout Session if set, otherwise `amount_total // 100` (1 credit per currency unit). The credit key is the Stripe customer ID, falling back to `customer_details.email` for guest checkouts; sessions with neither are recorded as processed but add no credits.

## Notes

- Data is stored in `doculedger.db` (override with `DB_PATH`), which is git-ignored.
- Bad signature returns `400`; success and duplicates return `200`.

## Endpoints

- `POST /webhooks/stripe` — verifies the signature, credits the customer on `checkout.session.completed`, skips duplicate event IDs.
- `GET /` — landing page with a buy link and test card.
- `GET /credits/{customer_id}` — current balance. Also accepts an email that has already bought credits (e.g. `/credits/user2@example.com`).
- `POST /parse` — body `{"customer_id": "cus_... or buyer email", "pages": 1}`. Spends credits (402 if insufficient) and reports a `pages_parsed` meter event to Stripe; credits are refunded if reporting fails (502). The `pages_parsed` meter must exist in your Stripe account.
- `POST /admin/credit` — body `{"customer_id": "...", "amount": 5}` with header `x-admin-token: $ADMIN_TOKEN`. Returns 403 if the token is unset or wrong, and 400 if `amount` is zero or negative.

Variables can also go in a git-ignored `.env` file (loaded automatically).
