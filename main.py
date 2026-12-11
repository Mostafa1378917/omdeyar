import sys
import sqlite3
from pathlib import Path
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QTabWidget, QTableWidget, QTableWidgetItem, QDialog,
    QFormLayout, QLineEdit, QComboBox, QDoubleSpinBox, QMessageBox,
    QHeaderView, QSpinBox
)

APP_DIR = Path.home() / "Documents" / "Omdeyar"
APP_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = APP_DIR / "omdeyar.db"


def money(value):
    return f"{value:,.0f}"


class Database:
    def __init__(self):
        self.conn = sqlite3.connect(DB_PATH)
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.setup()

    def setup(self):
        self.conn.executescript("""
        CREATE TABLE IF NOT EXISTS products(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            unit TEXT NOT NULL DEFAULT 'عدد',
            buy_price REAL NOT NULL DEFAULT 0,
            sell_price REAL NOT NULL DEFAULT 0,
            stock REAL NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS customers(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            phone TEXT DEFAULT '',
            balance REAL NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS sales(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER,
            total REAL NOT NULL,
            paid REAL NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(customer_id) REFERENCES customers(id)
        );
        CREATE TABLE IF NOT EXISTS sale_items(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sale_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            quantity REAL NOT NULL,
            unit_price REAL NOT NULL,
            FOREIGN KEY(sale_id) REFERENCES sales(id),
            FOREIGN KEY(product_id) REFERENCES products(id)
        );
        """)
        self.conn.commit()

    def rows(self, sql, args=()):
        return self.conn.execute(sql, args).fetchall()

    def run(self, sql, args=()):
        cur = self.conn.execute(sql, args)
        self.conn.commit()
        return cur


class EntryDialog(QDialog):
    def __init__(self, title, fields, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(360)
        self.values = {}
        layout = QVBoxLayout(self)
        form = QFormLayout()
        for key, label, kind in fields:
            if kind == "number":
                widget = QDoubleSpinBox()
                widget.setMaximum(1_000_000_000)
                widget.setDecimals(2)
                widget.setGroupSeparatorShown(True)
            else:
                widget = QLineEdit()
            self.values[key] = widget
            form.addRow(label, widget)
        layout.addLayout(form)
        buttons = QHBoxLayout()
        save = QPushButton("ذخیره")
        cancel = QPushButton("انصراف")
        save.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(save)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)

    def data(self):
        return {k: (w.value() if isinstance(w, QDoubleSpinBox) else w.text().strip())
                for k, w in self.values.items()}


