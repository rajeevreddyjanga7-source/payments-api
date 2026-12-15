import time
import uuid

from . import ledger, webhooks
from .logs import log_event

# action -> (required current state, new state)
ACTIONS = {
    "authorize": ("created", "authorized"),
    "capture": ("authorized", "captured"),
    "refund": ("captured", "refunded"),
}


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _to_dict(row):
    return {k: row[k] for k in ("id", "amount", "currency", "state")}


def get_payment(conn, payment_id):
    row = conn.execute("SELECT * FROM payments WHERE id = ?", (payment_id,)).fetchone()
    if row is None:
        raise ApiError(404, "payment not found")
    return row


def create_payment(conn, data):
    amount, currency = data.get("amount"), data.get("currency")
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        raise ApiError(400, "amount must be a positive integer (smallest currency unit)")
    if not isinstance(currency, str) or len(currency) != 3:
        raise ApiError(400, "currency must be a 3-letter code")
    pid = "pay_" + uuid.uuid4().hex[:16]
    conn.execute(
        "INSERT INTO payments (id, amount, currency, state, created_at) VALUES (?,?,?,?,?)",
        (pid, amount, currency.upper(), "created", time.time()),
    )
    webhooks.enqueue(conn, pid, "payment.created", {"payment_id": pid, "state": "created"})
    log_event("payment_created", payment_id=pid, amount=amount)
    return _to_dict(get_payment(conn, pid))


def apply_action(conn, payment_id, action):
    payment = get_payment(conn, payment_id)
    required, new_state = ACTIONS[action]
    if payment["state"] != required:
        log_event("invalid_transition", payment_id=payment_id, action=action, state=payment["state"])
        raise ApiError(409, f"cannot {action} a payment in state '{payment['state']}'")
    conn.execute("UPDATE payments SET state = ? WHERE id = ?", (new_state, payment_id))
    if action == "capture":
        ledger.post(conn, payment_id, "customer_funds", "merchant_balance", payment["amount"])
    elif action == "refund":
        ledger.post(conn, payment_id, "merchant_balance", "customer_funds", payment["amount"])
    webhooks.enqueue(conn, payment_id, f"payment.{new_state}", {"payment_id": payment_id, "state": new_state})
    log_event(f"payment_{new_state}", payment_id=payment_id)
    return _to_dict(get_payment(conn, payment_id))
