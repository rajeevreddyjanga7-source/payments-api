# Payments API with Idempotency, Ledger and Webhooks

A small payments backend (Python, Flask, SQLite/SQL, pytest) that shows how to build money-handling code safely.

## Features
- **State machine:** `created -> authorized -> captured -> refunded`. Invalid transitions return `409`.
- **Idempotency:** send an `Idempotency-Key` header on any POST. Retries replay the stored response instead of repeating the action; reusing a key with a different body returns `422`.
- **Double-entry ledger:** every capture/refund writes a balanced debit/credit pair inside the same atomic transaction as the state change. `python -m payments_api.reconcile payments.db` flags any mismatch.
- **Signed webhooks:** events are saved in an outbox table in the same transaction, then delivered with an HMAC-SHA256 signature (`X-Webhook-Signature`) and exponential-backoff retries (2, 4, 8, 16 s, max 5 attempts).
- **Structured logging:** JSON log lines that all carry `payment_id`.

## Run
```bash
pip install -r requirements.txt
python run.py                 # serves on http://127.0.0.1:5000
pytest                        # 12 tests
```

## Endpoints
| Method | Path | Purpose |
|---|---|---|
| POST | `/payments` | create `{"amount": 5000, "currency": "usd"}` (amount in smallest unit) |
| POST | `/payments/<id>/authorize` | created -> authorized |
| POST | `/payments/<id>/capture` | authorized -> captured (posts ledger entries) |
| POST | `/payments/<id>/refund` | captured -> refunded (reverses ledger entries) |
| GET | `/payments/<id>` | read a payment |

```bash
curl -X POST localhost:5000/payments -H "Idempotency-Key: abc-1" \
     -H "Content-Type: application/json" -d '{"amount":5000,"currency":"usd"}'
```

## Design notes
- `BEGIN IMMEDIATE` takes SQLite's write lock, so concurrent duplicate requests are serialized and the second one replays the first result.
- Only 2xx responses are stored under a key, so a failed request can be retried with the same key.
- Webhook delivery (`webhooks.deliver_due`) is a separate step so it can run from a worker or cron job; the sender is injectable for testing.
