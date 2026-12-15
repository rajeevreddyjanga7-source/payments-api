import time


def post(conn, payment_id, debit_account, credit_account, amount):
    """Write one balanced double-entry pair. Must be called inside an open transaction."""
    now = time.time()
    conn.execute(
        "INSERT INTO ledger_entries (payment_id, account, debit, credit, created_at) VALUES (?,?,?,0,?)",
        (payment_id, debit_account, amount, now),
    )
    conn.execute(
        "INSERT INTO ledger_entries (payment_id, account, debit, credit, created_at) VALUES (?,?,0,?,?)",
        (payment_id, credit_account, amount, now),
    )


def balance(conn, account):
    row = conn.execute(
        "SELECT COALESCE(SUM(credit) - SUM(debit), 0) AS b FROM ledger_entries WHERE account = ?",
        (account,),
    ).fetchone()
    return row["b"]
