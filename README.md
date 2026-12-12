# DocuLedger AI

Minimal usage-based billing demo: a FastAPI webhook receiver for Stripe that credits customers after checkout.

## Run locally (port 8000)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export STRIPE_WEBHOOK_SECRET=whsec_...   # from `stripe listen` output (never commit it)
export ADMIN_TOKEN=...                   # shared secret for POST /admin/credit (x-admin-token header)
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
