"""Checkout API (standard library only). The mobile app retries a checkout if the request fails.

  python app.py [--port 8000] [--db ../shop.db]

  POST /checkout  {"cart": "cart-123", "amount": 4999}   charge the card, create the order
                  header Idempotency-Key: sent by the app on every checkout
"""
import argparse
import hashlib
import json
import sqlite3
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = "../shop.db"


def db():
    return sqlite3.connect(DB, timeout=30)


def charge_card(cart, amount, idempotency_key=None):
    """Stands in for the payment provider: a separate system, so a charge can't be rolled back with our
    transaction. Like Stripe, it returns the earlier charge when it gets an idempotency key it has seen.
    Most cards clear in 30 ms; some take 1.3 s (3-D Secure, a slow bank)."""
    time.sleep(1.3 if zlib.crc32(cart.encode()) % 10 == 0 else 0.03)
    con = db()
    try:
        with con:
            if idempotency_key:
                row = con.execute("SELECT id FROM charges WHERE provider_key = ?", (idempotency_key,)).fetchone()
                if row:
                    return row[0]
            return con.execute("INSERT INTO charges (cart, amount, provider_key) VALUES (?, ?, ?)",
                               (cart, amount, idempotency_key)).lastrowid
    finally:
        con.close()


def checkout(body, key):
    """Idempotent checkout. The first request with a key claims it (a unique row, written before any work);
    a retry of a finished request gets the same response again; a retry while the first is still running
    is told to come back; the same key with a different body is refused."""
    if not key:
        return 400, {"error": "Idempotency-Key header required"}
    fingerprint = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    con = db()
    try:
        try:
            with con:
                con.execute("INSERT INTO idempotency_keys (key, fingerprint, status) VALUES (?, ?, 'processing')",
                            (key, fingerprint))
        except sqlite3.IntegrityError:
            fp, status, code, response = con.execute(
                "SELECT fingerprint, status, response_code, response FROM idempotency_keys WHERE key = ?",
                (key,)).fetchone()
            if fp != fingerprint:
                return 422, {"error": "Idempotency-Key reused with a different request"}
            if status == "processing":
                return 409, {"error": "this checkout is still being processed"}, [("Retry-After", "1")]
            return code, json.loads(response)  # the original answer, again
        try:
            with con:  # the work and the stored response commit together
                charge_id = charge_card(body["cart"], body["amount"], idempotency_key=key)
                order_id = con.execute("INSERT INTO orders (cart, amount, charge_id) VALUES (?, ?, ?)",
                                       (body["cart"], body["amount"], charge_id)).lastrowid
                out = {"order_id": order_id, "charge_id": charge_id}
                con.execute("UPDATE idempotency_keys SET status = 'done', response_code = 201, response = ? "
                            "WHERE key = ?", (json.dumps(out), key))
            return 201, out
        except Exception:
            with con:  # nothing happened: free the key so a retry can try again
                con.execute("DELETE FROM idempotency_keys WHERE key = ? AND status = 'processing'", (key,))
            raise
    finally:
        con.close()


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/checkout":
            return self.send(404, {"error": "not found"})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        status, out, *headers = checkout(body, self.headers.get("Idempotency-Key"))
        self.send(status, out, headers[0] if headers else ())

    def send(self, status, obj, headers=()):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--db", default="../shop.db")
    a = ap.parse_args()
    DB = a.db
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()
