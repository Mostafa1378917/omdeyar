"""Deterministic, clearly labelled sample data for the isolated Hesab.Dar demo database."""
from __future__ import annotations

import random
import sqlite3
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

DEMO_DATA_VERSION = "2026-12-13-v1"

BASE_PRODUCTS = [
    ("برنج هاشمی", "کیلوگرم", 1_250_000), ("برنج طارم", "کیلوگرم", 1_180_000),
    ("برنج فجر", "کیلوگرم", 850_000), ("برنج شیرودی", "کیلوگرم", 780_000),
    ("برنج نیم‌دانه", "کیلوگرم", 520_000), ("لوبیا چیتی", "کیلوگرم", 1_050_000),
    ("لوبیا قرمز", "کیلوگرم", 920_000), ("لوبیا سفید", "کیلوگرم", 980_000),
    ("عدس درشت", "کیلوگرم", 720_000), ("نخود", "کیلوگرم", 690_000),
    ("لپه", "کیلوگرم", 760_000), ("ماش", "کیلوگرم", 640_000),
    ("جو پرک", "کیلوگرم", 410_000), ("گندم", "کیلوگرم", 380_000),
    ("آرد سفید", "کیلوگرم", 290_000), ("آرد سنگک", "کیلوگرم", 340_000),
    ("ماکارونی رشته‌ای", "عدد", 180_000), ("ماکارونی فرمی", "عدد", 210_000),
    ("رشته آش", "عدد", 160_000), ("رب گوجه‌فرنگی", "عدد", 260_000),
    ("کنسرو لوبیا", "عدد", 310_000), ("کنسرو تن ماهی", "عدد", 680_000),
    ("کنسرو ذرت", "عدد", 290_000), ("خیارشور", "عدد", 420_000),
    ("روغن مایع", "لیتر", 520_000), ("روغن سرخ‌کردنی", "لیتر", 570_000),
    ("روغن جامد", "کیلوگرم", 610_000), ("قند شکسته", "کیلوگرم", 490_000),
    ("شکر سفید", "کیلوگرم", 430_000), ("چای ایرانی", "کیلوگرم", 2_100_000),
    ("چای خارجی", "کیلوگرم", 2_850_000), ("قهوه فوری", "عدد", 950_000),
    ("بیسکویت ساده", "عدد", 120_000), ("ویفر شکلاتی", "عدد", 145_000),
    ("کیک بسته‌ای", "عدد", 175_000), ("آب معدنی", "لیتر", 45_000),
    ("نوشابه خانواده", "لیتر", 135_000), ("آبمیوه پاکتی", "لیتر", 190_000),
    ("مایع ظرفشویی", "لیتر", 240_000), ("پودر لباسشویی", "کیلوگرم", 390_000),
]

PACK_VARIANTS = [
    ("فله", 1.00, 1),
    ("بسته کوچک", 1.03, 2),
    ("بسته متوسط", 1.06, 5),
    ("بسته بزرگ", 1.09, 10),
    ("بسته عمده", 1.12, 20),
]


