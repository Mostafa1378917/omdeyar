import sqlite3
import unittest

from demo_data import ensure_demo_schema, seed_demo_data


class DemoDataTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        ensure_demo_schema(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_seed_creates_expected_isolated_dataset_and_balances(self):
        result = seed_demo_data(self.conn)
        self.assertTrue(result["created"])
        self.assertEqual(result["products"], 200)
        self.assertEqual(result["suppliers"], 100)
        self.assertEqual(result["customers"], 50)
        self.assertEqual(result["purchase_invoices"], 100)
        self.assertEqual(result["sales_invoices"], 100)

        counts = {
            table: self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("products", "suppliers", "customers", "purchases", "sales")
        }
        self.assertEqual(counts, {
            "products": 200, "suppliers": 100, "customers": 50,
            "purchases": 100, "sales": 100,
        })
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM products WHERE name NOT LIKE 'آزمایشی | %'"
        ).fetchone()[0], 0)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM sales s WHERE ABS(s.total - (SELECT COALESCE(SUM(si.quantity*si.unit_price),0) FROM sale_items si WHERE si.sale_id=s.id)) > 1"
        ).fetchone()[0], 0)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM purchases p WHERE ABS(p.total - (SELECT COALESCE(SUM(pi.quantity*pi.unit_cost),0) FROM purchase_items pi WHERE pi.purchase_id=p.id)) > 1"
        ).fetchone()[0], 0)
        self.assertGreater(self.conn.execute("SELECT SUM(balance) FROM customers").fetchone()[0], 0)
        self.assertGreater(self.conn.execute("SELECT SUM(balance) FROM suppliers").fetchone()[0], 0)
        self.assertGreater(self.conn.execute("SELECT SUM(stock) FROM products").fetchone()[0], 0)

    def test_seed_is_idempotent(self):
        first = seed_demo_data(self.conn)
        second = seed_demo_data(self.conn)
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM products").fetchone()[0], 200)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0], 100)


if __name__ == "__main__":
    unittest.main()
