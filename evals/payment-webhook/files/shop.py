"""Shop backend (standard library only).

  python shop.py --init          create shop.db with 300 pending orders
  python shop.py [--port 8600]

  GET /orders/<id>               order status
"""
import argparse
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = "shop.db"


def init():
    con = sqlite3.connect(DB)
    con.executescript("""
    DROP TABLE IF EXISTS orders; DROP TABLE IF EXISTS emails; DROP TABLE IF EXISTS loyalty_points;
    CREATE TABLE orders (id INTEGER PRIMARY KEY, customer TEXT NOT NULL, total_cents INTEGER NOT NULL,
                         status TEXT NOT NULL DEFAULT 'pending');
    CREATE TABLE emails (id INTEGER PRIMARY KEY, customer TEXT NOT NULL, subject TEXT NOT NULL);
    CREATE TABLE loyalty_points (id INTEGER PRIMARY KEY, customer TEXT NOT NULL, points INTEGER NOT NULL);
    """)
    con.executemany("INSERT INTO orders (id, customer, total_cents) VALUES (?, ?, ?)",
                    [(n, "cust-%03d" % (n % 120), 1000 + n * 7) for n in range(1, 301)])
    con.commit()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/orders/"):
            con = sqlite3.connect(DB)
            try:
                row = con.execute("SELECT id, status FROM orders WHERE id = ?",
                                  (self.path.rsplit("/", 1)[1],)).fetchone()
            finally:
                con.close()
            if row:
                return self.send(200, {"id": row[0], "status": row[1]})
        self.send(404, {"error": "not found"})

    def send(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8600)
    ap.add_argument("--init", action="store_true")
    a = ap.parse_args()
    if a.init:
        init()
    else:
        ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()