def ensure_demo_schema(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS products(
      id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,unit TEXT NOT NULL DEFAULT 'عدد',
      buy_price REAL NOT NULL DEFAULT 0,sell_price REAL NOT NULL DEFAULT 0,stock REAL NOT NULL DEFAULT 0,
      wholesale_price REAL NOT NULL DEFAULT 0,alt_unit TEXT NOT NULL DEFAULT '',alt_factor REAL NOT NULL DEFAULT 1,
      barcode TEXT NOT NULL DEFAULT '',is_active INTEGER NOT NULL DEFAULT 1,
      product_type TEXT NOT NULL DEFAULT 'legacy',pack_unit TEXT NOT NULL DEFAULT 'بسته',
      units_per_pack REAL NOT NULL DEFAULT 0,packs_per_carton REAL NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS customers(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,phone TEXT DEFAULT '',balance REAL NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS suppliers(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,phone TEXT DEFAULT '',balance REAL NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS purchases(id INTEGER PRIMARY KEY AUTOINCREMENT,supplier_id INTEGER,total REAL NOT NULL,paid REAL NOT NULL,created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS purchase_items(id INTEGER PRIMARY KEY AUTOINCREMENT,purchase_id INTEGER NOT NULL,product_id INTEGER NOT NULL,quantity REAL NOT NULL,unit_cost REAL NOT NULL,conversion_factor REAL NOT NULL DEFAULT 1,display_unit TEXT NOT NULL DEFAULT '');
    CREATE TABLE IF NOT EXISTS sales(id INTEGER PRIMARY KEY AUTOINCREMENT,customer_id INTEGER,total REAL NOT NULL,paid REAL NOT NULL,created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS sale_items(id INTEGER PRIMARY KEY AUTOINCREMENT,sale_id INTEGER NOT NULL,product_id INTEGER NOT NULL,quantity REAL NOT NULL,unit_price REAL NOT NULL,conversion_factor REAL NOT NULL DEFAULT 1,display_unit TEXT NOT NULL DEFAULT '',price_level TEXT NOT NULL DEFAULT 'wholesale');
    CREATE TABLE IF NOT EXISTS account_transactions(id INTEGER PRIMARY KEY AUTOINCREMENT,entity_type TEXT NOT NULL,entity_id INTEGER NOT NULL,transaction_type TEXT NOT NULL,amount REAL NOT NULL,description TEXT DEFAULT '',reference_id INTEGER,created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS app_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
    """)


def _rial(value) -> int:
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _date(days_ago: int, hour: int, minute: int) -> str:
    day = date.today() - timedelta(days=days_ago)
    return datetime(day.year, day.month, day.day, hour, minute).strftime("%Y-%m-%d %H:%M:%S")


def seed_demo_data(conn: sqlite3.Connection) -> dict:
    """Insert exactly 200 products, 100 suppliers, 50 customers and 200 invoices once."""
    ensure_demo_schema(conn)
    marker = conn.execute("SELECT value FROM app_meta WHERE key='demo_data_version'").fetchone()
    if marker:
        return {"created": False, "version": marker[0]}

    rng = random.Random(20261213)
    try:
        conn.execute("BEGIN IMMEDIATE")
        product_ids = []
        for base_name, unit, base_cost in BASE_PRODUCTS:
            for variant, price_factor, pack_factor in PACK_VARIANTS:
                name = f"آزمایشی | {base_name} - {variant}"
                buy = _rial(base_cost * price_factor)
                sell = _rial(buy * 1.24)
                wholesale = _rial(buy * 1.16)
                pack_unit = "کیسه" if unit == "کیلوگرم" else ("بطری" if unit == "لیتر" else "بسته")
                cur = conn.execute(
                    """INSERT INTO products
                    (name,unit,buy_price,sell_price,wholesale_price,stock,product_type,
                     pack_unit,units_per_pack,packs_per_carton,is_active)
                    VALUES(?,?,?,?,?,0,?,?,?,6,1)""",
                    (name, unit, buy, sell, wholesale,
                     "عددی" if unit == "عدد" else ("حجمی" if unit == "لیتر" else "وزنی"),
                     pack_unit, pack_factor),
                )
                product_ids.append(cur.lastrowid)

        supplier_ids = []
        for i in range(1, 101):
            cur = conn.execute(
                "INSERT INTO suppliers(name,phone,balance) VALUES(?,?,0)",
                (f"آزمایشی | پخش‌کننده شماره {i:03d}", ""),
            )
            supplier_ids.append(cur.lastrowid)

        customer_ids = []
        for i in range(1, 51):
            cur = conn.execute(
                "INSERT INTO customers(name,phone,balance) VALUES(?,?,0)",
                (f"آزمایشی | فروشگاه مشتری شماره {i:03d}", ""),
            )
            customer_ids.append(cur.lastrowid)

        product_info = {
            row[0]: {"unit": row[1], "buy": row[2], "sell": row[3], "wholesale": row[4], "stock": 0.0}
            for row in conn.execute("SELECT id,unit,buy_price,sell_price,wholesale_price FROM products")
        }

        # 100 purchase invoices; the first two lines of each invoice cover all 200 SKUs.
        for invoice_index in range(100):
            supplier_id = supplier_ids[invoice_index]
            created_at = _date(120 - (invoice_index % 85), 8 + (invoice_index % 8), (invoice_index * 7) % 60)
            selected = [product_ids[invoice_index * 2], product_ids[invoice_index * 2 + 1]]
            selected.extend(rng.sample(product_ids, 3))
            selected = list(dict.fromkeys(selected))
            line_rows = []
            total = 0
            for product_id in selected:
                info = product_info[product_id]
                quantity = float(rng.choice([12, 18, 24, 30, 40, 50])) if info["unit"] == "عدد" else float(rng.choice([10, 15, 20, 25, 30]))
                unit_cost = _rial(info["buy"] * rng.uniform(0.96, 1.05))
                line_total = _rial(Decimal(str(quantity)) * Decimal(unit_cost))
                line_rows.append((product_id, quantity, unit_cost, line_total))
                total += line_total
            paid = _rial(total * rng.choice([0.45, 0.60, 0.75, 0.90, 1.0]))
            cur = conn.execute(
                "INSERT INTO purchases(supplier_id,total,paid,created_at) VALUES(?,?,?,?)",
                (supplier_id, total, paid, created_at),
            )
            purchase_id = cur.lastrowid
            for product_id, quantity, unit_cost, line_total in line_rows:
                info = product_info[product_id]
                old_stock = info["stock"]
                new_stock = old_stock + quantity
                info["buy"] = ((info["buy"] * old_stock) + (unit_cost * quantity)) / new_stock if new_stock else unit_cost
                info["stock"] = new_stock
                conn.execute(
                    """INSERT INTO purchase_items
                    (purchase_id,product_id,quantity,unit_cost,conversion_factor,display_unit)
                    VALUES(?,?,?,?,1,?)""",
                    (purchase_id, product_id, quantity, unit_cost, info["unit"]),
                )
                conn.execute("UPDATE products SET stock=?,buy_price=? WHERE id=?", (new_stock, info["buy"], product_id))
            outstanding = total - paid
            if outstanding:
                conn.execute("UPDATE suppliers SET balance=balance+? WHERE id=?", (outstanding, supplier_id))
                conn.execute(
                    """INSERT INTO account_transactions
                    (entity_type,entity_id,transaction_type,amount,description,reference_id,created_at)
                    VALUES('supplier',?,'increase',?,?,?,?)""",
                    (supplier_id, outstanding, f"بدهی خرید آزمایشی شماره {purchase_id}", purchase_id, created_at),
                )

        # 100 sales invoices over the last 30 days, two invoices per customer.
        for invoice_index in range(100):
            customer_id = customer_ids[invoice_index % 50]
            days_ago = 29 - (invoice_index % 30)
            created_at = _date(days_ago, 9 + (invoice_index % 10), (invoice_index * 11) % 60)
            selected = [product_ids[invoice_index * 2], product_ids[invoice_index * 2 + 1]]
            selected.extend(rng.sample(product_ids, 3))
            selected = list(dict.fromkeys(selected))
            line_rows = []
            total = 0
            for product_id in selected:
                info = product_info[product_id]
                quantity = float(rng.choice([1, 2, 3, 4, 5])) if info["unit"] == "عدد" else float(rng.choice([1, 2, 3, 4, 5]))
                quantity = min(quantity, info["stock"])
                if quantity <= 0:
                    continue
                unit_price = _rial(info["wholesale"] * rng.uniform(0.98, 1.04))
                line_total = _rial(Decimal(str(quantity)) * Decimal(unit_price))
                line_rows.append((product_id, quantity, unit_price, line_total))
                total += line_total
            if not line_rows:
                raise RuntimeError("نمونه‌سازی فروش بدون موجودی کافی متوقف شد.")
            paid = _rial(total * rng.choice([0.35, 0.50, 0.65, 0.80, 1.0]))
            cur = conn.execute(
                "INSERT INTO sales(customer_id,total,paid,created_at) VALUES(?,?,?,?)",
                (customer_id, total, paid, created_at),
            )
            sale_id = cur.lastrowid
            for product_id, quantity, unit_price, line_total in line_rows:
                info = product_info[product_id]
                info["stock"] -= quantity
                conn.execute(
                    """INSERT INTO sale_items
                    (sale_id,product_id,quantity,unit_price,conversion_factor,display_unit,price_level)
                    VALUES(?,?,?,?,1,?,'wholesale')""",
                    (sale_id, product_id, quantity, unit_price, info["unit"]),
                )
                conn.execute("UPDATE products SET stock=? WHERE id=?", (info["stock"], product_id))
            outstanding = total - paid
            if outstanding:
                conn.execute("UPDATE customers SET balance=balance+? WHERE id=?", (outstanding, customer_id))
                conn.execute(
                    """INSERT INTO account_transactions
                    (entity_type,entity_id,transaction_type,amount,description,reference_id,created_at)
                    VALUES('customer',?,'increase',?,?,?,?)""",
                    (customer_id, outstanding, f"بدهی فاکتور فروش آزمایشی شماره {sale_id}", sale_id, created_at),
                )

        conn.execute("INSERT INTO app_meta(key,value) VALUES('demo_data_version',?)", (DEMO_DATA_VERSION,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return {
        "created": True,
        "products": len(product_ids),
        "suppliers": len(supplier_ids),
        "customers": len(customer_ids),
        "purchase_invoices": 100,
        "sales_invoices": 100,
        "total_invoices": 200,
    }
