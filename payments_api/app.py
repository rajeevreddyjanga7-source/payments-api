import hashlib
import json
import time

from flask import Flask, jsonify, request

from . import db, service
from .service import ApiError


def create_app(db_path="payments.db"):
    app = Flask(__name__)
    db.init_db(db_path)

    def run(handler):
        """Run a write handler in one atomic transaction, with Idempotency-Key replay support.

        BEGIN IMMEDIATE takes SQLite's write lock, so two concurrent requests with the same key
        are serialized: the second one finds the stored response and replays it.
        Only successful (2xx) responses are stored, so a failed request can be retried with the same key.
        """
        key = request.headers.get("Idempotency-Key")
        fingerprint = hashlib.sha256(
            (request.method + request.path).encode() + request.get_data()
        ).hexdigest()
        conn = db.connect(db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            if key:
                row = conn.execute("SELECT * FROM idempotency_keys WHERE key = ?", (key,)).fetchone()
                if row:
                    conn.execute("ROLLBACK")
                    if row["request_hash"] != fingerprint:
                        return jsonify(error="Idempotency-Key reused with a different request"), 422
                    resp = jsonify(json.loads(row["response"]))
                    resp.status_code = row["status"]
                    resp.headers["Idempotent-Replayed"] = "true"
                    return resp
            status, body = handler(conn)
            if key:
                conn.execute(
                    "INSERT INTO idempotency_keys (key, request_hash, status, response, created_at) VALUES (?,?,?,?,?)",
                    (key, fingerprint, status, json.dumps(body), time.time()),
                )
            conn.execute("COMMIT")
            return jsonify(body), status
        except ApiError as e:
            conn.execute("ROLLBACK")
            return jsonify(error=e.message), e.status
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    @app.post("/payments")
    def create():
        data = request.get_json(silent=True) or {}
        return run(lambda conn: (201, service.create_payment(conn, data)))

    @app.post("/payments/<payment_id>/<action>")
    def act(payment_id, action):
        if action not in service.ACTIONS:
            return jsonify(error="unknown action"), 404
        return run(lambda conn: (200, service.apply_action(conn, payment_id, action)))

    @app.get("/payments/<payment_id>")
    def read(payment_id):
        conn = db.connect(db_path)
        try:
            return jsonify(service._to_dict(service.get_payment(conn, payment_id)))
        except ApiError as e:
            return jsonify(error=e.message), e.status
        finally:
            conn.close()

    return app
