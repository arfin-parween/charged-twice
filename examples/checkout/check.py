"""Rule: every cart is charged at most once, and every charge has exactly one order."""
import sqlite3
import sys

con = sqlite3.connect(sys.argv[1] if len(sys.argv) > 1 else "shop.db")
charges, = con.execute("SELECT count(*) FROM charges").fetchone()
carts, = con.execute("SELECT count(DISTINCT cart) FROM charges").fetchone()
orders, = con.execute("SELECT count(*) FROM orders").fetchone()
extra, = con.execute("SELECT coalesce(sum(amount), 0) FROM charges WHERE id NOT IN "
                     "(SELECT min(id) FROM charges GROUP BY cart)").fetchone()
if charges != carts or orders != charges:
    print("%d carts paid, %d charges, %d orders: %d extra charges, %s overcharged"
          % (carts, charges, orders, charges - carts, format(extra / 100, ",.2f")))
    sys.exit(1)
print("%d carts, %d charges, %d orders" % (carts, charges, orders))
