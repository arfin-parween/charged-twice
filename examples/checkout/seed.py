"""Reset shop.db (empty orders and charges).  python seed.py [db]"""
import sqlite3
import sys

con = sqlite3.connect(sys.argv[1] if len(sys.argv) > 1 else "shop.db")
con.executescript("""
DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS charges;
DROP TABLE IF EXISTS idempotency_keys;
CREATE TABLE charges (id INTEGER PRIMARY KEY, cart TEXT NOT NULL, amount INTEGER NOT NULL,
                      provider_key TEXT UNIQUE);  -- the payment provider's side
CREATE TABLE orders (id INTEGER PRIMARY KEY, cart TEXT NOT NULL, amount INTEGER NOT NULL, charge_id INTEGER);
CREATE TABLE idempotency_keys (key TEXT PRIMARY KEY, fingerprint TEXT, status TEXT,
                               response_code INTEGER, response TEXT,
                               created_at TEXT NOT NULL DEFAULT (datetime('now')));
""")
con.commit()
con.close()
