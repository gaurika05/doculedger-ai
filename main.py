from dotenv import load_dotenv
load_dotenv()

import hmac
import os
import sqlite3
import uuid

import stripe
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

DB_PATH = os.environ.get("DB_PATH", "doculedger.db")
METER_EVENT = "pages_parsed"
stripe.api_key = os.environ.get("STRIPE_SECRET_KEY")

app = FastAPI(title="DocuLedger AI")


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.execute("CREATE TABLE IF NOT EXISTS credits (customer_id TEXT PRIMARY KEY, balance INTEGER NOT NULL DEFAULT 0)")
    conn.execute("CREATE TABLE IF NOT EXISTS processed_events (event_id TEXT PRIMARY KEY)")
    conn.execute("CREATE TABLE IF NOT EXISTS stripe_customers (email TEXT PRIMARY KEY, stripe_customer_id TEXT NOT NULL)")
    return conn


@app.on_event("startup")
def init_db() -> None:
    get_db().close()


def credits_for_session(session) -> int:
    metadata = session.get("metadata") or {}
    if metadata.get("credits"):
        return int(metadata["credits"])
    return (session.get("amount_total") or 0) // 100


def resolve_stripe_customer(session, conn) -> str | None:
    """Use the session's customer; if there isn't one, create a Stripe customer for the buyer's email."""
    if session.get("customer"):
        return session["customer"]
    email = (session.get("customer_details") or {}).get("email")
    if not email:
        return None
    row = conn.execute("SELECT stripe_customer_id FROM stripe_customers WHERE email = ?", (email,)).fetchone()
    if row:
        return row[0]
    customer = stripe.Customer.create(email=email)
    conn.execute("INSERT INTO stripe_customers (email, stripe_customer_id) VALUES (?, ?)", (email, customer.id))
    return customer.id


@app.post("/webhooks/stripe")
async def stripe_webhook(request: Request):
    secret = os.environ.get("STRIPE_WEBHOOK_SECRET")
    if not secret:
        raise HTTPException(status_code=500, detail="STRIPE_WEBHOOK_SECRET is not set")

    payload = await request.body()
    sig_header = request.headers.get("stripe-signature", "")
    try:
        event = stripe.Webhook.construct_event(payload, sig_header, secret)
    except (stripe.SignatureVerificationError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid signature or payload")

    conn = get_db()
    try:
        with conn:
            try:
                conn.execute("INSERT INTO processed_events (event_id) VALUES (?)", (event["id"],))
            except sqlite3.IntegrityError:
                return {"status": "duplicate_skipped"}

            if event["type"] == "checkout.session.completed":
                session = event["data"]["object"].to_dict()
                customer_id = resolve_stripe_customer(session, conn)
                if customer_id:
                    conn.execute(
                        "INSERT INTO credits (customer_id, balance) VALUES (?, ?) "
                        "ON CONFLICT(customer_id) DO UPDATE SET balance = balance + excluded.balance",
                        (customer_id, credits_for_session(session)),
                    )
    finally:
        conn.close()
    return {"status": "ok"}


class ParseRequest(BaseModel):
    customer_id: str  # Stripe customer ID, e.g. cus_...
    pages: int = 1


@app.post("/parse")
def parse_document(req: ParseRequest):
    if req.pages < 1:
        raise HTTPException(status_code=400, detail="pages must be at least 1")

    conn = get_db()
    try:
        with conn:
            cur = conn.execute(
                "UPDATE credits SET balance = balance - ? WHERE customer_id = ? AND balance >= ?",
                (req.pages, req.customer_id, req.pages),
            )
            if cur.rowcount == 0:
                raise HTTPException(status_code=402, detail="Insufficient credits")
    finally:
        conn.close()

    try:
        stripe.billing.MeterEvent.create(
            event_name=METER_EVENT,
            payload={"stripe_customer_id": req.customer_id, "value": str(req.pages)},
            identifier=str(uuid.uuid4()),
        )
    except stripe.StripeError:
        # Refund the credits if the usage couldn't be reported
        conn = get_db()
        with conn:
            conn.execute(
                "UPDATE credits SET balance = balance + ? WHERE customer_id = ?",
                (req.pages, req.customer_id),
            )
        conn.close()
        raise HTTPException(status_code=502, detail="Usage could not be reported; credits refunded")

    # Stub extraction: replace with the real parser later
    return {
        "status": "parsed",
        "pages": req.pages,
        "result": {"vendor": "Demo Vendor", "total": 120.00, "currency": "USD"},
    }


ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN")


class CreditRequest(BaseModel):
    customer_id: str
    amount: int


@app.post("/admin/credit")
def admin_credit(body: CreditRequest, x_admin_token: str = Header(default="")):
    if not ADMIN_TOKEN or not hmac.compare_digest(x_admin_token, ADMIN_TOKEN):
        raise HTTPException(status_code=403, detail="Forbidden")
    if body.amount <= 0:
        raise HTTPException(status_code=400, detail="amount must be positive")
    conn = get_db()
    try:
        with conn:
            conn.execute(
                "INSERT INTO credits (customer_id, balance) VALUES (?, ?) "
                "ON CONFLICT(customer_id) DO UPDATE SET balance = balance + excluded.balance",
                (body.customer_id, body.amount),
            )
    finally:
        conn.close()
    return {"customer_id": body.customer_id, "added": body.amount}


@app.get("/", response_class=HTMLResponse)
def home():
    return """<!doctype html><html><head><meta charset="utf-8"><title>DocuLedger AI</title>
<style>body{font-family:system-ui;max-width:640px;margin:48px auto;padding:0 16px;line-height:1.5;color:#1f2937}
a.btn{display:inline-block;background:#4f46e5;color:#fff;padding:10px 16px;border-radius:6px;text-decoration:none}
code{background:#f3f4f6;padding:2px 6px;border-radius:4px}</style></head><body>
<h1>DocuLedger AI</h1>
<p>Usage-based document extraction API for accounting platforms. Buy credits, then pay per page parsed.</p>
<p><a class="btn" href="https://buy.stripe.com/test_28E00l8lbdmh1U9287f3a00">Buy 10 credits ($10)</a></p>
<p>Test card: <code>4242 4242 4242 4242</code>, any future date, any CVC.</p>
<h2>Try the API</h2>
<p>Open <a href="/docs">/docs</a> for interactive API docs.</p>
<ul><li><code>POST /parse</code> uses 1 credit per page and reports usage to Stripe Billing.</li>
<li><code>GET /credits/{customer_id}</code> shows a balance.</li></ul>
<p>Document parsing is stubbed in this prototype. Billing and metering are live.</p>
</body></html>"""


@app.get("/credits/{customer_id}")
def get_credits(customer_id: str):
    conn = get_db()
    try:
        row = conn.execute("SELECT balance FROM credits WHERE customer_id = ?", (customer_id,)).fetchone()
    finally:
        conn.close()
    return {"customer_id": customer_id, "balance": row[0] if row else 0}