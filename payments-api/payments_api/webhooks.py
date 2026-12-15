import hashlib
import hmac
import json
import time
import urllib.request

from .logs import log_event

MAX_ATTEMPTS = 5
BASE_DELAY = 2  # seconds; delay doubles each failed attempt: 2, 4, 8, 16


def sign(secret, timestamp, body):
    msg = f"{timestamp}.{body}".encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def verify(secret, timestamp, body, signature):
    return hmac.compare_digest(sign(secret, timestamp, body), signature)


def enqueue(conn, payment_id, event_type, payload):
    """Outbox pattern: the event is stored in the same transaction as the state change."""
    now = time.time()
    conn.execute(
        "INSERT INTO webhook_events (payment_id, type, payload, next_attempt_at, created_at) VALUES (?,?,?,?,?)",
        (payment_id, event_type, json.dumps(payload, sort_keys=True), now, now),
    )


def http_sender(url):
    def send(body, headers):
        req = urllib.request.Request(url, data=body.encode(), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status
    return send


def deliver_due(conn, send, secret, now=None, max_attempts=MAX_ATTEMPTS):
    """Try every due event once. Failures are retried later with exponential backoff."""
    now = time.time() if now is None else now
    due = conn.execute(
        "SELECT * FROM webhook_events WHERE status = 'pending' AND next_attempt_at <= ? ORDER BY id",
        (now,),
    ).fetchall()
    for ev in due:
        ts = int(now)
        headers = {
            "Content-Type": "application/json",
            "X-Webhook-Timestamp": str(ts),
            "X-Webhook-Signature": sign(secret, ts, ev["payload"]),
        }
        try:
            ok = 200 <= send(ev["payload"], headers) < 300
        except Exception:
            ok = False
        attempts = ev["attempts"] + 1
        if ok:
            conn.execute("UPDATE webhook_events SET status='delivered', attempts=? WHERE id=?", (attempts, ev["id"]))
            log_event("webhook_delivered", payment_id=ev["payment_id"], type=ev["type"], attempts=attempts)
        elif attempts >= max_attempts:
            conn.execute("UPDATE webhook_events SET status='failed', attempts=? WHERE id=?", (attempts, ev["id"]))
            log_event("webhook_failed", payment_id=ev["payment_id"], type=ev["type"], attempts=attempts)
        else:
            delay = BASE_DELAY * 2 ** (attempts - 1)
            conn.execute(
                "UPDATE webhook_events SET attempts=?, next_attempt_at=? WHERE id=?",
                (attempts, now + delay, ev["id"]),
            )
            log_event("webhook_retry_scheduled", payment_id=ev["payment_id"], type=ev["type"],
                      attempts=attempts, retry_in=delay)
