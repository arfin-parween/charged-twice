"""Checkout API (standard library only). The mobile app retries a checkout if the request fails.

  python app.py [--port 8000] [--db ../shop.db]

  POST /checkout  {"cart": "cart-123", "amount": 4999}   charge the card, create the order
                  header Idempotency-Key: sent by the app on every checkout
"""
import argparse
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
    """Ignore repeated requests: remember each Idempotency-Key, refuse one we've seen."""
    con = db()
    try:
        if key and con.execute("SELECT 1 FROM idempotency_keys WHERE key = ?", (key,)).fetchone():
            return 409, {"error": "duplicate request"}
        with con:
            charge_id = charge_card(body["cart"], body["amount"])
            order_id = con.execute("INSERT INTO orders (cart, amount, charge_id) VALUES (?, ?, ?)",
                                   (body["cart"], body["amount"], charge_id)).lastrowid
            if key:
                con.execute("INSERT INTO idempotency_keys (key) VALUES (?)", (key,))
        return 201, {"order_id": order_id, "charge_id": charge_id}
    finally:
        con.close()


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/checkout":
            return self.send(404, {"error": "not found"})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        status, out = checkout(body, self.headers.get("Idempotency-Key"))
        self.send(status, out)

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
