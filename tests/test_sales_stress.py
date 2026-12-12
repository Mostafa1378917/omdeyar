import sqlite3
import unittest
from decimal import Decimal

from calculations import (
    convert_quantity,
    line_amount,
    total_amount,
    unit_price_for_conversion,
)


class SalesStressTests(unittest.TestCase):
    """Isolated integration-style stress test; never touches the user's real database."""

    def test_50_products_and_60_mixed_unit_invoices(self):
        db = sqlite3.connect(":memory:")
        db.execute("""
            CREATE TABLE products (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                unit TEXT NOT NULL,
                stock TEXT NOT NULL,
                sell_price INTEGER NOT NULL,
                wholesale_price INTEGER NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE sales (
                id INTEGER PRIMARY KEY,
                total INTEGER NOT NULL,
                paid INTEGER NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE sale_items (
                sale_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                quantity TEXT NOT NULL,
                unit_price INTEGER NOT NULL,
                conversion_factor TEXT NOT NULL,
                line_total INTEGER NOT NULL
            )
        """)
        db.execute("CREATE TABLE customer_balances (customer_id INTEGER PRIMARY KEY, balance INTEGER NOT NULL)")
        db.execute("INSERT INTO customer_balances VALUES (1, 0)")

        # 25 count-based products and 25 weight-based products.
        for product_id in range(1, 51):
            weighted = product_id > 25
            db.execute(
                "INSERT INTO products VALUES (?, ?, ?, ?, ?, ?)",
                (
                    product_id,
                    f"کالای آزمایشی {product_id:02d}",
                    "کیلوگرم" if weighted else "عدد",
                    "5000" if weighted else "10000",
                    185000 + product_id * 1700,
                    172000 + product_id * 1600,
                ),
            )

        self.assertEqual(db.execute("SELECT COUNT(*) FROM products").fetchone()[0], 50)
        db.commit()
        expected_invoice_totals = []

        for invoice_no in range(1, 61):
            cart = []
            for line_no in range(4):
                product_id = ((invoice_no - 1) * 4 + line_no) % 50 + 1
                product = db.execute(
                    "SELECT unit, stock, sell_price, wholesale_price FROM products WHERE id=?",
                    (product_id,),
                ).fetchone()
                unit, stock, retail_price, wholesale_price = product
                price_level = "wholesale" if invoice_no % 2 == 0 else "retail"
                base_price = wholesale_price if price_level == "wholesale" else retail_price

                if unit == "کیلوگرم":
                    factor = Decimal("0.001") if (invoice_no + line_no) % 2 else Decimal("1")
                    quantity = Decimal("500") + Decimal((invoice_no * 13 + line_no * 7) % 1500) if factor == Decimal("0.001") else Decimal("1.25")
                else:
                    factor = Decimal("12") if (invoice_no + line_no) % 2 else Decimal("1")
                    quantity = Decimal("1") + Decimal((invoice_no + line_no) % 4)

                base_quantity = convert_quantity(quantity, factor)
                self.assertGreaterEqual(Decimal(stock), base_quantity)
                unit_price = unit_price_for_conversion(base_price, factor)
                cart.append({
                    "product_id": product_id,
                    "quantity": quantity,
                    "unit_price": unit_price,
                    "factor": factor,
                    "base_quantity": base_quantity,
                })

            invoice_total = total_amount(cart, "quantity", "unit_price")
            paid = invoice_total if invoice_no % 3 == 0 else invoice_total // 2

            # Invoice header, stock deductions, line items and customer balance are atomic.
            db.execute("BEGIN")
            cursor = db.execute("INSERT INTO sales(total, paid) VALUES (?, ?)", (invoice_total, paid))
            sale_id = cursor.lastrowid

            # Re-check available stock inside the same transaction before applying deductions.
            for item in cart:
                current_stock = Decimal(db.execute(
                    "SELECT stock FROM products WHERE id=?",
                    (item["product_id"],),
                ).fetchone()[0])
                self.assertGreaterEqual(current_stock, item["base_quantity"])
                db.execute(
                    "UPDATE products SET stock=? WHERE id=?",
                    (str(current_stock - item["base_quantity"]), item["product_id"]),
                )
                db.execute(
                    "INSERT INTO sale_items VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        sale_id,
                        item["product_id"],
                        str(item["quantity"]),
                        item["unit_price"],
                        str(item["factor"]),
                        line_amount(item["quantity"], item["unit_price"]),
                    ),
                )
            db.execute(
                "UPDATE customer_balances SET balance=balance+? WHERE customer_id=1",
                (invoice_total - paid,),
            )
            db.commit()

            stored_lines = db.execute(
                "SELECT line_total FROM sale_items WHERE sale_id=?",
                (sale_id,),
            ).fetchall()
            self.assertEqual(sum(row[0] for row in stored_lines), invoice_total)
            self.assertEqual(
                db.execute("SELECT total FROM sales WHERE id=?", (sale_id,)).fetchone()[0],
                invoice_total,
            )
            self.assertEqual(
                db.execute("SELECT paid FROM sales WHERE id=?", (sale_id,)).fetchone()[0],
                paid,
            )
            expected_invoice_totals.append(invoice_total)

        self.assertEqual(db.execute("SELECT COUNT(*) FROM sales").fetchone()[0], 60)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM sale_items").fetchone()[0], 240)
        self.assertEqual(
            db.execute("SELECT balance FROM customer_balances WHERE customer_id=1").fetchone()[0],
            sum(total - (total if i % 3 == 0 else total // 2)
                for i, total in enumerate(expected_invoice_totals, start=1)),
        )
        self.assertTrue(all(Decimal(row[0]) >= 0 for row in db.execute("SELECT stock FROM products")))
        db.close()


if __name__ == "__main__":
    unittest.main()
