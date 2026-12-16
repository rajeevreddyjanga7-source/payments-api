import sys

from . import db


def reconcile(conn):
    """Return a list of human-readable problems; an empty list means the books balance."""
    issues = []
    t = conn.execute("SELECT COALESCE(SUM(debit),0) d, COALESCE(SUM(credit),0) c FROM ledger_entries").fetchone()
    if t["d"] != t["c"]:
        issues.append(f"ledger out of balance: debits={t['d']} credits={t['c']}")

    for p in conn.execute("SELECT id, amount, state FROM payments").fetchall():
        s = conn.execute(
            "SELECT COALESCE(SUM(debit),0) d, COALESCE(SUM(credit),0) c FROM ledger_entries WHERE payment_id = ?",
            (p["id"],),
        ).fetchone()
        if s["d"] != s["c"]:
            issues.append(f"{p['id']}: entries unbalanced (debits={s['d']} credits={s['c']})")
        merchant = conn.execute(
            "SELECT COALESCE(SUM(credit) - SUM(debit),0) b FROM ledger_entries "
            "WHERE payment_id = ? AND account = 'merchant_balance'",
            (p["id"],),
        ).fetchone()["b"]
        expected = p["amount"] if p["state"] == "captured" else 0
        if merchant != expected:
            issues.append(f"{p['id']}: state '{p['state']}' expects merchant balance {expected}, ledger has {merchant}")
    return issues


def main(path):
    conn = db.connect(path)
    issues = reconcile(conn)
    for i in issues:
        print("MISMATCH:", i)
    print("OK: ledger reconciles" if not issues else f"{len(issues)} problem(s) found")
    return 1 if issues else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "payments.db"))