class Omdeyar(QMainWindow):
    def __init__(self):
        super().__init__()
        self.db = Database()
        self.setWindowTitle("عمده‌یار | مدیریت فروشگاه")
        self.resize(1100, 700)
        self.setLayoutDirection(Qt.RightToLeft)
        self.setStyleSheet("""
            QWidget { font-family: Tahoma; font-size: 10pt; }
            QMainWindow, QWidget { background: #f5f7fb; color: #202938; }
            QTabWidget::pane { border: 1px solid #dce2ea; background: white; }
            QTabBar::tab { background: #e8edf5; padding: 12px 24px; margin: 2px; }
            QTabBar::tab:selected { background: #2457a6; color: white; }
            QPushButton { background: #2457a6; color: white; border: 0; padding: 9px 16px; border-radius: 5px; }
            QPushButton:hover { background: #174481; }
            QLineEdit, QDoubleSpinBox, QSpinBox, QComboBox { background: white; padding: 7px; border: 1px solid #ccd4df; border-radius: 4px; }
            QTableWidget { background: white; gridline-color: #e5e9ef; }
            QHeaderView::section { background: #e8edf5; padding: 8px; border: 0; font-weight: bold; }
        """)
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.build_dashboard()
        self.build_products()
        self.build_customers()
        self.build_sales()
        self.refresh_all()

    def page(self, title):
        page = QWidget()
        layout = QVBoxLayout(page)
        heading = QLabel(title)
        heading.setStyleSheet("font-size: 18pt; font-weight: bold; padding: 10px;")
        layout.addWidget(heading)
        self.tabs.addTab(page, title)
        return page, layout

    def build_dashboard(self):
        page, layout = self.page("داشبورد")
        self.summary = QLabel()
        self.summary.setStyleSheet("font-size: 14pt; background: white; padding: 24px; border-radius: 8px;")
        layout.addWidget(self.summary)
        note = QLabel("به عمده‌یار خوش آمدید. اطلاعات به‌صورت محلی روی همین رایانه ذخیره می‌شود.")
        note.setStyleSheet("padding: 12px; color: #536174;")
        layout.addWidget(note)
        layout.addStretch()

    def build_products(self):
        page, layout = self.page("کالاها و انبار")
        bar = QHBoxLayout()
        add = QPushButton("＋ افزودن کالا")
        add.clicked.connect(self.add_product)
        refresh = QPushButton("به‌روزرسانی")
        refresh.clicked.connect(self.refresh_products)
        bar.addWidget(add)
        bar.addWidget(refresh)
        bar.addStretch()
        layout.addLayout(bar)
        self.products_table = QTableWidget(0, 6)
        self.products_table.setHorizontalHeaderLabels(["کد", "نام کالا", "واحد", "قیمت خرید", "قیمت فروش", "موجودی"])
        self.prepare_table(self.products_table)
        layout.addWidget(self.products_table)

    def build_customers(self):
        page, layout = self.page("مشتریان")
        bar = QHBoxLayout()
        add = QPushButton("＋ افزودن مشتری")
        add.clicked.connect(self.add_customer)
        bar.addWidget(add)
        bar.addStretch()
        layout.addLayout(bar)
        self.customers_table = QTableWidget(0, 4)
        self.customers_table.setHorizontalHeaderLabels(["کد", "نام مشتری", "تلفن", "مانده حساب"])
        self.prepare_table(self.customers_table)
        layout.addWidget(self.customers_table)

    def build_sales(self):
        page, layout = self.page("فروش")
        form = QFormLayout()
        self.sale_product = QComboBox()
        self.sale_customer = QComboBox()
        self.sale_quantity = QDoubleSpinBox()
        self.sale_quantity.setMaximum(1_000_000)
        self.sale_quantity.setMinimum(0.01)
        self.sale_quantity.setValue(1)
        self.sale_paid = QDoubleSpinBox()
        self.sale_paid.setMaximum(1_000_000_000)
        self.sale_paid.setGroupSeparatorShown(True)
        self.sale_paid.setDecimals(0)
        form.addRow("کالا:", self.sale_product)
        form.addRow("مشتری (اختیاری):", self.sale_customer)
        form.addRow("تعداد:", self.sale_quantity)
        form.addRow("مبلغ پرداختی:", self.sale_paid)
        layout.addLayout(form)
        save = QPushButton("ثبت فروش")
        save.clicked.connect(self.record_sale)
        layout.addWidget(save)
        self.sales_table = QTableWidget(0, 5)
        self.sales_table.setHorizontalHeaderLabels(["شماره", "مشتری", "مبلغ کل", "پرداختی", "تاریخ و ساعت"])
        self.prepare_table(self.sales_table)
        layout.addWidget(self.sales_table)

    def prepare_table(self, table):
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.verticalHeader().setVisible(False)

    def add_product(self):
        d = EntryDialog("افزودن کالا", [
            ("name", "نام کالا", "text"), ("unit", "واحد (عدد، کیلو...)", "text"),
            ("buy", "قیمت خرید", "number"), ("sell", "قیمت فروش", "number"),
            ("stock", "موجودی اولیه", "number")], self)
        if d.exec() == QDialog.Accepted:
            v = d.data()
            if not v["name"]:
                QMessageBox.warning(self, "خطا", "نام کالا را وارد کنید.")
                return
            self.db.run("INSERT INTO products(name,unit,buy_price,sell_price,stock) VALUES(?,?,?,?,?)",
                        (v["name"], v["unit"] or "عدد", v["buy"], v["sell"], v["stock"]))
            self.refresh_all()

    def add_customer(self):
        d = EntryDialog("افزودن مشتری", [
            ("name", "نام مشتری", "text"), ("phone", "شماره تماس", "text")], self)
        if d.exec() == QDialog.Accepted:
            v = d.data()
            if not v["name"]:
                QMessageBox.warning(self, "خطا", "نام مشتری را وارد کنید.")
                return
            self.db.run("INSERT INTO customers(name,phone) VALUES(?,?)", (v["name"], v["phone"]))
            self.refresh_all()

    def record_sale(self):
        if self.sale_product.count() == 0:
            QMessageBox.warning(self, "فروش", "ابتدا یک کالا ثبت کنید.")
            return
        product_id = self.sale_product.currentData()
        product = self.db.rows("SELECT name,sell_price,stock FROM products WHERE id=?", (product_id,))[0]
        qty = self.sale_quantity.value()
        if qty > product[2]:
            QMessageBox.warning(self, "موجودی ناکافی", f"موجودی {product[0]} کافی نیست. موجودی فعلی: {product[2]:g}")
            return
        total = qty * product[1]
        paid = self.sale_paid.value()
        customer_id = self.sale_customer.currentData()
        if paid > total:
            QMessageBox.warning(self, "مبلغ نامعتبر", "مبلغ پرداختی نمی‌تواند بیشتر از مبلغ کل باشد.")
            return
        try:
            cur = self.db.conn.cursor()
            cur.execute("INSERT INTO sales(customer_id,total,paid,created_at) VALUES(?,?,?,?)",
                        (customer_id, total, paid, datetime.now().strftime("%Y-%m-%d %H:%M")))
            sale_id = cur.lastrowid
            cur.execute("INSERT INTO sale_items(sale_id,product_id,quantity,unit_price) VALUES(?,?,?,?)",
                        (sale_id, product_id, qty, product[1]))
            cur.execute("UPDATE products SET stock=stock-? WHERE id=?", (qty, product_id))
            if customer_id and total > paid:
                cur.execute("UPDATE customers SET balance=balance+? WHERE id=?", (total-paid, customer_id))
            self.db.conn.commit()
        except Exception as e:
            self.db.conn.rollback()
            QMessageBox.critical(self, "خطا", str(e))
            return
        QMessageBox.information(self, "ثبت فروش", f"فروش با موفقیت ثبت شد.\nمبلغ کل: {money(total)}")
        self.sale_paid.setValue(0)
        self.refresh_all()

    def refresh_products(self):
        rows = self.db.rows("SELECT id,name,unit,buy_price,sell_price,stock FROM products ORDER BY id DESC")
        self.fill_table(self.products_table, [[r[0], r[1], r[2], money(r[3]), money(r[4]), f"{r[5]:g}"] for r in rows])

    def refresh_customers(self):
        rows = self.db.rows("SELECT id,name,phone,balance FROM customers ORDER BY id DESC")
        self.fill_table(self.customers_table, [[r[0], r[1], r[2], money(r[3])] for r in rows])

    def refresh_sales(self):
        rows = self.db.rows("""SELECT s.id,COALESCE(c.name,'مشتری نقدی'),s.total,s.paid,s.created_at
                               FROM sales s LEFT JOIN customers c ON c.id=s.customer_id ORDER BY s.id DESC""")
        self.fill_table(self.sales_table, [[r[0], r[1], money(r[2]), money(r[3]), r[4]] for r in rows])

    def fill_table(self, table, rows):
        table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                item = QTableWidgetItem(str(value))
                item.setTextAlignment(Qt.AlignCenter)
                table.setItem(i, j, item)

    def refresh_all(self):
        self.refresh_products()
        self.refresh_customers()
        self.refresh_sales()
        self.sale_product.clear()
        for pid, name, price, stock in self.db.rows("SELECT id,name,sell_price,stock FROM products ORDER BY name"):
            self.sale_product.addItem(f"{name} | {money(price)} | موجودی: {stock:g}", pid)
        self.sale_customer.clear()
        self.sale_customer.addItem("فروش نقدی / بدون مشتری", None)
        for cid, name in self.db.rows("SELECT id,name FROM customers ORDER BY name"):
            self.sale_customer.addItem(name, cid)
        products = self.db.rows("SELECT COUNT(*) FROM products")[0][0]
        customers = self.db.rows("SELECT COUNT(*) FROM customers")[0][0]
        today = datetime.now().strftime("%Y-%m-%d")
        daily = self.db.rows("SELECT COALESCE(SUM(total),0) FROM sales WHERE created_at LIKE ?", (today+"%",))[0][0]
        self.summary.setText(
            f"تعداد کالاها: {products}\nتعداد مشتریان: {customers}\nفروش امروز: {money(daily)} تومان\n\n"
            f"محل ذخیره اطلاعات: {DB_PATH}"
        )


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setLayoutDirection(Qt.RightToLeft)
    window = Omdeyar()
    window.show()
    sys.exit(app.exec())
