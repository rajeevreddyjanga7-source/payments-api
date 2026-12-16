import threading

from payments_api import reconcile, webhooks


def new_payment(client, **kw):
    r = client.post("/payments", json={"amount": 5000, "currency": "usd"}, **kw)
    assert r.status_code == 201
    return r.get_json()["id"]


# ---- state machine ----
def test_happy_path(client):
    pid = new_payment(client)
    for action, state in [("authorize", "authorized"), ("capture", "captured"), ("refund", "refunded")]:
        r = client.post(f"/payments/{pid}/{action}")
        assert r.status_code == 200 and r.get_json()["state"] == state


def test_invalid_transitions_rejected(client):
    pid = new_payment(client)
    assert client.post(f"/payments/{pid}/capture").status_code == 409   # not authorized yet
    assert client.post(f"/payments/{pid}/refund").status_code == 409    # not captured yet
    client.post(f"/payments/{pid}/authorize")
    client.post(f"/payments/{pid}/capture")
    assert client.post(f"/payments/{pid}/capture").status_code == 409   # double capture
    client.post(f"/payments/{pid}/refund")
    assert client.post(f"/payments/{pid}/refund").status_code == 409    # double refund


def test_validation_and_404(client):
    assert client.post("/payments", json={"amount": -5, "currency": "usd"}).status_code == 400
    assert client.post("/payments", json={"amount": 100, "currency": "dollars"}).status_code == 400
    assert client.get("/payments/pay_missing").status_code == 404


# ---- idempotency ----
def test_retry_with_same_key_creates_one_payment(client, conn):
    h = {"Idempotency-Key": "key-1"}
    r1 = client.post("/payments", json={"amount": 100, "currency": "usd"}, headers=h)
    r2 = client.post("/payments", json={"amount": 100, "currency": "usd"}, headers=h)
    assert r1.get_json() == r2.get_json()
    assert r2.headers["Idempotent-Replayed"] == "true"
    assert conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1


def test_same_key_different_body_is_rejected(client):
    h = {"Idempotency-Key": "key-2"}
    client.post("/payments", json={"amount": 100, "currency": "usd"}, headers=h)
    r = client.post("/payments", json={"amount": 999, "currency": "usd"}, headers=h)
    assert r.status_code == 422


def test_retried_capture_does_not_double_charge(client, conn):
    pid = new_payment(client)
    client.post(f"/payments/{pid}/authorize")
    h = {"Idempotency-Key": "cap-1"}
    for _ in range(3):
        assert client.post(f"/payments/{pid}/capture", headers=h).status_code == 200
    n = conn.execute("SELECT COUNT(*) FROM ledger_entries WHERE payment_id = ?", (pid,)).fetchone()[0]
    assert n == 2  # exactly one debit/credit pair


def test_concurrent_duplicates(app, conn):
    results = []

    def worker():
        c = app.test_client()
        r = c.post("/payments", json={"amount": 700, "currency": "usd"}, headers={"Idempotency-Key": "race"})
        results.append((r.status_code, r.get_json()["id"]))

    threads = [threading.Thread(target=worker) for _ in range(10)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(results) == 10
    assert len({pid for _, pid in results}) == 1
    assert conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1


# ---- ledger + reconciliation ----
def test_ledger_balances_and_reconciles(client, conn):
    pid = new_payment(client)
    client.post(f"/payments/{pid}/authorize")
    client.post(f"/payments/{pid}/capture")
    assert reconcile.reconcile(conn) == []
    assert conn.execute("SELECT SUM(credit)-SUM(debit) FROM ledger_entries WHERE account='merchant_balance'").fetchone()[0] == 5000
    client.post(f"/payments/{pid}/refund")
    assert reconcile.reconcile(conn) == []


def test_reconcile_flags_tampering(client, conn):
    pid = new_payment(client)
    client.post(f"/payments/{pid}/authorize")
    client.post(f"/payments/{pid}/capture")
    conn.execute("UPDATE ledger_entries SET credit = credit + 1 WHERE account = 'merchant_balance'")
    assert reconcile.reconcile(conn)


# ---- webhooks ----
def test_signature_roundtrip():
    sig = webhooks.sign("s3cret", 123, '{"a":1}')
    assert webhooks.verify("s3cret", 123, '{"a":1}', sig)
    assert not webhooks.verify("wrong", 123, '{"a":1}', sig)
    assert not webhooks.verify("s3cret", 123, '{"a":2}', sig)


def test_delivery_success_and_signature_header(client, conn):
    new_payment(client)
    seen = []

    def send(body, headers):
        assert webhooks.verify("whsec", headers["X-Webhook-Timestamp"], body, headers["X-Webhook-Signature"])
        seen.append(body)
        return 200

    webhooks.deliver_due(conn, send, "whsec")
    assert len(seen) == 1
    assert conn.execute("SELECT status FROM webhook_events").fetchone()[0] == "delivered"


def test_exponential_backoff_then_failure(client, conn):
    new_payment(client)
    now = 1_000_000_000.0 + 1e9  # far in the future so the event is due
    delays = []
    for _ in range(webhooks.MAX_ATTEMPTS):
        webhooks.deliver_due(conn, lambda b, h: 500, "whsec", now=now)
        row = conn.execute("SELECT status, attempts, next_attempt_at FROM webhook_events").fetchone()
        if row["status"] == "pending":
            delays.append(row["next_attempt_at"] - now)
            now = row["next_attempt_at"]
    assert delays == [2, 4, 8, 16]
    assert row["status"] == "failed" and row["attempts"] == webhooks.MAX_ATTEMPTS
