import os
import sqlite3

import stripe
from fastapi import FastAPI, HTTPException, Request

DB_PATH = os.environ.get("DB_PATH", "doculedger.db")

app = FastAPI(title="DocuLedger AI")


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS credits ("
        "customer_id TEXT PRIMARY KEY, balance INTEGER NOT NULL DEFAULT 0)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS processed_events (event_id TEXT PRIMARY KEY)"
    )
    return conn


@app.on_event("startup")
def init_db() -> None:
    get_db().close()


def credits_for_session(session) -> int:
    """Credits come from session metadata 'credits'; fallback: 1 credit per whole currency unit paid."""
    metadata = session.get("metadata") or {}
    if metadata.get("credits"):
        return int(metadata["credits"])
    return (session.get("amount_total") or 0) // 100


@app.post("/webhooks/stripe")
async def stripe_webhook(request: Request):
    secret = os.environ.get("STRIPE_WEBHOOK_SECRET")
    if not secret:
        raise HTTPException(status_code=500, detail="STRIPE_WEBHOOK_SECRET is not set")

    payload = await request.body()  # raw bytes, required for signature check
    sig_header = request.headers.get("stripe-signature", "")

    try:
        event = stripe.Webhook.construct_event(payload, sig_header, secret)
    except (stripe.SignatureVerificationError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid signature or payload")

    conn = get_db()
    try:
        with conn:  # one transaction: event record + credit update commit together
            try:
                conn.execute(
                    "INSERT INTO processed_events (event_id) VALUES (?)", (event["id"],)
                )
            except sqlite3.IntegrityError:
                return {"status": "duplicate_skipped"}

            if event["type"] == "checkout.session.completed":
                session = event["data"]["object"].to_dict()
                customer_id = session.get("customer") or (session.get("customer_details") or {}).get("email")
                if customer_id:
                    conn.execute(
                        "INSERT INTO credits (customer_id, balance) VALUES (?, ?) "
                        "ON CONFLICT(customer_id) DO UPDATE SET balance = balance + excluded.balance",
                        (customer_id, credits_for_session(session)),
                    )
    finally:
        conn.close()
    return {"status": "ok"}


@app.get("/credits/{customer_id}")
def get_credits(customer_id: str):
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT balance FROM credits WHERE customer_id = ?", (customer_id,)
        ).fetchone()
    finally:
        conn.close()
    return {"customer_id": customer_id, "balance": row[0] if row else 0}
