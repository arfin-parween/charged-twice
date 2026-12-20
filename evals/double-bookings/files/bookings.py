"""Class booking API for a fitness studio (standard library only).

  python bookings.py --init         create studio.db
  python bookings.py [--port 8500]

  POST /bookings {"member": "m-12", "class_id": "yoga-0900"}
       books the class and sends the confirmation email (written to the outbox table, sent by a worker)
"""
import argparse
import json
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = "studio.db"


def init():
    con = sqlite3.connect(DB)
    con.executescript("""
    DROP TABLE IF EXISTS bookings; DROP TABLE IF EXISTS outbox;
    CREATE TABLE bookings (id INTEGER PRIMARY KEY, member TEXT NOT NULL, class_id TEXT NOT NULL,
                           created_at TEXT NOT NULL DEFAULT (datetime('now')));
    CREATE TABLE outbox (id INTEGER PRIMARY KEY, to_member TEXT NOT NULL, subject TEXT NOT NULL);
    """)
    con.commit()


def book(body):
    time.sleep(0.05)  # calendar sync
    con = sqlite3.connect(DB, timeout=30)
    try:
        with con:
            bid = con.execute("INSERT INTO bookings (member, class_id) VALUES (?, ?)",
                              (body["member"], body["class_id"])).lastrowid
            con.execute("INSERT INTO outbox (to_member, subject) VALUES (?, ?)",
                        (body["member"], "You're booked: %s" % body["class_id"]))
        return 201, {"booking_id": bid}
    finally:
        con.close()


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/bookings":
            return self.send(404, {"error": "not found"})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        self.send(*book(body))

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
    ap.add_argument("--port", type=int, default=8500)
    ap.add_argument("--init", action="store_true")
    a = ap.parse_args()
    if a.init:
        init()
    else:
        ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()
