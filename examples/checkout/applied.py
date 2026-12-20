"""How many times each cart was charged, as JSON (for retrycheck.py --applied)."""
import json
import sqlite3
import sys

con = sqlite3.connect(sys.argv[1] if len(sys.argv) > 1 else "shop.db")
print(json.dumps(dict(con.execute("SELECT cart, count(*) FROM charges GROUP BY cart").fetchall())))
