import sqlite3
import tempfile
import unittest
from pathlib import Path

from main import Database


class LegacyRialMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="omdeyar-migration-")
        self.db_path = Path(self.temp_dir.name) / "legacy.db"
        conn = sqlite3.connect(self.db_path)
        conn.executescript("""
            CREATE TABLE products(
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, unit TEXT NOT NULL,
                buy_price REAL NOT NULL DEFAULT 0, sell_price REAL NOT NULL DEFAULT 0,
                stock REAL NOT NULL DEFAULT 0, alt_unit TEXT NOT NULL DEFAULT '',
                alt_factor REAL NOT NULL DEFAULT 1
            );
            CREATE TABLE customers(id INTEGER PRIMARY KEY, name TEXT NOT NULL, phone TEXT, balance REAL NOT NULL DEFAULT 0);
            CREATE TABLE suppliers(id INTEGER PRIMARY KEY, name TEXT NOT NULL, phone TEXT, balance REAL NOT NULL DEFAULT 0);
            CREATE TABLE purchases(id INTEGER PRIMARY KEY, supplier_id INTEGER, total REAL NOT NULL, paid REAL NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE purchase_items(id INTEGER PRIMARY KEY, purchase_id INTEGER NOT NULL, product_id INTEGER NOT NULL, quantity REAL NOT NULL, unit_cost REAL NOT NULL);
            CREATE TABLE sales(id INTEGER PRIMARY KEY, customer_id INTEGER, total REAL NOT NULL, paid REAL NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE sale_items(id INTEGER PRIMARY KEY, sale_id INTEGER NOT NULL, product_id INTEGER NOT NULL, quantity REAL NOT NULL, unit_price REAL NOT NULL);
            CREATE TABLE account_transactions(
                id INTEGER PRIMARY KEY, entity_type TEXT NOT NULL, entity_id INTEGER NOT NULL,
                transaction_type TEXT NOT NULL, amount REAL NOT NULL, description TEXT DEFAULT '',
                reference_id INTEGER, created_at TEXT NOT NULL
            );
            INSERT INTO products(id,name,unit,buy_price,sell_price,stock) VALUES(1,'آزمایشی','عدد',100,150,8);
            INSERT INTO customers(id,name,balance) VALUES(1,'مشتری',250);
            INSERT INTO suppliers(id,name,balance) VALUES(1,'تأمین‌کننده',300);
            INSERT INTO purchases(id,supplier_id,total,paid,created_at) VALUES(1,1,1000,400,'2025-01-01');
            INSERT INTO purchase_items(id,purchase_id,product_id,quantity,unit_cost) VALUES(1,1,1,10,100);
            INSERT INTO sales(id,customer_id,total,paid,created_at) VALUES(1,1,500,200,'2025-01-02');
            INSERT INTO sale_items(id,sale_id,product_id,quantity,unit_price) VALUES(1,1,2,150);
            INSERT INTO account_transactions(id,entity_type,entity_id,transaction_type,amount,created_at)
                VALUES(1,'customer',1,'opening',250,'2025-01-01');
        """)
        conn.commit()
        conn.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_all_legacy_money_columns_convert_from_toman_to_rial(self):
        db = Database(self.db_path)
        try:
            expected = {
                "products": ("buy_price", 1000),
                "customers": ("balance", 2500),
                "suppliers": ("balance", 3000),
                "purchases": ("total", 10000),
                "purchase_paid": ("paid", 4000),
                "purchase_items": ("unit_cost", 1000),
                "sales": ("total", 5000),
                "sales_paid": ("paid", 2000),
                "sale_items": ("unit_price", 1500),
                "account_transactions": ("amount", 2500),
            }
            for table, (column, value) in expected.items():
                actual = db.rows(f"SELECT {column} FROM {table} WHERE id=1")[0][0]
                self.assertEqual(actual, value, f"{table}.{column} was not migrated")
            self.assertEqual(db.rows("SELECT buy_price FROM products WHERE id=1")[0][0], 1000)
        finally:
            db.conn.close()

    def test_rial_migration_is_idempotent(self):
        db = Database(self.db_path)
        try:
            db.setup()
            self.assertEqual(db.rows("SELECT total FROM purchases WHERE id=1")[0][0], 10000)
            self.assertEqual(db.rows("SELECT unit_cost FROM purchase_items WHERE id=1")[0][0], 1000)
            self.assertEqual(db.rows("SELECT amount FROM account_transactions WHERE id=1")[0][0], 2500)
        finally:
            db.conn.close()


if __name__ == "__main__":
    unittest.main()
