import sys
import os
import socket
import threading
import time
import json
import subprocess
import ipaddress
from io import BytesIO
from calculations import rial, total_amount, line_amount, convert_quantity, unit_price_for_conversion, weighted_average_cost
import sqlite3
import smtplib
import shutil
import tempfile
from pathlib import Path
from datetime import datetime, timedelta
from email.message import EmailMessage
from decimal import Decimal

from PySide6.QtCore import Qt, QTimer, QSettings, QLocale, QEvent
from PySide6.QtGui import QIcon, QValidator, QPixmap
from PySide6.QtPrintSupport import QPrinter, QPrintDialog
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QTabWidget, QTableWidget, QTableWidgetItem, QDialog,
    QFormLayout, QLineEdit, QComboBox, QDoubleSpinBox, QMessageBox,
    QHeaderView, QSpinBox, QGroupBox, QCheckBox, QFileDialog, QCompleter, QStyle
)

APP_DIR = Path.home() / "Documents" / "Omdeyar"
APP_DIR.mkdir(parents=True, exist_ok=True)
DEFAULT_DB_PATH = APP_DIR / "omdeyar.db"
_requested_db_path = Path(os.environ.get("HESABDAR_DB_PATH", DEFAULT_DB_PATH)).expanduser()
DB_PATH = _requested_db_path if _requested_db_path.exists() or not DEFAULT_DB_PATH.exists() else DEFAULT_DB_PATH
BACKUP_DIR = APP_DIR / "Backups"
BACKUP_DIR.mkdir(parents=True, exist_ok=True)
os.environ["HESABDAR_DB_PATH"] = str(DB_PATH)
SETTINGS = QSettings("Omdeyar", "OmdeyarDesktop")


def money(value):
    return f"{rial(value):,}"


class GroupedDoubleSpinBox(QDoubleSpinBox):
    """Numeric input with live thousands separators and trimmed fractional zeros."""
    def textFromValue(self, value):
        decimals = self.decimals()
        if decimals == 0:
            return f"{int(rial(value)):,}"
        rendered = f"{value:,.{decimals}f}"
        if "." in rendered:
            rendered = rendered.rstrip("0").rstrip(".")
        return rendered

    def valueFromText(self, text):
        cleaned = text.replace(",", "").replace("٬", "").strip()
        try:
            return float(cleaned or 0)
        except ValueError:
            return 0.0

    def validate(self, text, pos):
        cleaned = text.replace(",", "").replace("٬", "")
        if cleaned in ("", "-", ".", "-."):
            return (QValidator.Intermediate, text, pos)
        comma_count = text[:pos].count(",") + text[:pos].count("٬")
        state, _, _ = super().validate(cleaned, max(0, pos - comma_count))
        return (state, text, pos)

    def fixup(self, text):
        self.lineEdit().setText(self.textFromValue(self.value()))


def configure_money_spin(widget, decimals=0):
    widget.setRange(0, 999_999_999_999_999)
    widget.setLocale(QLocale(QLocale.English, QLocale.UnitedStates))
    widget.setDecimals(decimals)
    widget.setGroupSeparatorShown(False)
    widget.setSpecialValueText("")
    widget.setValue(0)


def quantity_text(value, precision=4):
    try:
        number = Decimal(str(value))
    except Exception:
        return str(value)
    rendered = f"{number:,.{precision}f}"
    return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered


def setup_searchable_combo(combo):
    combo.setEditable(True)
    combo.setInsertPolicy(QComboBox.NoInsert)
    combo.setMaxVisibleItems(12)
    combo.setCurrentIndex(-1)
    combo.lineEdit().clear()
    combo.lineEdit().setPlaceholderText("نام کالا را تایپ کنید تا پیشنهادها نمایش داده شود")
    completer = QCompleter(combo.model(), combo)
    completer.setCompletionMode(QCompleter.PopupCompletion)
    completer.setFilterMode(Qt.MatchContains)
    completer.setCaseSensitivity(Qt.CaseInsensitive)
    combo.setCompleter(completer)


def automatic_unit_factor(base_unit, alternate_unit):
    """Return how many alternate units make one base unit."""
    def normalize(value):
        value = (value or "").strip().replace("ي", "ی").replace("ك", "ک")
        return {"کیلو": "کیلوگرم", "كيلو": "کیلوگرم"}.get(value, value)
    base, alt = normalize(base_unit), normalize(alternate_unit)
    pairs = {
        ("کیلوگرم", "گرم"): 1000.0,
        ("گرم", "کیلوگرم"): 0.001,
        ("تن", "کیلوگرم"): 1000.0,
        ("کیلوگرم", "تن"): 0.001,
        ("تن", "گرم"): 1000000.0,
        ("گرم", "تن"): 0.000001,
    }
    return pairs.get((base, alt))


class Database:
    def __init__(self, path=DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists() and self.path.stat().st_size:
            self.create_pre_migration_snapshot()
        self.conn = sqlite3.connect(self.path)
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.setup()

    def create_pre_migration_snapshot(self):
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        target = BACKUP_DIR / f"pre-start-{stamp}.db"
        source = sqlite3.connect(str(self.path))
        try:
            integrity = source.execute("PRAGMA integrity_check").fetchone()
            if not integrity or integrity[0] != "ok":
                raise RuntimeError(f"پایگاه داده اصلی سالم نیست؛ برای جلوگیری از آسیب، برنامه آن را تغییر نداد. مسیر: {self.path}")
            destination = sqlite3.connect(str(target))
            try:
                source.backup(destination)
                check = destination.execute("PRAGMA integrity_check").fetchone()
                if not check or check[0] != "ok":
                    raise RuntimeError("تهیه نسخه پشتیبان پیش از اجرا تأیید نشد.")
            finally:
                destination.close()
        finally:
            source.close()
        snapshots = sorted(BACKUP_DIR.glob("pre-start-*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in snapshots[20:]:
            try:
                old.unlink()
            except OSError:
                pass

    def setup(self):
        self.conn.executescript("""
        CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,unit TEXT NOT NULL DEFAULT 'عدد',buy_price REAL NOT NULL DEFAULT 0,sell_price REAL NOT NULL DEFAULT 0,stock REAL NOT NULL DEFAULT 0,wholesale_price REAL NOT NULL DEFAULT 0,alt_unit TEXT NOT NULL DEFAULT '',alt_factor REAL NOT NULL DEFAULT 1,barcode TEXT NOT NULL DEFAULT '',is_active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS customers(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,phone TEXT DEFAULT '',balance REAL NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS suppliers(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,phone TEXT DEFAULT '',balance REAL NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS purchases(id INTEGER PRIMARY KEY AUTOINCREMENT,supplier_id INTEGER,total REAL NOT NULL,paid REAL NOT NULL,created_at TEXT NOT NULL,FOREIGN KEY(supplier_id) REFERENCES suppliers(id));
        CREATE TABLE IF NOT EXISTS purchase_items(id INTEGER PRIMARY KEY AUTOINCREMENT,purchase_id INTEGER NOT NULL,product_id INTEGER NOT NULL,quantity REAL NOT NULL,unit_cost REAL NOT NULL,conversion_factor REAL NOT NULL DEFAULT 1,display_unit TEXT NOT NULL DEFAULT '',FOREIGN KEY(purchase_id) REFERENCES purchases(id),FOREIGN KEY(product_id) REFERENCES products(id));
        CREATE TABLE IF NOT EXISTS sales(id INTEGER PRIMARY KEY AUTOINCREMENT,customer_id INTEGER,total REAL NOT NULL,paid REAL NOT NULL,created_at TEXT NOT NULL,FOREIGN KEY(customer_id) REFERENCES customers(id));
        CREATE TABLE IF NOT EXISTS sale_items(id INTEGER PRIMARY KEY AUTOINCREMENT,sale_id INTEGER NOT NULL,product_id INTEGER NOT NULL,quantity REAL NOT NULL,unit_price REAL NOT NULL,conversion_factor REAL NOT NULL DEFAULT 1,display_unit TEXT NOT NULL DEFAULT '',price_level TEXT NOT NULL DEFAULT 'retail',FOREIGN KEY(sale_id) REFERENCES sales(id),FOREIGN KEY(product_id) REFERENCES products(id));
        CREATE TABLE IF NOT EXISTS account_transactions(id INTEGER PRIMARY KEY AUTOINCREMENT,entity_type TEXT NOT NULL,entity_id INTEGER NOT NULL,transaction_type TEXT NOT NULL,amount REAL NOT NULL,description TEXT DEFAULT '',reference_id INTEGER,created_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS idx_account_transactions_entity ON account_transactions(entity_type,entity_id,created_at);
        CREATE TABLE IF NOT EXISTS app_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        """)
        # افزودن ستون‌ها به دیتابیس‌های نصب‌شده قبلی بدون حذف اطلاعات
        migrations = {
            "products": [("wholesale_price", "REAL NOT NULL DEFAULT 0"), ("alt_unit", "TEXT NOT NULL DEFAULT ''"), ("alt_factor", "REAL NOT NULL DEFAULT 1"), ("barcode", "TEXT NOT NULL DEFAULT ''"), ("is_active", "INTEGER NOT NULL DEFAULT 1"), ("product_type", "TEXT NOT NULL DEFAULT 'legacy'"), ("pack_unit", "TEXT NOT NULL DEFAULT 'بسته'"), ("units_per_pack", "REAL NOT NULL DEFAULT 0"), ("packs_per_carton", "REAL NOT NULL DEFAULT 0")],
            "purchase_items": [("conversion_factor", "REAL NOT NULL DEFAULT 1"), ("display_unit", "TEXT NOT NULL DEFAULT ''")],
            "sale_items": [("conversion_factor", "REAL NOT NULL DEFAULT 1"), ("display_unit", "TEXT NOT NULL DEFAULT ''"), ("price_level", "TEXT NOT NULL DEFAULT 'retail'")]
        }
        for table, columns in migrations.items():
            existing = {row[1] for row in self.conn.execute(f"PRAGMA table_info({table})")}
            for column, definition in columns:
                if column not in existing:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        self.conn.execute("UPDATE products SET wholesale_price=sell_price WHERE wholesale_price=0")
        # ضریب جدید یعنی تعداد واحد دوم در یک واحد پایه؛ تبدیل داده‌های نسخه قبلی.
        unit_factor_migration = self.conn.execute(
            "SELECT value FROM app_meta WHERE key='unit_factor_direction_v2'"
        ).fetchone()
        if not unit_factor_migration:
            self.conn.execute(
                "UPDATE products SET alt_factor=1.0/alt_factor WHERE alt_unit<>'' AND alt_factor>0"
            )
            self.conn.execute(
                "INSERT INTO app_meta(key,value) VALUES('unit_factor_direction_v2','done')"
            )
        # نسخه قبلی مبالغ را به تومان ذخیره می‌کرد؛ یک‌بار به ریال تبدیل می‌کنیم.
        migrated = self.conn.execute("SELECT value FROM app_meta WHERE key='currency_rial_migration_v1'").fetchone()
        if not migrated:
            self.conn.execute("UPDATE products SET buy_price=buy_price*10, sell_price=sell_price*10, wholesale_price=wholesale_price*10")
            self.conn.execute("UPDATE customers SET balance=balance*10")
            self.conn.execute("UPDATE suppliers SET balance=balance*10")
            self.conn.execute("UPDATE sales SET total=total*10, paid=paid*10")
            self.conn.execute("UPDATE sale_items SET unit_price=unit_price*10")
            self.conn.execute("INSERT INTO app_meta(key,value) VALUES('currency_rial_migration_v1','done')")
        # مانده‌های قدیمی را به‌عنوان مانده افتتاحیه وارد دفتر گردش می‌کنیم.
        opening = self.conn.execute("SELECT value FROM app_meta WHERE key='account_opening_ledger_v1'").fetchone()
        if not opening:
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            for entity_type, table in (("customer", "customers"), ("supplier", "suppliers")):
                for entity_id, balance in self.conn.execute(f"SELECT id,balance FROM {table} WHERE balance>0").fetchall():
                    self.conn.execute(
                        "INSERT INTO account_transactions(entity_type,entity_id,transaction_type,amount,description,created_at) VALUES(?,?,?,?,?,?)",
                        (entity_type, entity_id, "opening", balance, "مانده افتتاحیه هنگام ارتقای نرم‌افزار", now)
                    )
            self.conn.execute("INSERT INTO app_meta(key,value) VALUES('account_opening_ledger_v1','done')")
        self.conn.commit()

    def rows(self, sql, args=()):
        return self.conn.execute(sql, args).fetchall()


class EntryDialog(QDialog):
    def __init__(self, title, fields, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(380)
        self.values = {}
        layout = QVBoxLayout(self)
        form = QFormLayout()
        for key, label, kind in fields:
            if kind in ("number", "money"):
                widget = GroupedDoubleSpinBox()
                configure_money_spin(widget, 4 if kind == "number" else 0)
            elif kind in ("unit", "unit_optional", "product_type", "package_unit"):
                widget = QComboBox()
                if kind == "unit_optional":
                    widget.addItem("")
                elif kind == "product_type":
                    widget.addItems(["عددی", "وزنی", "حجمی", "طولی", "سایر"])
                elif kind == "package_unit":
                    widget.addItems(["بسته", "جعبه", "قوطی", "شانه", "کیسه", "بطری", "حلقه"])
                else:
                    widget.addItems(["عدد", "کیلوگرم", "گرم", "تن", "لیتر", "میلی‌لیتر", "متر", "بسته", "کارتن", "جفت"])
                widget.setEditable(kind in ("unit", "unit_optional"))
            else:
                widget = QLineEdit()
            self.values[key] = widget
            widget.installEventFilter(self)
            if isinstance(widget, QComboBox) and widget.isEditable():
                widget.lineEdit().installEventFilter(self)
            elif isinstance(widget, QDoubleSpinBox):
                widget.lineEdit().installEventFilter(self)
            form.addRow(label, widget)
        if "product_type" in self.values and "unit" in self.values:
            defaults = {"عددی": "عدد", "وزنی": "کیلوگرم", "حجمی": "لیتر", "طولی": "متر", "سایر": "عدد"}
            self.values["product_type"].currentTextChanged.connect(
                lambda value: self.values["unit"].setCurrentText(defaults.get(value, "عدد"))
            )
        layout.addLayout(form)
        if "unit" in self.values and "alt_unit" in self.values and "alt_factor" in self.values:
            def update_automatic_factor(*_):
                factor = automatic_unit_factor(
                    self.values["unit"].currentText(),
                    self.values["alt_unit"].currentText()
                )
                if factor is not None:
                    self.values["alt_factor"].setValue(factor)
            self.values["unit"].currentTextChanged.connect(update_automatic_factor)
            self.values["alt_unit"].currentTextChanged.connect(update_automatic_factor)
            update_automatic_factor()
        buttons = QHBoxLayout()
        save, cancel = QPushButton("ذخیره"), QPushButton("انصراف")
        save.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(save)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if isinstance(watched, QComboBox) and watched.view().isVisible():
                return False
            self.focusNextChild()
            return True
        return super().eventFilter(watched, event)

    def data(self):
        return {
            k: (w.value() if isinstance(w, QDoubleSpinBox)
                else w.currentText().strip() if isinstance(w, QComboBox)
                else w.text().strip())
            for k, w in self.values.items()
        }


class Omdeyar(QMainWindow):
    def __init__(self):
        super().__init__()
        self.db = Database(DB_PATH)
        self.settings = SETTINGS
        self.setWindowTitle("Hesab.Dar | مدیریت فروشگاه")
        self.resize(1280, 820)
        self.setMinimumSize(980, 680)
        icon_path = Path(__file__).with_name("omdeyar.ico")
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.setLayoutDirection(Qt.RightToLeft)
        self.setStyleSheet("""
            QWidget { font-family: Tahoma; font-size: 9pt; color: #24352c; }
            QMainWindow, QWidget { background: #f4f7f5; }
            QTabWidget::pane { border: 1px solid #dce6df; background: #ffffff; border-radius: 10px; top: -1px; }
            QTabBar::tab { background: #e9efeb; color: #456052; padding: 10px 17px; margin: 3px 2px; border-radius: 7px; min-width: 82px; min-height: 25px; }
            QTabBar::tab:selected { background: #155d3d; color: #ffffff; font-weight: bold; }
            QTabBar::tab:hover:!selected { background: #dce9e1; color: #174b33; }
            QPushButton { background: #176b45; color: white; border: 0; padding: 7px 12px; border-radius: 7px; font-weight: 600; min-height: 25px; }
            QPushButton:hover { background: #105437; }
            QPushButton:pressed { background: #0c422c; }
            QPushButton:disabled { background: #c3cec7; color: #f5f7f5; }
            QLineEdit, QDoubleSpinBox, QSpinBox, QComboBox { background: #ffffff; padding: 6px 9px; border: 1px solid #cbd8d0; border-radius: 7px; min-height: 25px; selection-background-color: #176b45; }
            QLineEdit:focus, QDoubleSpinBox:focus, QSpinBox:focus, QComboBox:focus { border: 1px solid #25865b; }
            QTableWidget { background: white; alternate-background-color: #f7faf8; gridline-color: #edf1ee; border: 1px solid #dce5df; border-radius: 8px; selection-background-color: #dceee3; selection-color: #173c2a; }
            QHeaderView::section { background: #edf3ef; color: #355342; padding: 8px 6px; border: 0; font-weight: bold; }
            QTableWidget::item { padding: 5px; }
            QGroupBox { background: white; border: 1px solid #dce5df; border-radius: 9px; margin-top: 10px; padding: 10px; font-weight: bold; }
            QGroupBox::title { subcontrol-origin: margin; right: 12px; padding: 0 6px; }
            QGroupBox#metricCard { background: #ffffff; border: 1px solid #e0e9e3; border-radius: 12px; padding: 14px; }
            QGroupBox#welcomeCard { background: #eaf3ed; border: 1px solid #d9e8dd; border-radius: 12px; padding: 14px; }
            QLabel#metricTitle { color: #6a7e72; font-size: 9pt; font-weight: normal; }
            QLabel#metricValue { color: #155d3d; font-size: 19pt; font-weight: bold; }
            QLabel#pageHeading { color: #174f36; font-size: 18pt; font-weight: bold; padding: 10px 8px; }
            QCheckBox { spacing: 6px; }
            QToolTip { background: #263c30; color: white; border: 0; padding: 6px; }
        """)
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.build_dashboard()
        self.build_products()
        self.build_customers()
        self.build_suppliers()
        self.build_accounts()
        self.build_purchases()
        self.build_sales()
        self.build_settings()
        self.build_help()
        self.refresh_all()
        self.backup_timer = QTimer(self)
        self.backup_timer.timeout.connect(self.check_scheduled_backup)
        self.backup_timer.start(60_000)
        self.check_scheduled_backup()

    def show_mobile_pairing(self):
        """Start the read-only API and create a QR code for the private Tailscale network."""
        try:
            import mobile_api
            import uvicorn

            # Tailscale must be installed, signed in, and connected on this PC.
            candidates = [shutil.which("tailscale")]
            candidates.extend([
                "C:/Program Files/Tailscale/tailscale.exe",
                "C:/Program Files (x86)/Tailscale/tailscale.exe",
            ])
            cli = next((Path(p) for p in candidates if p and Path(p).is_file()), None)
            if cli is None:
                raise RuntimeError(
                    "روی رایانه Tailscale پیدا نشد. ابتدا برنامه Tailscale را نصب و با همان حسابی "
                    "که روی گوشی استفاده می‌کنید وارد شوید؛ سپس دوباره QR را بسازید."
                )

            result = subprocess.run(
                [str(cli), "ip", "-4"],
                capture_output=True, text=True, timeout=12, check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            tailnet = ipaddress.ip_network("100.64.0.0/10")
            tailscale_ip = None
            for line in result.stdout.splitlines():
                candidate = line.strip()
                try:
                    parsed = ipaddress.ip_address(candidate)
                    if parsed.version == 4 and parsed in tailnet:
                        tailscale_ip = str(parsed)
                        break
                except ValueError:
                    continue
            if not tailscale_ip:
                raise RuntimeError(
                    "اتصال Tailscale فعال نیست یا آدرس خصوصی رایانه دریافت نشد. "
                    "Tailscale را باز کنید، وارد حساب شوید و وضعیت Connected را بررسی کنید."
                )

            # Start the read-only API only after a valid private tailnet address is available.
            probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                already_running = probe.connect_ex(("127.0.0.1", MOBILE_API_PORT)) == 0
            finally:
                probe.close()
            if not already_running:
                config = uvicorn.Config(mobile_api.app, host="0.0.0.0", port=MOBILE_API_PORT, log_level="warning")
                self.mobile_api_server = uvicorn.Server(config)
                self.mobile_api_thread = threading.Thread(target=self.mobile_api_server.run, daemon=True)
                self.mobile_api_thread.start()
                for _ in range(40):
                    if self.mobile_api_server.started:
                        break
                    time.sleep(0.1)
                if not self.mobile_api_server.started:
                    raise RuntimeError(f"سرویس ارتباطی روی پورت {MOBILE_API_PORT} راه‌اندازی نشد.")

            payload = {
                "type": "hesabdar_pair",
                "version": 2,
                "network": "tailscale",
                "url": f"http://{tailscale_ip}:{MOBILE_API_PORT}",
                "token": mobile_api.TOKEN,
            }
            import qrcode
            qr_image = qrcode.make(json.dumps(payload, ensure_ascii=False))
            buffer = BytesIO()
            qr_image.save(buffer, format="PNG")
            pixmap = QPixmap()
            if not pixmap.loadFromData(buffer.getvalue(), "PNG"):
                raise RuntimeError("ساخت تصویر QR Code ناموفق بود.")

            dialog = QDialog(self)
            dialog.setWindowTitle("اتصال اینترنتی گوشی به Hesab.Dar")
            dialog.setMinimumWidth(410)
            box = QVBoxLayout(dialog)
            heading = QLabel("این کد را با برنامه اندروید اسکن کنید")
            heading.setAlignment(Qt.AlignCenter)
            heading.setStyleSheet("font-size: 11pt; font-weight: bold;")
            box.addWidget(heading)
            qr_label = QLabel()
            qr_label.setAlignment(Qt.AlignCenter)
            qr_label.setPixmap(pixmap.scaled(280, 280, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            box.addWidget(qr_label)
            address = QLabel(f"آدرس خصوصی Tailscale رایانه: {tailscale_ip}:{MOBILE_API_PORT}")
            address.setAlignment(Qt.AlignCenter)
            box.addWidget(address)
            note = QLabel(
                "پیش از اسکن، Tailscale باید روی گوشی نصب و با همان حساب وارد شده و Connected باشد. "
                "رایانه نیز باید روشن، برنامه Hesab.Dar باز و به اینترنت متصل باشد. "
                "ارتباط از تونل رمزگذاری‌شده خصوصی Tailscale عبور می‌کند؛ پورت‌های 8765 و 8766 را روی مودم "
                "یا اینترنت عمومی باز نکنید. اطلاعات نسخه اندروید فقط خواندنی است."
            )
            note.setWordWrap(True)
            note.setStyleSheet("color:#65786b; padding:8px;")
            box.addWidget(note)
            close_button = QPushButton("بستن")
            close_button.clicked.connect(dialog.accept)
            box.addWidget(close_button)
            dialog.exec()
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or exc.stdout or "").strip()
            QMessageBox.warning(
                self, "Tailscale متصل نیست",
                "فرمان Tailscale اجرا شد اما آدرس شبکه خصوصی در دسترس نیست. "
                "برنامه را باز کنید، وارد حساب شوید و اتصال را فعال کنید.\n" + detail
            )
        except Exception as exc:
            QMessageBox.critical(self, "خطا در اتصال گوشی", f"نمایش کد اتصال انجام نشد: {exc}")

    def page(self, title):
        page = QWidget()
        layout = QVBoxLayout(page)
        heading = QLabel(title)
        heading.setObjectName("pageHeading")
        layout.addWidget(heading)
        tab_icons = {
            "داشبورد": QStyle.SP_ComputerIcon,
            "کالاها و انبار": QStyle.SP_DirIcon,
            "مشتریان": QStyle.SP_FileDialogInfoView,
            "تأمین‌کنندگان": QStyle.SP_DriveNetIcon,
            "دریافت و پرداخت": QStyle.SP_DialogApplyButton,
            "فروش و فاکتورها": QStyle.SP_FileIcon,
            "تنظیمات": QStyle.SP_FileDialogDetailedView,
            "راهنما": QStyle.SP_DialogHelpButton,
        }
        icon = self.style().standardIcon(tab_icons.get(title, QStyle.SP_FileIcon))
        self.tabs.addTab(page, icon, title)
        return page, layout

    def build_help(self):
        page, layout = self.page("راهنمای استفاده از Hesab.Dar")
        layout.setContentsMargins(14, 8, 14, 12)
        layout.setSpacing(5)

        sections = [
            ("شروع سریع", [
                ("۱. تعریف کالا", "از «کالاها و انبار» کالا را ثبت کنید. نوع کالا را عددی یا وزنی انتخاب کنید؛ واحد پایه، قیمت خرید، قیمت خرده و قیمت عمده را وارد کنید. موجودی اولیه فقط هنگام شروع کار ثبت می‌شود و موجودی‌های بعدی از طریق خرید افزایش می‌یابد."),
                ("۲. ثبت خرید", "در «ثبت خرید»، تأمین‌کننده و کالا را انتخاب کنید، واحد و مقدار خرید را وارد کنید و قیمت واحد را کنترل کنید. چند قلم را به سبد اضافه کنید؛ سپس مبلغ پرداختی را وارد و خرید را ثبت کنید. موجودی پس از ثبت موفق افزایش پیدا می‌کند."),
                ("۳. صدور فاکتور فروش", "در «صدور فاکتور»، کالا، نوع قیمت، واحد فروش و مقدار را انتخاب کنید. قیمت واحد و جمع هر قلم را بررسی و کالاها را به فاکتور اضافه کنید. در پایان مبلغ دریافتی را وارد و فاکتور را ثبت کنید. برای مشاهده یا چاپ، به «تاریخچه فروش» بروید.")
            ]),
            ("مدیریت حساب و موجودی", [
                ("۴. مشتری و تأمین‌کننده", "اطلاعات طرف‌حساب‌ها را ثبت کنید. فروش یا خرید نسیه، مانده حساب را به‌روزرسانی می‌کند. دریافت از مشتری و پرداخت به تأمین‌کننده را فقط از بخش «دریافت و پرداخت» ثبت کنید."),
                ("۵. واحدها و بسته‌بندی", "موجودی همیشه با واحد پایه نگهداری می‌شود. برای کالای وزنی، مثلاً ۵۰۰ گرم با ضریب ۰٫۰۰۱ برابر ۰٫۵ کیلوگرم است. تعداد واحد در بسته و تعداد بسته در کارتن را فقط در صورت نیاز تعریف کنید؛ ضریب بسته و کارتن را برنامه از همین دو مقدار محاسبه می‌کند."),
                ("۶. اصلاح کالا", "برای تغییر مشخصات، کالا را انتخاب و «ویرایش کالای انتخاب‌شده» را بزنید. حذف کالا به‌صورت غیرفعال‌سازی است تا سوابق قبلی از بین نرود؛ از گزینه نمایش کالاهای حذف‌شده برای بازیابی استفاده کنید.")
            ]),
            ("تنظیمات و نکات مهم", [
                ("۷. پشتیبان‌گیری", "اطلاعات Hesab.Dar برای حفظ سازگاری نصب‌های قبلی، فعلاً در پوشه Documents/Omdeyar ذخیره می‌شود. از تنظیمات می‌توانید نسخه پشتیبان را روی رایانه ذخیره یا ارسال ایمیلی را فعال کنید. پشتیبان زمان‌بندی‌شده فقط هنگام باز بودن برنامه اجرا می‌شود. فایل پشتیبان را در محل دیگری هم نگه دارید."),
                ("میانبرهای صفحه‌کلید", "با Tab به فیلد بعدی و با Shift + Tab به فیلد قبلی بروید. در فرم‌های ثبت، Enter نیز به فیلد بعدی می‌رود. برای انتخاب گزینه‌های فهرست باز از کلیدهای جهت‌دار استفاده کنید."),
                ("محدودیت نسخه", "Hesab.Dar ابزار مدیریت فروش، خرید، موجودی و مانده حساب است؛ هنوز جایگزین کامل نرم‌افزار حسابداری رسمی، دفتر صندوق و بانک یا سامانه مالیاتی نیست. پیش از استفاده واقعی، صحت اطلاعات و نسخه‌های پشتیبان را کنترل کنید.")
            ])
        ]

        for group_title, entries in sections:
            group = QGroupBox(group_title)
            group_layout = QVBoxLayout(group)
            group_layout.setContentsMargins(10, 8, 10, 8)
            group_layout.setSpacing(5)
            for title_text, body in entries:
                title = QLabel(title_text)
                title.setStyleSheet("font-size: 10pt; font-weight: bold; color: #176b45; padding: 3px 2px 0;")
                description = QLabel(body)
                description.setWordWrap(True)
                description.setTextInteractionFlags(Qt.TextSelectableByMouse)
                description.setStyleSheet("background: white; border: 1px solid #e1e9e4; border-radius: 6px; padding: 7px 9px; color: #405348;")
                group_layout.addWidget(title)
                group_layout.addWidget(description)
            layout.addWidget(group)
        layout.addStretch()

    def build_dashboard(self):
        page, layout = self.page("داشبورد")

        welcome = QGroupBox()
        welcome.setObjectName("welcomeCard")
        welcome_layout = QVBoxLayout(welcome)
        welcome_title = QLabel("مرکز کنترل فروشگاه")
        welcome_title.setStyleSheet("font-size: 16pt; font-weight: bold; color: #174f36;")
        welcome_subtitle = QLabel("نمای کلی موجودی، مشتریان و عملکرد فروش روز جاری")
        welcome_subtitle.setStyleSheet("font-size: 9pt; color: #60766a;")
        welcome_layout.addWidget(welcome_title)
        welcome_layout.addWidget(welcome_subtitle)
        layout.addWidget(welcome)

        metrics = QHBoxLayout()
        metrics.setSpacing(12)
        def add_metric(title, key):
            card = QGroupBox()
            card.setObjectName("metricCard")
            card_layout = QVBoxLayout(card)
            caption = QLabel(title)
            caption.setObjectName("metricTitle")
            value = QLabel("—")
            value.setObjectName("metricValue")
            card_layout.addWidget(caption)
            card_layout.addWidget(value)
            metrics.addWidget(card)
            setattr(self, key, value)

        add_metric("کالاهای فعال", "dashboard_products_value")
        add_metric("تعداد مشتریان", "dashboard_customers_value")
        add_metric("فروش امروز (ریال)", "dashboard_sales_value")
        layout.addLayout(metrics)

        storage_card = QGroupBox("وضعیت ذخیره‌سازی")
        storage_layout = QVBoxLayout(storage_card)
        self.storage_hint = QLabel(f"اطلاعات به‌صورت محلی روی همین رایانه ذخیره می‌شود  •  {DB_PATH}")
        self.storage_hint.setToolTip(str(DB_PATH))
        self.storage_hint.setStyleSheet("font-size: 8pt; color: #718477; padding: 4px;")
        self.storage_hint.setWordWrap(True)
        storage_layout.addWidget(self.storage_hint)
        layout.addWidget(storage_card)
        layout.addStretch()

    def build_products(self):
        page, layout = self.page("کالاها و انبار")
        self.inventory_tabs = QTabWidget(); layout.addWidget(self.inventory_tabs)
        products_page = QWidget(); products_layout = QVBoxLayout(products_page)
        self.inventory_tabs.addTab(products_page, self.style().standardIcon(QStyle.SP_DirIcon), "کالاها و موجودی")
        bar = QHBoxLayout()
        add, refresh = QPushButton("＋ افزودن کالا"), QPushButton("به‌روزرسانی")
        add.setIcon(self.style().standardIcon(QStyle.SP_FileDialogNewFolder))
        refresh.setIcon(self.style().standardIcon(QStyle.SP_BrowserReload))
        add.clicked.connect(self.add_product)
        refresh.clicked.connect(self.refresh_products)
        edit, delete = QPushButton("ویرایش کالای انتخاب‌شده"), QPushButton("حذف / بازیابی کالا")
        edit.setIcon(self.style().standardIcon(QStyle.SP_FileDialogDetailedView))
        delete.setIcon(self.style().standardIcon(QStyle.SP_TrashIcon))
        edit.clicked.connect(self.edit_product); delete.clicked.connect(self.delete_product)
        bar.addWidget(add); bar.addWidget(refresh); bar.addWidget(edit); bar.addWidget(delete); bar.addStretch()
        products_layout.addLayout(bar)
        self.show_deleted_products = QCheckBox("نمایش کالاهای حذف‌شده")
        self.show_deleted_products.setChecked(False)
        self.show_deleted_products.stateChanged.connect(lambda *_: self.refresh_products())
        bar.addWidget(self.show_deleted_products)
        self.products_table = QTableWidget(0, 8)
        self.products_table.setHorizontalHeaderLabels(["کد", "نام کالا", "بارکد", "واحد پایه", "قیمت خرید", "خرده / عمده", "موجودی", "وضعیت"])
        self.prepare_table(self.products_table)
        products_layout.addWidget(self.products_table)

    def build_customers(self):
        page, layout = self.page("مشتریان")
        bar = QHBoxLayout()
        add = QPushButton("＋ افزودن مشتری")
        add.clicked.connect(self.add_customer)
        bar.addWidget(add); bar.addStretch()
        layout.addLayout(bar)
        self.customers_table = QTableWidget(0, 4)
        self.customers_table.setHorizontalHeaderLabels(["کد", "نام مشتری", "تلفن", "مانده حساب"])
        self.prepare_table(self.customers_table)
        layout.addWidget(self.customers_table)

    def build_suppliers(self):
        page, layout = self.page("تأمین‌کنندگان")
        bar = QHBoxLayout()
        add = QPushButton("＋ افزودن تأمین‌کننده")
        add.clicked.connect(self.add_supplier)
        bar.addWidget(add); bar.addStretch()
        layout.addLayout(bar)
        self.suppliers_table = QTableWidget(0, 4)
        self.suppliers_table.setHorizontalHeaderLabels(["کد", "نام تأمین‌کننده", "تلفن", "مانده حساب"])
        self.prepare_table(self.suppliers_table)
        layout.addWidget(self.suppliers_table)

    def build_accounts(self):
        page, layout = self.page("دریافت و پرداخت")
        form = QFormLayout()
        self.account_entity_type = QComboBox()
        self.account_entity_type.addItem("مشتری | دریافت وجه", "customer")
        self.account_entity_type.addItem("تأمین‌کننده | پرداخت وجه", "supplier")
        self.account_entity = QComboBox()
        self.account_amount = GroupedDoubleSpinBox()
        configure_money_spin(self.account_amount, 0)
        self.account_description = QLineEdit()
        self.account_description.setPlaceholderText("شرح اختیاری؛ مثلاً تسویه بخشی از بدهی")
        form.addRow("نوع حساب:", self.account_entity_type)
        form.addRow("طرف حساب:", self.account_entity)
        form.addRow("مبلغ (ریال):", self.account_amount)
        form.addRow("شرح:", self.account_description)
        layout.addLayout(form)
        save = QPushButton("ثبت دریافت / پرداخت")
        save.clicked.connect(self.record_account_payment)
        layout.addWidget(save)
        self.accounts_balance_label = QLabel()
        self.accounts_balance_label.setStyleSheet("font-weight:bold; padding:8px;")
        layout.addWidget(self.accounts_balance_label)
        self.account_history = QTableWidget(0, 5)
        self.account_history.setHorizontalHeaderLabels(["تاریخ", "نوع تراکنش", "شرح", "افزایش / کاهش", "مانده پس از تراکنش"])
        self.prepare_table(self.account_history)
        layout.addWidget(self.account_history)
        self.account_entity_type.currentIndexChanged.connect(self.refresh_account_entities)
        self.account_entity.currentIndexChanged.connect(self.refresh_account_history)
        self.refresh_account_entities()

    def build_purchases(self):
        page = QWidget(); layout = QVBoxLayout(page)
        self.inventory_tabs.addTab(page, self.style().standardIcon(QStyle.SP_FileDialogNewFolder), "ثبت خرید / ورود موجودی")
        form = QFormLayout()
        self.purchase_supplier = QComboBox()
        self.purchase_product = QComboBox()
        setup_searchable_combo(self.purchase_product)
        self.purchase_product.lineEdit().returnPressed.connect(self.add_purchase_item)
        self.purchase_new_product = QPushButton("＋ کالای جدید")
        self.purchase_new_product.setIcon(self.style().standardIcon(QStyle.SP_FileDialogNewFolder))
        self.purchase_new_product.setToolTip("تعریف کالا بدون خروج از صفحه ثبت خرید")
        self.purchase_new_product.clicked.connect(self.add_product_from_purchase)
        self.purchase_quantity = GroupedDoubleSpinBox()
        self.purchase_quantity.setRange(0.001, 1_000_000)
        self.purchase_quantity.setDecimals(3)
        self.purchase_quantity.setValue(1)
        self.purchase_unit_combo = QComboBox()
        self.purchase_unit_cost = GroupedDoubleSpinBox()
        configure_money_spin(self.purchase_unit_cost, 0)
        self.purchase_total_label = QLabel("۰ ریال")
        self.purchase_total_label.setStyleSheet("font-size: 16pt; font-weight: bold; color: #168044; background: #e8f5eb; padding: 10px; border-radius: 7px;")
        self.purchase_paid = GroupedDoubleSpinBox()
        configure_money_spin(self.purchase_paid, 0)
        form.addRow("تأمین‌کننده (اختیاری برای خرید نقدی):", self.purchase_supplier)
        product_row = QHBoxLayout()
        product_row.addWidget(self.purchase_product, 1)
        product_row.addWidget(self.purchase_new_product)
        form.addRow("انتخاب کالا:", product_row)
        form.addRow("واحد خرید:", self.purchase_unit_combo)
        form.addRow("تعداد ورودی:", self.purchase_quantity)
        form.addRow("قیمت خرید هر واحد انتخابی (ریال):", self.purchase_unit_cost)
        layout.addLayout(form)

        bar = QHBoxLayout()
        add_item = QPushButton("افزودن کالا به خرید")
        add_item.setIcon(self.style().standardIcon(QStyle.SP_DialogApplyButton))
        remove_item = QPushButton("حذف قلم انتخاب‌شده")
        remove_item.setIcon(self.style().standardIcon(QStyle.SP_TrashIcon))
        add_item.clicked.connect(self.add_purchase_item)
        remove_item.clicked.connect(self.remove_purchase_item)
        bar.addWidget(add_item); bar.addWidget(remove_item); bar.addStretch()
        layout.addLayout(bar)
        self.purchase_cart = []
        self.purchase_cart_table = QTableWidget(0, 5)
        self.purchase_cart_table.setHorizontalHeaderLabels(["کد کالا", "نام کالا", "تعداد", "قیمت خرید واحد (ریال)", "جمع (ریال)"])
        self.prepare_table(self.purchase_cart_table)
        layout.addWidget(self.purchase_cart_table)
        form.addRow("جمع کل خرید:", self.purchase_total_label)
        form.addRow("مبلغ پرداخت‌شده (ریال):", self.purchase_paid)
        self.purchase_product.currentIndexChanged.connect(self.on_purchase_product_changed)
        self.purchase_unit_combo.currentIndexChanged.connect(self.on_purchase_unit_changed)
        self.purchase_quantity.valueChanged.connect(self.update_purchase_total)
        self.purchase_unit_cost.valueChanged.connect(self.update_purchase_total)
        self.purchase_supplier.currentIndexChanged.connect(self.update_purchase_total)
        buttons = QHBoxLayout()
        save = QPushButton("ثبت خرید و افزایش موجودی")
        save.setIcon(self.style().standardIcon(QStyle.SP_DialogSaveButton))
        save.clicked.connect(self.record_purchase)
        buttons.addWidget(save); buttons.addStretch()
        layout.addLayout(buttons)
        history_page = QWidget(); history_layout = QVBoxLayout(history_page)
        self.inventory_tabs.addTab(history_page, self.style().standardIcon(QStyle.SP_FileDialogDetailedView), "تاریخچه خرید")
        self.purchases_table = QTableWidget(0, 7)
        self.purchases_table.setHorizontalHeaderLabels(["شماره", "تأمین‌کننده", "مبلغ کل", "پرداختی", "مانده", "تاریخ و ساعت", "فاکتور"])
        self.prepare_table(self.purchases_table)
        history_layout.addWidget(self.purchases_table)

    def build_sales(self):
        page, layout = self.page("فروش و فاکتورها")
        self.sales_tabs = QTabWidget(); layout.addWidget(self.sales_tabs)
        entry_page = QWidget(); entry_layout = QVBoxLayout(entry_page); self.sales_tabs.addTab(entry_page, self.style().standardIcon(QStyle.SP_FileIcon), "صدور فاکتور")
        history_page = QWidget(); history_layout = QVBoxLayout(history_page); self.sales_tabs.addTab(history_page, self.style().standardIcon(QStyle.SP_FileDialogDetailedView), "تاریخچه فروش")
        entry_layout.setContentsMargins(8, 5, 8, 7)
        entry_layout.setSpacing(5)
        form = QFormLayout()
        form.setContentsMargins(6, 3, 6, 3)
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(3)
        self.sale_cart = []
        self.sale_product = QComboBox()
        setup_searchable_combo(self.sale_product)
        self.sale_product.lineEdit().returnPressed.connect(self.add_sale_item)
        self.sale_barcode_input = QLineEdit()
        self.sale_barcode_input.setPlaceholderText("اسکن بارکد کالا و فشردن خودکار Enter توسط بارکدخوان")
        self.sale_barcode_input.returnPressed.connect(self.handle_barcode_scan)
        self.sale_price_level = QComboBox()
        self.sale_price_level.addItem("قیمت خرده", "retail")
        self.sale_price_level.addItem("قیمت عمده", "wholesale")
        self.sale_unit_combo = QComboBox()
        self.sale_customer = QComboBox()
        self.sale_quantity = GroupedDoubleSpinBox()
        self.sale_quantity.setMaximum(1_000_000)
        self.sale_quantity.setMinimum(0.01)
        self.sale_quantity.setValue(1)
        self.sale_quantity.setDecimals(3)
        self.sale_unit_price = GroupedDoubleSpinBox()
        configure_money_spin(self.sale_unit_price, 0)
        self.sale_total_label = QLabel("۰ ریال")
        self.sale_total_label.setStyleSheet("font-size: 13pt; font-weight: bold; color: #168044; background: #e8f5eb; padding: 6px 8px; border-radius: 7px;")
        self.sale_paid = GroupedDoubleSpinBox()
        configure_money_spin(self.sale_paid, 0)
        form.addRow("اسکن بارکد:", self.sale_barcode_input)
        form.addRow("انتخاب کالا:", self.sale_product)
        form.addRow("نوع قیمت:", self.sale_price_level)
        form.addRow("واحد فروش:", self.sale_unit_combo)
        form.addRow("مشتری (برای فروش نسیه انتخاب شود):", self.sale_customer)
        form.addRow("تعداد:", self.sale_quantity)
        form.addRow("قیمت واحد انتخابی (ریال):", self.sale_unit_price)
        entry_layout.addLayout(form)

        cart_bar = QHBoxLayout()
        cart_bar.setContentsMargins(2, 0, 2, 0)
        cart_bar.setSpacing(5)
        add_item = QPushButton("افزودن کالا به فاکتور")
        add_item.setIcon(self.style().standardIcon(QStyle.SP_DialogApplyButton))
        remove_item = QPushButton("حذف قلم انتخاب‌شده")
        remove_item.setIcon(self.style().standardIcon(QStyle.SP_TrashIcon))
        add_item.clicked.connect(self.add_sale_item)
        remove_item.clicked.connect(self.remove_sale_item)
        for action_button in (add_item, remove_item):
            action_button.setMinimumHeight(27)
            action_button.setStyleSheet("padding: 4px 8px; font-size: 8pt;")
        cart_bar.addWidget(add_item); cart_bar.addWidget(remove_item); cart_bar.addStretch()
        entry_layout.addLayout(cart_bar)

        self.sale_cart_table = QTableWidget(0, 5)
        self.sale_cart_table.setHorizontalHeaderLabels(["کد کالا", "نام کالا", "تعداد", "قیمت واحد (ریال)", "جمع (ریال)"])
        self.prepare_table(self.sale_cart_table)
        self.sale_cart_table.setMinimumHeight(190)
        entry_layout.addWidget(self.sale_cart_table, 1)
        form.addRow("جمع کل فاکتور:", self.sale_total_label)
        form.addRow("مبلغ دریافت‌شده (ریال):", self.sale_paid)
        self.sale_total = 0
        self.sale_product.currentIndexChanged.connect(self.on_sale_product_changed)
        self.sale_unit_combo.currentIndexChanged.connect(self.on_sale_unit_changed)
        self.sale_price_level.currentIndexChanged.connect(self.on_sale_price_level_changed)
        self.sale_quantity.valueChanged.connect(self.update_sale_total)
        self.sale_unit_price.valueChanged.connect(self.update_sale_total)
        self.sale_customer.currentIndexChanged.connect(self.update_sale_total)

        buttons = QHBoxLayout()
        save = QPushButton("ثبت فروش و صدور فاکتور")
        save.setIcon(self.style().standardIcon(QStyle.SP_DialogSaveButton))
        save.clicked.connect(self.record_sale)
        buttons.addWidget(save); buttons.addStretch()
        entry_layout.addLayout(buttons)
        self.sales_table = QTableWidget(0, 7)
        self.sales_table.setHorizontalHeaderLabels(["شماره", "مشتری", "مبلغ کل", "دریافتی", "مانده", "تاریخ و ساعت", "فاکتور"])
        self.prepare_table(self.sales_table)
        self.sales_table.cellDoubleClicked.connect(lambda *_: self.print_selected_invoice())
        history_layout.addWidget(self.sales_table)
        hint = QLabel("برای چاپ فاکتور، روی دکمه چاپ همان ردیف بزنید یا ردیف را دوبار لمس کنید.")
        hint.setStyleSheet("color:#718477; padding:4px;")
        history_layout.addWidget(hint)

    def build_settings(self):
        page, layout = self.page("تنظیمات و پشتیبان‌گیری")
        group = QGroupBox("تنظیمات دستگاه و بارکدخوان")
        device_form = QFormLayout(group)
        self.barcode_enabled = QCheckBox("فعال‌سازی بارکدخوان در بخش فروش")
        self.barcode_enabled.setChecked(self.settings.value("barcode/enabled", "false") == "true")
        device_form.addRow(self.barcode_enabled)
        barcode_note = QLabel("بارکدخوان USB معمولی (حالت صفحه‌کلید / HID) پشتیبانی می‌شود. برای اسکن، نشانگر را در کادر «اسکن بارکد» بخش فروش قرار دهید. بارکد هر کالا را هنگام ثبت کالا وارد کنید.")
        barcode_note.setWordWrap(True)
        device_form.addRow(barcode_note)
        layout.addWidget(group)

        demo_group = QGroupBox("محیط آزمایشی عمده‌یار")
        demo_layout = QVBoxLayout(demo_group)
        if DEMO_MODE:
            demo_note = QLabel("این پنجره به پایگاه داده جداگانه آزمایشی متصل است. هیچ‌کدام از تغییرات اینجا روی اطلاعات واقعی فروشگاه اثر نمی‌گذارد.")
            demo_button = QPushButton("در حال استفاده از محیط آزمایشی")
            demo_button.setEnabled(False)
        else:
            demo_note = QLabel("با اجرای محیط آزمایشی، یک نسخه جداگانه از برنامه با ۲۰۰ کالای ساختگی، ۱۰۰ پخش‌کننده، ۵۰ مشتری، ۱۰۰ فاکتور خرید و ۱۰۰ فاکتور فروش باز می‌شود. داده‌های واقعی شما دست‌نخورده می‌ماند.")
            demo_button = QPushButton("اجرای محیط آزمایشی و مشاهده فاکتورها")
            demo_button.clicked.connect(self.launch_demo_mode)
        demo_note.setWordWrap(True)
        demo_layout.addWidget(demo_note)
        demo_layout.addWidget(demo_button)
        layout.addWidget(demo_group)

        mobile_group = QGroupBox("اتصال نسخه اندروید")
        mobile_layout = QVBoxLayout(mobile_group)
        mobile_note = QLabel("برای دریافت اطلاعات از طریق اینترنت، Tailscale را روی رایانه و گوشی نصب کنید و در هر دو با یک حساب وارد شوید. پس از Connected شدن هر دو دستگاه، QR را اسکن کنید. رایانه باید روشن، به اینترنت متصل و برنامه Hesab.Dar باز باشد. اطلاعات فقط از رایانه به گوشی ارسال می‌شود.")
        mobile_note.setWordWrap(True)
        mobile_layout.addWidget(mobile_note)
        pair_button = QPushButton("نمایش QR Code اتصال گوشی")
        pair_button.clicked.connect(self.show_mobile_pairing)
        mobile_layout.addWidget(pair_button)
        layout.addWidget(mobile_group)

        group = QGroupBox("ارسال خودکار نسخه پشتیبان به ایمیل")
        form = QFormLayout(group)
        self.store_name = QLineEdit(self.settings.value("store/name", "نام فروشگاه"))
        form.addRow("نام فروشگاه روی فاکتور:", self.store_name)
        self.backup_enabled = QCheckBox("فعال‌سازی پشتیبان‌گیری ایمیلی")
        self.backup_host = QLineEdit(self.settings.value("mail/host", "smtp.gmail.com"))
        self.backup_port = QSpinBox(); self.backup_port.setRange(1, 65535); self.backup_port.setValue(int(self.settings.value("mail/port", 465)))
        self.backup_sender = QLineEdit(self.settings.value("mail/sender", ""))
        self.backup_password = QLineEdit(self.settings.value("mail/password", "")); self.backup_password.setEchoMode(QLineEdit.Password)
        self.backup_receiver = QLineEdit(self.settings.value("mail/receiver", ""))
        self.backup_interval = QComboBox()
        self.backup_interval.addItem("هر روز", 1); self.backup_interval.addItem("هر ۳ روز", 3); self.backup_interval.addItem("هر هفته", 7); self.backup_interval.addItem("هر ماه", 30)
        current_interval = int(self.settings.value("mail/interval_days", 7))
        self.backup_interval.setCurrentIndex(max(0, self.backup_interval.findData(current_interval)))
        self.backup_enabled.setChecked(self.settings.value("mail/enabled", "false") == "true")
        form.addRow(self.backup_enabled)
        form.addRow("سرور SMTP:", self.backup_host)
        form.addRow("پورت امن:", self.backup_port)
        form.addRow("ایمیل فرستنده:", self.backup_sender)
        form.addRow("رمز برنامه ایمیل:", self.backup_password)
        form.addRow("ایمیل دریافت‌کننده:", self.backup_receiver)
        form.addRow("فاصله ارسال:", self.backup_interval)
        layout.addWidget(group)
        note = QLabel("برای Gmail باید «App Password» بسازی؛ رمز اصلی ایمیل را وارد نکن. برنامه به اینترنت نیاز دارد و نسخه پشتیبان شامل اطلاعات مشتریان و فروش است. تنظیمات ایمیل روی همین رایانه ذخیره می‌شود. پشتیبان‌گیری زمان‌بندی‌شده فقط وقتی برنامه باز است اجرا می‌شود؛ رمز در تنظیمات محلی ویندوز ذخیره می‌شود و رمزگذاری اختصاصی ندارد.")
        note.setWordWrap(True); note.setStyleSheet("color:#65786b; padding:10px;")
        layout.addWidget(note)
        buttons = QHBoxLayout()
        save = QPushButton("ذخیره تنظیمات")
        test = QPushButton("ارسال نسخه پشتیبان آزمایشی")
        local = QPushButton("ذخیره نسخه پشتیبان روی رایانه")
        save.clicked.connect(self.save_backup_settings)
        test.clicked.connect(lambda: self.send_backup(testing=True))
        local.clicked.connect(self.save_local_backup)
        buttons.addWidget(save); buttons.addWidget(test); buttons.addWidget(local); buttons.addStretch()
        layout.addLayout(buttons)
        layout.addStretch()

    def prepare_table(self, table):
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setSelectionMode(QTableWidget.SingleSelection)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.verticalHeader().setVisible(False)

    def add_product_from_purchase(self):
        product_id = self.add_product(from_purchase=True)
        if product_id is None:
            return
        self.refresh_all()
        index = self.purchase_product.findData(product_id)
        if index >= 0:
            self.purchase_product.setCurrentIndex(index)
            self.on_purchase_product_changed()
            self.purchase_quantity.setFocus()

    def add_product(self, from_purchase=False):
        fields = [
            ("name","نام کالا","text"), ("barcode","بارکد کالا (اختیاری)","text"),
            ("product_type","نوع کالا","product_type"), ("unit","واحد پایه (مثلاً عدد یا کیلوگرم)","unit"),
            ("pack_unit","واحد بسته‌بندی (مثلاً بسته یا جعبه)","package_unit"),
            ("units_per_pack","تعداد واحد پایه در هر بسته (مثلاً ۱۲ عدد)","number"),
            ("packs_per_carton","تعداد بسته در هر کارتن (مثلاً ۲۴ بسته)","number"),
            ("buy","قیمت خرید هر واحد پایه (ریال)","money"),
            ("sell","قیمت خرده هر واحد پایه (ریال)","money"),
            ("wholesale","قیمت عمده هر واحد پایه (ریال)","money")
        ]
        if not from_purchase:
            fields.append(("stock","موجودی اولیه بر اساس واحد پایه","number"))
        d = EntryDialog("افزودن کالا", fields, self)
        if d.exec() != QDialog.Accepted: return None
        v = d.data()
        if from_purchase:
            v["stock"] = 0
        if not v["name"]:
            QMessageBox.warning(self, "خطا", "نام کالا را وارد کنید."); return None
        if v["units_per_pack"] < 0 or v["packs_per_carton"] < 0:
            QMessageBox.warning(self, "بسته‌بندی نامعتبر", "تعداد واحد در بسته و تعداد بسته در کارتن نمی‌تواند منفی باشد."); return
        if v["packs_per_carton"] > 0 and v["units_per_pack"] <= 0:
            QMessageBox.warning(self, "بسته‌بندی نامعتبر", "برای تعریف تعداد بسته در کارتن، ابتدا تعداد واحد در هر بسته را وارد کنید."); return
        if v["barcode"]:
            duplicate = self.db.rows("SELECT id,name FROM products WHERE barcode=? AND name<>? COLLATE NOCASE", (v["barcode"], v["name"]))
            if duplicate:
                QMessageBox.warning(self, "بارکد تکراری", f"این بارکد قبلاً برای کالای «{duplicate[0][1]}» ثبت شده است."); return None
        existing = self.db.rows("SELECT id,stock,unit FROM products WHERE name=? COLLATE NOCASE", (v["name"],))
        if existing:
            if (existing[0][2] or "").strip() != (v["unit"] or "عدد").strip():
                QMessageBox.warning(self, "واحد پایه متفاوت", "این نام قبلاً با واحد پایه دیگری ثبت شده است. برای جلوگیری از خراب‌شدن موجودی، کالا را با نام دقیق‌تر ثبت کنید.")
                return None
            answer = QMessageBox.question(self, "کالای تکراری", "این کالا قبلاً ثبت شده است. موجودی جدید به موجودی قبلی اضافه شود؟")
            if answer != QMessageBox.Yes: return None
            self.db.conn.execute("UPDATE products SET stock=stock+?,unit=?,buy_price=?,sell_price=?,wholesale_price=?,barcode=?,is_active=1,product_type=?,pack_unit=?,units_per_pack=?,packs_per_carton=? WHERE id=?",
                (v["stock"],v["unit"] or "عدد",v["buy"],v["sell"],v["wholesale"],v["barcode"],v["product_type"],v["pack_unit"],v["units_per_pack"],v["packs_per_carton"],existing[0][0]))
            product_id = existing[0][0]
        else:
            cursor = self.db.conn.execute("INSERT INTO products(name,unit,buy_price,sell_price,wholesale_price,stock,barcode,product_type,pack_unit,units_per_pack,packs_per_carton) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (v["name"],v["unit"] or "عدد",v["buy"],v["sell"],v["wholesale"],v["stock"],v["barcode"],v["product_type"],v["pack_unit"],v["units_per_pack"],v["packs_per_carton"]))
            product_id = cursor.lastrowid
        self.db.conn.commit(); self.refresh_all()
        return product_id

    def edit_product(self):
        row = self.products_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "ویرایش کالا", "ابتدا کالا را از فهرست انتخاب کنید."); return
        product_id = int(self.products_table.item(row,0).text())
        data = self.db.rows("SELECT name,barcode,unit,alt_unit,alt_factor,buy_price,sell_price,wholesale_price,stock,product_type,pack_unit,units_per_pack,packs_per_carton FROM products WHERE id=?", (product_id,))
        if not data: return
        old = data[0]
        fields = [
            ("name","نام کالا","text"), ("barcode","بارکد کالا","text"), ("product_type","نوع کالا","product_type"),
            ("unit","واحد پایه","unit"), ("pack_unit","واحد بسته‌بندی","package_unit"),
            ("units_per_pack","تعداد واحد پایه در هر بسته","number"), ("packs_per_carton","تعداد بسته در هر کارتن","number"),
            ("buy","قیمت خرید هر واحد پایه (ریال)","money"), ("sell","قیمت خرده هر واحد پایه (ریال)","money"),
            ("wholesale","قیمت عمده هر واحد پایه (ریال)","money"), ("stock","موجودی بر اساس واحد پایه","number")]
        d = EntryDialog("ویرایش کالا", fields, self)
        initial = dict(zip(["name","barcode","unit","alt_unit","alt_factor","buy","sell","wholesale","stock","product_type","pack_unit","units_per_pack","packs_per_carton"], old))
        initial = {key: initial[key] for key in ["name","barcode","product_type","unit","pack_unit","units_per_pack","packs_per_carton","buy","sell","wholesale","stock"]}
        for key, value in initial.items():
            w = d.values[key]
            if isinstance(w, QDoubleSpinBox): w.setValue(float(value or 0))
            elif isinstance(w, QComboBox): w.setCurrentText(str(value or ""))
            else: w.setText(str(value or ""))
        if d.exec() != QDialog.Accepted: return
        v = d.data()
        if (not v["name"] or v["units_per_pack"] < 0 or v["packs_per_carton"] < 0
                or (v["packs_per_carton"] > 0 and v["units_per_pack"] <= 0)):
            QMessageBox.warning(self, "اطلاعات نامعتبر", "نام کالا و اطلاعات بسته‌بندی را بررسی کنید."); return
        if v["unit"].strip() != (old[2] or "").strip():
            history_count = self.db.rows(
                "SELECT (SELECT COUNT(*) FROM purchase_items WHERE product_id=?) + (SELECT COUNT(*) FROM sale_items WHERE product_id=?)",
                (product_id, product_id)
            )[0][0]
            if float(old[8] or 0) != 0 or history_count:
                QMessageBox.warning(self, "تغییر واحد پایه", "واحد پایه این کالا پس از ثبت موجودی یا سابقه خرید و فروش قابل تغییر نیست. برای واحد جدید، کالای جداگانه بسازید.")
                return
        duplicate_name = self.db.rows("SELECT id FROM products WHERE name=? COLLATE NOCASE AND id<>?", (v["name"], product_id))
        if duplicate_name:
            QMessageBox.warning(self, "نام تکراری", "کالای دیگری با این نام وجود دارد."); return
        duplicate = self.db.rows("SELECT id,name FROM products WHERE barcode=? AND id<>?", (v["barcode"], product_id)) if v["barcode"] else []
        if duplicate:
            QMessageBox.warning(self, "بارکد تکراری", f"این بارکد متعلق به کالای «{duplicate[0][1]}» است."); return
        self.db.conn.execute("UPDATE products SET name=?,barcode=?,unit=?,buy_price=?,sell_price=?,wholesale_price=?,stock=?,product_type=?,pack_unit=?,units_per_pack=?,packs_per_carton=? WHERE id=?",
            (v["name"],v["barcode"],v["unit"] or "عدد",v["buy"],v["sell"],v["wholesale"],v["stock"],v["product_type"],v["pack_unit"],v["units_per_pack"],v["packs_per_carton"],product_id))
        self.db.conn.commit(); self.refresh_all()
        QMessageBox.information(self, "ویرایش کالا", "اطلاعات کالا به‌روزرسانی شد.")

    def delete_product(self):
        row = self.products_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "حذف کالا", "ابتدا کالا را از فهرست انتخاب کنید."); return
        product_id = int(self.products_table.item(row,0).text())
        state = self.db.rows("SELECT name,is_active FROM products WHERE id=?", (product_id,))
        if not state: return
        name, active = state[0]
        if active:
            answer = QMessageBox.question(self, "حذف کالا", f"«{name}» از فهرست فروش و خرید خارج شود؟ سوابق فاکتورهای قبلی حفظ می‌شوند.")
            if answer != QMessageBox.Yes: return
            self.db.conn.execute("UPDATE products SET is_active=0 WHERE id=?", (product_id,))
        else:
            answer = QMessageBox.question(self, "بازیابی کالا", f"«{name}» دوباره فعال شود؟")
            if answer != QMessageBox.Yes: return
            self.db.conn.execute("UPDATE products SET is_active=1 WHERE id=?", (product_id,))
        self.db.conn.commit(); self.refresh_all()

    def refresh_account_entities(self, *_):
        entity_type = self.account_entity_type.currentData()
        self.account_entity.blockSignals(True)
        self.account_entity.clear()
        if entity_type == "customer":
            rows = self.db.rows("SELECT id,name,balance FROM customers ORDER BY name")
        else:
            rows = self.db.rows("SELECT id,name,balance FROM suppliers ORDER BY name")
        for entity_id, name, balance in rows:
            self.account_entity.addItem(f"{name} | مانده: {money(balance)} ریال", entity_id)
        self.account_entity.blockSignals(False)
        self.refresh_account_history()

    def refresh_account_history(self, *_):
        if not hasattr(self, "account_history"):
            return
        entity_type = self.account_entity_type.currentData()
        entity_id = self.account_entity.currentData()
        self.account_history.setRowCount(0)
        if entity_id is None:
            self.accounts_balance_label.setText("برای مشاهده گردش حساب، طرف حساب را انتخاب کنید.")
            return
        table = "customers" if entity_type == "customer" else "suppliers"
        row = self.db.rows(f"SELECT balance FROM {table} WHERE id=?", (entity_id,))
        balance = row[0][0] if row else 0
        self.accounts_balance_label.setText(f"مانده فعلی: {money(balance)} ریال")
        entries = self.db.rows(
            "SELECT created_at,transaction_type,description,amount FROM account_transactions WHERE entity_type=? AND entity_id=? ORDER BY id",
            (entity_type, entity_id)
        )
        running = 0.0
        display = []
        for created_at, transaction_type, description, amount in entries:
            if transaction_type in ("increase", "opening"):
                running += amount
                movement = f"+ {money(amount)}"
                label = "افزایش بدهی" if transaction_type == "increase" else "مانده افتتاحیه"
            else:
                running -= amount
                movement = f"- {money(amount)}"
                label = "دریافت وجه" if entity_type == "customer" else "پرداخت به تأمین‌کننده"
            display.append([created_at, label, description or "", movement + " ریال", money(running) + " ریال"])
        self.fill_table(self.account_history, display)

    def record_account_payment(self):
        entity_type = self.account_entity_type.currentData()
        entity_id = self.account_entity.currentData()
        amount = self.account_amount.value()
        if entity_id is None:
            QMessageBox.warning(self, "دریافت و پرداخت", "ابتدا طرف حساب را انتخاب کنید.")
            return
        if amount <= 0:
            QMessageBox.warning(self, "مبلغ نامعتبر", "مبلغ باید بیشتر از صفر باشد.")
            return
        table = "customers" if entity_type == "customer" else "suppliers"
        try:
            cur = self.db.conn.cursor()
            cur.execute("BEGIN")
            row = cur.execute(f"SELECT balance FROM {table} WHERE id=?", (entity_id,)).fetchone()
            if not row:
                raise ValueError("طرف حساب پیدا نشد.")
            if amount > row[0]:
                raise ValueError(f"مبلغ از مانده حساب بیشتر است. مانده فعلی: {money(row[0])} ریال")
            cur.execute(f"UPDATE {table} SET balance=balance-? WHERE id=?", (amount, entity_id))
            description = self.account_description.text().strip()
            cur.execute(
                "INSERT INTO account_transactions(entity_type,entity_id,transaction_type,amount,description,created_at) VALUES(?,?,?,?,?,?)",
                (entity_type, entity_id, "decrease", amount, description or ("دریافت از مشتری" if entity_type == "customer" else "پرداخت به تأمین‌کننده"), datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            )
            self.db.conn.commit()
        except Exception as e:
            self.db.conn.rollback()
            QMessageBox.critical(self, "خطا در ثبت تراکنش", str(e))
            return
        self.account_amount.setValue(0)
        self.account_description.clear()
        self.refresh_all()
        self.refresh_account_entities()
        QMessageBox.information(self, "ثبت شد", "تراکنش حساب با موفقیت ثبت شد.")

    def add_customer(self):
        d = EntryDialog("افزودن مشتری", [("name","نام مشتری","text"),("phone","شماره تماس","text")], self)
        if d.exec() == QDialog.Accepted:
            v = d.data()
            if not v["name"]:
                QMessageBox.warning(self, "خطا", "نام مشتری را وارد کنید."); return
            self.db.conn.execute("INSERT INTO customers(name,phone) VALUES(?,?)", (v["name"],v["phone"]))
            self.db.conn.commit(); self.refresh_all()

    def add_supplier(self):
        d = EntryDialog("افزودن تأمین‌کننده", [("name","نام تأمین‌کننده","text"),("phone","شماره تماس","text")], self)
        if d.exec() == QDialog.Accepted:
            v = d.data()
            if not v["name"]:
                QMessageBox.warning(self, "خطا", "نام تأمین‌کننده را وارد کنید."); return
            self.db.conn.execute("INSERT INTO suppliers(name,phone) VALUES(?,?)", (v["name"],v["phone"]))
            self.db.conn.commit(); self.refresh_all()

    def product_unit_choices(self, product_id):
        row = self.db.rows(
            "SELECT unit,alt_unit,alt_factor,product_type,pack_unit,units_per_pack,packs_per_carton FROM products WHERE id=?",
            (product_id,)
        )
        if not row:
            return []
        base, old_alt, old_factor, product_type, pack_unit, units_per_pack, packs_per_carton = row[0]
        base = (base or "عدد").strip() or "عدد"
        choices = [(base, 1.0)]
        automatic = {
                ("کیلوگرم", "گرم"): 1000.0, ("گرم", "کیلوگرم"): 0.001,
                ("تن", "کیلوگرم"): 1000.0, ("کیلوگرم", "تن"): 0.001,
                ("تن", "گرم"): 1000000.0, ("گرم", "تن"): 0.000001,
                ("لیتر", "میلی‌لیتر"): 1000.0, ("میلی‌لیتر", "لیتر"): 0.001,
                ("متر", "سانتی‌متر"): 100.0, ("سانتی‌متر", "متر"): 0.01,
            }
        for (from_unit, to_unit), factor in automatic.items():
            if base == from_unit:
                choices.append((to_unit, 1.0 / factor))
        if old_alt and old_factor and float(old_factor) > 0 and old_alt.strip() != base:
            if all(name != old_alt.strip() for name, _ in choices):
                choices.append((old_alt.strip(), 1.0 / float(old_factor)))
        if units_per_pack and float(units_per_pack) > 0 and pack_unit:
            pack_factor = float(units_per_pack)
            choices.append((pack_unit, pack_factor))
            if packs_per_carton and float(packs_per_carton) > 0:
                choices.append(("کارتن", pack_factor * float(packs_per_carton)))
        return choices

    def load_product_units(self, combo, product_id):
        combo.blockSignals(True)
        combo.clear()
        base_row = self.db.rows("SELECT unit FROM products WHERE id=?", (product_id,)) if product_id is not None else []
        base_unit = base_row[0][0] if base_row else "واحد پایه"
        for unit_name, conversion in self.product_unit_choices(product_id):
            label = unit_name if conversion == 1 else f"{unit_name} (معادل {quantity_text(conversion)} {base_unit})"
            combo.addItem(label, conversion)
        combo.blockSignals(False)

    def on_purchase_product_changed(self, *_):
        product_id = self.purchase_product.currentData()
        self.load_purchase_units(product_id)
        self.on_purchase_unit_changed()

    def on_purchase_unit_changed(self, *_):
        product_id = self.purchase_product.currentData()
        factor_value = self.purchase_unit_combo.currentData()
        if product_id is None or factor_value is None:
            self.purchase_unit_cost.setValue(0)
            return
        row = self.db.rows("SELECT buy_price FROM products WHERE id=?", (product_id,))
        factor = float(factor_value)
        if row:
            self.purchase_unit_cost.setValue(unit_price_for_conversion(row[0][0], factor))

    def update_purchase_total(self, *_):
        total = total_amount(self.purchase_cart, "quantity", "unit_cost")
        self.purchase_total_label.setText(f"{money(total)} ریال")
        if self.purchase_supplier.currentData() is None:
            self.purchase_paid.setValue(total)

    def load_purchase_units(self, product_id):
        combo = self.purchase_unit_combo
        combo.blockSignals(True)
        combo.clear()
        base_row = self.db.rows("SELECT unit FROM products WHERE id=?", (product_id,)) if product_id is not None else []
        base_unit = base_row[0][0] if base_row else "واحد پایه"
        for unit_name, conversion in self.product_unit_choices(product_id):
            label = unit_name if conversion == 1 else f"{unit_name} (معادل {quantity_text(conversion)} {base_unit})"
            combo.addItem(label, conversion)
        if combo.count() == 0:
            combo.addItem("واحد خرید تعریف نشده", None)
        combo.blockSignals(False)

    def add_purchase_item(self):
        product_id = self.purchase_product.currentData()
        if product_id is None:
            QMessageBox.warning(self, "خرید", "ابتدا کالا ثبت کنید.")
            return
        row = self.db.rows("SELECT name,unit FROM products WHERE id=? AND is_active=1", (product_id,))
        if not row:
            return
        name, base_unit = row[0]
        quantity, unit_cost = self.purchase_quantity.value(), self.purchase_unit_cost.value()
        if self.purchase_unit_combo.currentData() is None:
            QMessageBox.warning(self, "واحد خرید", "واحد خرید این کالا تعریف نشده است. ابتدا واحد پایه یا واحد دوم کالا را در مشخصات کالا اصلاح کنید."); return
        factor = float(self.purchase_unit_combo.currentData() or 1)
        display_unit = self.purchase_unit_combo.currentText().split(" (معادل")[0] or base_unit
        if quantity <= 0 or unit_cost <= 0:
            QMessageBox.warning(self, "مقدار نامعتبر", "تعداد و قیمت خرید باید بیشتر از صفر باشند.")
            return
        self.purchase_cart.append({
            "product_id": product_id, "name": name, "unit": display_unit,
            "quantity": quantity, "unit_cost": unit_cost,
            "base_quantity": convert_quantity(quantity, factor), "factor": factor,
            "base_unit_cost": Decimal(str(unit_cost)) / Decimal(str(factor))
        })
        self.refresh_purchase_cart()
        self.purchase_quantity.setValue(1)

    def refresh_purchase_cart(self):
        self.purchase_cart_table.setRowCount(len(self.purchase_cart))
        for row, item in enumerate(self.purchase_cart):
            values = [
                item["product_id"], item["name"],
                f'{quantity_text(item["quantity"])} {item["unit"]}',
                money(item["unit_cost"]), money(line_amount(item["quantity"], item["unit_cost"]))
            ]
            for col, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                cell.setTextAlignment(Qt.AlignCenter)
                self.purchase_cart_table.setItem(row, col, cell)
        self.update_purchase_total()

    def remove_purchase_item(self):
        row = self.purchase_cart_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "خرید", "ابتدا قلم موردنظر را انتخاب کنید.")
            return
        self.purchase_cart.pop(row)
        self.refresh_purchase_cart()

    def record_purchase(self):
        if not self.purchase_cart:
            QMessageBox.warning(self, "خرید", "حداقل یک کالا به خرید اضافه کنید.")
            return
        supplier_id = self.purchase_supplier.currentData()
        total = total_amount(self.purchase_cart, "quantity", "unit_cost")
        paid = rial(self.purchase_paid.value())
        if total <= 0 or paid > total:
            QMessageBox.warning(self, "مبلغ نامعتبر", "مبلغ خرید یا مبلغ پرداختی را بررسی کنید.")
            return
        if supplier_id is None and paid != total:
            QMessageBox.warning(self, "خرید نقدی", "برای ثبت خرید نسیه یا دارای مانده، تأمین‌کننده را انتخاب کنید.")
            return
        try:
            cur = self.db.conn.cursor()
            cur.execute("BEGIN")
            cur.execute(
                "INSERT INTO purchases(supplier_id,total,paid,created_at) VALUES(?,?,?,?)",
                (supplier_id, total, paid, datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            )
            purchase_id = cur.lastrowid
            for item in self.purchase_cart:
                old = cur.execute(
                    "SELECT buy_price,stock FROM products WHERE id=? AND is_active=1",
                    (item["product_id"],)
                ).fetchone()
                if not old:
                    raise ValueError(f'کالای «{item["name"]}» دیگر در فهرست وجود ندارد.')
                old_cost, old_stock = old
                new_stock_decimal = Decimal(str(old_stock)) + Decimal(str(item["base_quantity"]))
                new_stock = float(new_stock_decimal)
                # میانگین موزون بهای موجودی بر اساس واحد پایه
                average_cost = float(weighted_average_cost(
                    old_cost, old_stock, item["base_unit_cost"], item["base_quantity"]
                ))
                cur.execute(
                    "INSERT INTO purchase_items(purchase_id,product_id,quantity,unit_cost,conversion_factor,display_unit) VALUES(?,?,?,?,?,?)",
                    (purchase_id, item["product_id"], item["quantity"], item["unit_cost"], item["factor"], item["unit"])
                )
                cur.execute(
                    "UPDATE products SET stock=?,buy_price=? WHERE id=?",
                    (new_stock, average_cost, item["product_id"])
                )
            if supplier_id is not None and total > paid:
                outstanding = total - paid
                cur.execute("UPDATE suppliers SET balance=balance+? WHERE id=?", (outstanding, supplier_id))
                cur.execute(
                    "INSERT INTO account_transactions(entity_type,entity_id,transaction_type,amount,description,reference_id,created_at) VALUES('supplier',?,'increase',?,?,?,?)",
                    (supplier_id, outstanding, f"بدهی خرید شماره {purchase_id}", purchase_id, datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                )
            self.db.conn.commit()
        except Exception as e:
            self.db.conn.rollback()
            QMessageBox.critical(self, "خطا در ثبت خرید", str(e))
            return
        self.purchase_cart.clear()
        self.refresh_purchase_cart()
        self.purchase_paid.setValue(0)
        self.refresh_all()
        self.inventory_tabs.setCurrentIndex(2)
        self.show_purchase_invoice(purchase_id)

    def handle_barcode_scan(self):
        if not self.settings.value("barcode/enabled", "false") == "true":
            self.sale_barcode_input.clear()
            return
        barcode = self.sale_barcode_input.text().strip()
        self.sale_barcode_input.clear()
        if not barcode:
            return
        matches = self.db.rows("SELECT id FROM products WHERE barcode=? AND is_active=1", (barcode,))
        if not matches:
            QMessageBox.information(self, "بارکد ناشناخته", f"کالایی با بارکد «{barcode}» ثبت نشده است.")
            self.sale_barcode_input.setFocus()
            return
        index = self.sale_product.findData(matches[0][0])
        if index < 0:
            QMessageBox.warning(self, "خطا", "کالای اسکن‌شده در فهرست فروش پیدا نشد.")
            return
        self.sale_product.setCurrentIndex(index)
        self.add_sale_item()
        self.sale_barcode_input.setFocus()

    def on_sale_product_changed(self, *_):
        product_id = self.sale_product.currentData()
        self.load_product_units(self.sale_unit_combo, product_id)
        self.set_sale_default_price()

    def on_sale_unit_changed(self, *_):
        self.set_sale_default_price()

    def on_sale_price_level_changed(self, *_):
        self.set_sale_default_price()

    def set_sale_default_price(self):
        product_id = self.sale_product.currentData()
        if product_id is None:
            self.sale_unit_price.setValue(0)
            return
        row = self.db.rows("SELECT sell_price,wholesale_price FROM products WHERE id=?", (product_id,))
        if row:
            level = self.sale_price_level.currentData() or "retail"
            base_price = row[0][1] if level == "wholesale" else row[0][0]
            factor = float(self.sale_unit_combo.currentData() or 1)
            self.sale_unit_price.setValue(unit_price_for_conversion(base_price, factor))

    def update_sale_total(self, *_):
        self.sale_total = total_amount(self.sale_cart, "quantity", "unit_price")
        self.sale_total_label.setText(f"{money(self.sale_total)} ریال")
        if self.sale_customer.currentData() is None:
            self.sale_paid.setValue(self.sale_total)

    def add_sale_item(self):
        product_id = self.sale_product.currentData()
        if product_id is None:
            QMessageBox.warning(self, "فروش", "ابتدا کالا ثبت کنید.")
            return
        product = self.db.rows("SELECT name,unit,stock FROM products WHERE id=? AND is_active=1", (product_id,))
        if not product:
            return
        name, base_unit, stock = product[0]
        quantity = self.sale_quantity.value()
        unit_price = self.sale_unit_price.value()
        factor = float(self.sale_unit_combo.currentData() or 1)
        display_unit = self.sale_unit_combo.currentText().split(" (معادل")[0] or base_unit
        base_quantity = convert_quantity(quantity, factor)
        already_added = sum((Decimal(str(x.get("base_quantity", x["quantity"]))) for x in self.sale_cart if x["product_id"] == product_id), Decimal("0"))
        if quantity <= 0 or unit_price <= 0:
            QMessageBox.warning(self, "مقدار نامعتبر", "تعداد و قیمت واحد باید بیشتر از صفر باشند.")
            return
        if already_added + base_quantity > Decimal(str(stock)):
            QMessageBox.warning(self, "موجودی ناکافی", f"موجودی {name} کافی نیست. موجودی فعلی: {quantity_text(stock)} {base_unit}، در سبد: {quantity_text(already_added)} {base_unit}")
            return
        self.sale_cart.append({
            "product_id": product_id, "name": name, "unit": display_unit,
            "quantity": quantity, "unit_price": unit_price,
            "base_quantity": base_quantity, "factor": factor,
            "price_level": self.sale_price_level.currentData() or "retail"
        })
        self.refresh_sale_cart()
        self.sale_quantity.setValue(1)

    def refresh_sale_cart(self):
        self.sale_cart_table.setRowCount(len(self.sale_cart))
        for row, item in enumerate(self.sale_cart):
            values = [
                item["product_id"], item["name"],
                f'{quantity_text(item["quantity"])} {item["unit"]}',
                money(item["unit_price"]), money(line_amount(item["quantity"], item["unit_price"]))
            ]
            for col, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                cell.setTextAlignment(Qt.AlignCenter)
                self.sale_cart_table.setItem(row, col, cell)
        self.update_sale_total()

    def remove_sale_item(self):
        row = self.sale_cart_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "فاکتور", "ابتدا قلم موردنظر را انتخاب کنید.")
            return
        self.sale_cart.pop(row)
        self.refresh_sale_cart()

    def record_sale(self):
        if not self.sale_cart:
            QMessageBox.warning(self, "فروش", "حداقل یک کالا به فاکتور اضافه کنید.")
            return
        customer_id = self.sale_customer.currentData()
        total = total_amount(self.sale_cart, "quantity", "unit_price")
        paid = rial(self.sale_paid.value())
        if total <= 0:
            QMessageBox.warning(self, "مبلغ نامعتبر", "مبلغ فاکتور باید بیشتر از صفر باشد.")
            return
        if paid > total:
            QMessageBox.warning(self, "مبلغ نامعتبر", "مبلغ دریافتی نمی‌تواند بیشتر از مبلغ کل باشد.")
            return
        if customer_id is None and paid != total:
            QMessageBox.warning(self, "فروش نقدی", "برای فروش نقدی، مبلغ دریافتی باید برابر مبلغ کل باشد. برای فروش نسیه مشتری را انتخاب کنید.")
            return
        try:
            cur = self.db.conn.cursor()
            cur.execute("BEGIN")
            # موجودی همه اقلام هر کالا به‌صورت تجمیعی و داخل تراکنش بررسی می‌شود.
            requested_by_product = {}
            for item in self.sale_cart:
                pid = item["product_id"]
                requested_by_product[pid] = requested_by_product.get(pid, Decimal("0")) + Decimal(str(item.get("base_quantity", item["quantity"])))
            for pid, requested in requested_by_product.items():
                row = cur.execute("SELECT name,unit,stock FROM products WHERE id=? AND is_active=1", (pid,)).fetchone()
                if not row or requested > Decimal(str(row[2])):
                    product_name = row[0] if row else "کالای انتخاب‌شده"
                    raise ValueError(f'موجودی کالای «{product_name}» کافی نیست.')
            cur.execute(
                "INSERT INTO sales(customer_id,total,paid,created_at) VALUES(?,?,?,?)",
                (customer_id, total, paid, datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            )
            sale_id = cur.lastrowid
            for item in self.sale_cart:
                cur.execute(
                    "INSERT INTO sale_items(sale_id,product_id,quantity,unit_price,conversion_factor,display_unit,price_level) VALUES(?,?,?,?,?,?,?)",
                    (sale_id, item["product_id"], item["quantity"], item["unit_price"], item.get("factor", 1), item["unit"], item.get("price_level", "retail"))
                )
                cur.execute(
                    "UPDATE products SET stock=stock-? WHERE id=?",
                    (float(Decimal(str(item.get("base_quantity", item["quantity"])))), item["product_id"])
                )
            if customer_id is not None and total > paid:
                outstanding = total - paid
                cur.execute("UPDATE customers SET balance=balance+? WHERE id=?", (outstanding, customer_id))
                cur.execute(
                    "INSERT INTO account_transactions(entity_type,entity_id,transaction_type,amount,description,reference_id,created_at) VALUES('customer',?,'increase',?,?,?,?)",
                    (customer_id, outstanding, f"بدهی فاکتور فروش شماره {sale_id}", sale_id, datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                )
            self.db.conn.commit()
        except Exception as e:
            self.db.conn.rollback()
            QMessageBox.critical(self, "خطا در ثبت فاکتور", str(e))
            return
        self.sale_cart.clear()
        self.refresh_sale_cart()
        self.sale_paid.setValue(0)
        self.sale_quantity.setValue(1)
        self.refresh_all()
        self.sales_tabs.setCurrentIndex(1)
        self.show_invoice(sale_id, print_now=False)

    def show_purchase_invoice(self, purchase_id):
        from PySide6.QtWidgets import QTextBrowser
        html = self.purchase_invoice_html(purchase_id)
        if not html: return
        preview = QDialog(self); preview.setWindowTitle(f"فاکتور خرید شماره {purchase_id}"); preview.resize(650,720)
        browser = QTextBrowser(); browser.setHtml(html)
        lay = QVBoxLayout(preview); lay.addWidget(browser)
        btn = QPushButton("چاپ"); btn.clicked.connect(lambda: self.print_purchase_invoice_document(purchase_id))
        lay.addWidget(btn); preview.exec()

    def print_purchase_invoice_document(self, purchase_id):
        from PySide6.QtGui import QTextDocument
        doc = QTextDocument(); doc.setHtml(self.purchase_invoice_html(purchase_id))
        printer = QPrinter(QPrinter.HighResolution)
        if QPrintDialog(printer, self).exec() == QDialog.Accepted: doc.print_(printer)

    def purchase_invoice_html(self, purchase_id):
        purchase = self.db.rows("""SELECT p.id,COALESCE(s.name,'خرید نقدی'),COALESCE(s.phone,''),p.total,p.paid,p.created_at
                                  FROM purchases p LEFT JOIN suppliers s ON s.id=p.supplier_id WHERE p.id=?""", (purchase_id,))
        if not purchase: return ""
        pid, supplier, phone, total, paid, created = purchase[0]
        items = self.db.rows("""SELECT pr.name,pi.display_unit,pi.quantity,pi.unit_cost,pi.quantity*pi.unit_cost
                                FROM purchase_items pi JOIN products pr ON pr.id=pi.product_id WHERE pi.purchase_id=?""", (purchase_id,))
        rows = "".join(f"<tr><td>{name}</td><td>{qty:g} {unit}</td><td>{money(cost)}</td><td>{money(line_amount(qty, cost))}</td></tr>" for name,unit,qty,cost,line_total in items)
        return f"""<html><meta charset="utf-8"><body dir="rtl" style="font-family:Tahoma;text-align:right">
        <h2 style="text-align:center;color:#21864b">{self.settings.value("store/name", "فروشگاه")}</h2><h3 style="text-align:center">فاکتور خرید شماره {pid}</h3>
        <p>تاریخ: {created}<br>تأمین‌کننده: {supplier}<br>تلفن: {phone}</p>
        <table width="100%" border="1" cellspacing="0" cellpadding="7"><tr><th>شرح کالا</th><th>تعداد</th><th>قیمت واحد (ریال)</th><th>مبلغ (ریال)</th></tr>{rows}</table>
        <h3>جمع کل: {money(total)} ریال</h3><p>مبلغ پرداخت‌شده: {money(paid)} ریال<br>مانده: {money(total-paid)} ریال</p></body></html>"""

    def invoice_html(self, sale_id):
        sale = self.db.rows("""SELECT s.id,COALESCE(c.name,'مشتری نقدی'),COALESCE(c.phone,''),s.total,s.paid,s.created_at
                               FROM sales s LEFT JOIN customers c ON c.id=s.customer_id WHERE s.id=?""", (sale_id,))
        if not sale: return ""
        sid, customer, phone, total, paid, created = sale[0]
        items = self.db.rows("""SELECT p.name,
                                       CASE WHEN si.display_unit<>'' THEN si.display_unit ELSE p.unit END,
                                       si.quantity,si.unit_price,si.quantity*si.unit_price
                                FROM sale_items si JOIN products p ON p.id=si.product_id WHERE si.sale_id=?""", (sale_id,))
        rows = "".join(f"<tr><td>{n}</td><td>{q:g} {u}</td><td>{money(p)}</td><td>{money(line_amount(q, p))}</td></tr>" for n,u,q,p,t in items)
        return f"""<html><meta charset="utf-8"><body dir="rtl" style="font-family:Tahoma;text-align:right">
        <h2 style="text-align:center;color:#21864b">{self.settings.value("store/name", "فروشگاه")}</h2><h3 style="text-align:center">فاکتور فروش شماره {sid}</h3>
        <p>تاریخ: {created}<br>مشتری: {customer}<br>تلفن: {phone}</p>
        <table width="100%" border="1" cellspacing="0" cellpadding="7"><tr><th>شرح کالا</th><th>تعداد</th><th>قیمت واحد (ریال)</th><th>مبلغ (ریال)</th></tr>{rows}</table>
        <h3>جمع کل: {money(total)} ریال</h3><p>مبلغ دریافتی: {money(paid)} ریال<br>مانده: {money(total-paid)} ریال</p>
        <p style="text-align:center">با تشکر از خرید شما</p></body></html>"""

    def show_invoice(self, sale_id, print_now=False):
        from PySide6.QtGui import QTextDocument
        doc = QTextDocument(); doc.setHtml(self.invoice_html(sale_id))
        printer = QPrinter(QPrinter.HighResolution)
        if print_now:
            dialog = QPrintDialog(printer, self)
            if dialog.exec() == QDialog.Accepted: doc.print_(printer)
        else:
            preview = QDialog(self); preview.setWindowTitle(f"فاکتور شماره {sale_id}"); preview.resize(600,700)
            from PySide6.QtWidgets import QTextBrowser
            browser = QTextBrowser(); browser.setHtml(self.invoice_html(sale_id))
            lay = QVBoxLayout(preview); lay.addWidget(browser)
            btn = QPushButton("چاپ"); btn.clicked.connect(lambda: self.print_invoice_document(sale_id))
            lay.addWidget(btn); preview.exec()

    def print_invoice_document(self, sale_id):
        from PySide6.QtGui import QTextDocument
        doc = QTextDocument(); doc.setHtml(self.invoice_html(sale_id))
        printer = QPrinter(QPrinter.HighResolution)
        if QPrintDialog(printer, self).exec() == QDialog.Accepted: doc.print_(printer)

    def print_selected_invoice(self):
        row = self.sales_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "فاکتور", "ابتدا یک ردیف از فاکتورها را انتخاب کنید."); return
        item = self.sales_table.item(row, 0)
        if item: self.show_invoice(int(item.text()), print_now=False)

    def refresh_products(self):
        if self.show_deleted_products.isChecked():
            rows = self.db.rows("SELECT id,name,barcode,unit,buy_price,sell_price,stock,wholesale_price,is_active FROM products ORDER BY id DESC")
        else:
            rows = self.db.rows("SELECT id,name,barcode,unit,buy_price,sell_price,stock,wholesale_price,is_active FROM products WHERE is_active=1 ORDER BY id DESC")
        self.products_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            values = [r[0], r[1], r[2] or "—", r[3], money(r[4])+" ریال", money(r[5])+" / "+money(r[7])+" ریال", f"{quantity_text(r[6])} {r[3]}", "فعال" if r[8] else "حذف‌شده"]
            for j, value in enumerate(values):
                cell=QTableWidgetItem(str(value)); cell.setTextAlignment(Qt.AlignCenter); self.products_table.setItem(i,j,cell)

    def refresh_customers(self):
        rows = self.db.rows("SELECT id,name,phone,balance FROM customers ORDER BY id DESC")
        self.fill_table(self.customers_table, [[r[0],r[1],r[2],money(r[3])+" ریال"] for r in rows])

    def refresh_suppliers(self):
        rows = self.db.rows("SELECT id,name,phone,balance FROM suppliers ORDER BY id DESC")
        self.fill_table(self.suppliers_table, [[r[0],r[1],r[2],money(r[3])+" ریال"] for r in rows])

    def refresh_purchases(self):
        rows = self.db.rows("""SELECT p.id,COALESCE(s.name,'خرید نقدی'),p.total,p.paid,p.total-p.paid,p.created_at
                               FROM purchases p LEFT JOIN suppliers s ON s.id=p.supplier_id ORDER BY p.id DESC""")
        self.purchases_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for j, value in enumerate([r[0],r[1],money(r[2])+" ریال",money(r[3])+" ریال",money(r[4])+" ریال",r[5]]):
                cell=QTableWidgetItem(str(value)); cell.setTextAlignment(Qt.AlignCenter); self.purchases_table.setItem(i,j,cell)
            btn=QPushButton("چاپ فاکتور"); btn.clicked.connect(lambda checked=False, pid=r[0]: self.show_purchase_invoice(pid))
            self.purchases_table.setCellWidget(i,6,btn)

    def refresh_sales(self):
        rows = self.db.rows("""SELECT s.id,COALESCE(c.name,'مشتری نقدی'),s.total,s.paid,s.total-s.paid,s.created_at
                               FROM sales s LEFT JOIN customers c ON c.id=s.customer_id ORDER BY s.id DESC""")
        self.sales_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for j, value in enumerate([r[0],r[1],money(r[2])+" ریال",money(r[3])+" ریال",money(r[4])+" ریال",r[5]]):
                cell=QTableWidgetItem(str(value)); cell.setTextAlignment(Qt.AlignCenter); self.sales_table.setItem(i,j,cell)
            btn=QPushButton("چاپ فاکتور"); btn.clicked.connect(lambda checked=False, sid=r[0]: self.show_invoice(sid, print_now=False))
            self.sales_table.setCellWidget(i,6,btn)

    def fill_table(self, table, rows):
        table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                item = QTableWidgetItem(str(value)); item.setTextAlignment(Qt.AlignCenter); table.setItem(i,j,item)

    def refresh_all(self):
        self.refresh_products(); self.refresh_customers(); self.refresh_suppliers(); self.refresh_purchases(); self.refresh_sales()
        if hasattr(self, "account_entity_type"):
            self.refresh_account_entities()
        if hasattr(self, "purchase_product"):
            current_product = self.purchase_product.currentData()
            self.purchase_product.blockSignals(True)
            self.purchase_product.clear()
            for pid, name, price, stock in self.db.rows("SELECT id,name,buy_price,stock FROM products WHERE is_active=1 ORDER BY name"):
                self.purchase_product.addItem(f"{name} | خرید: {money(price)} ریال | موجودی: {quantity_text(stock)}", pid)
            index = self.purchase_product.findData(current_product)
            if index >= 0:
                self.purchase_product.setCurrentIndex(index)
            self.purchase_product.blockSignals(False)
            if self.purchase_product.count():
                selected = self.purchase_product.currentData()
                self.load_purchase_units(selected)
                factor_value = self.purchase_unit_combo.currentData()
                if factor_value is None:
                    self.purchase_unit_cost.setValue(0)
                else:
                    self.purchase_unit_cost.setValue(unit_price_for_conversion(self.db.rows("SELECT buy_price FROM products WHERE id=?", (selected,))[0][0], factor_value))
            current_supplier = self.purchase_supplier.currentData()
            self.purchase_supplier.blockSignals(True)
            self.purchase_supplier.clear()
            self.purchase_supplier.addItem("خرید نقدی / بدون تأمین‌کننده", None)
            for sid, name in self.db.rows("SELECT id,name FROM suppliers ORDER BY name"):
                self.purchase_supplier.addItem(name, sid)
            supplier_index = self.purchase_supplier.findData(current_supplier)
            self.purchase_supplier.setCurrentIndex(supplier_index if supplier_index >= 0 else 0)
            self.purchase_supplier.blockSignals(False)
            self.refresh_purchase_cart()
        if hasattr(self, "sale_product"):
            current = self.sale_product.currentData()
            self.sale_product.blockSignals(True); self.sale_product.clear()
            for pid,name,price,stock in self.db.rows("SELECT id,name,sell_price,stock FROM products WHERE is_active=1 ORDER BY name"):
                self.sale_product.addItem(f"{name} | {money(price)} ریال | موجودی: {quantity_text(stock)}",pid)
            idx = self.sale_product.findData(current)
            if idx >= 0: self.sale_product.setCurrentIndex(idx)
            self.sale_product.blockSignals(False)
            if self.sale_product.count():
                self.load_product_units(self.sale_unit_combo, self.sale_product.currentData())
                self.set_sale_default_price()
            selected_customer = self.sale_customer.currentData()
            self.sale_customer.blockSignals(True)
            self.sale_customer.clear(); self.sale_customer.addItem("فروش نقدی",None)
            for cid,name in self.db.rows("SELECT id,name FROM customers ORDER BY name"):
                self.sale_customer.addItem(name,cid)
            customer_index = self.sale_customer.findData(selected_customer)
            self.sale_customer.setCurrentIndex(customer_index if customer_index >= 0 else 0)
            self.sale_customer.blockSignals(False)
            self.refresh_sale_cart()
        products = self.db.rows("SELECT COUNT(*) FROM products WHERE is_active=1")[0][0]
        customers = self.db.rows("SELECT COUNT(*) FROM customers")[0][0]
        today = datetime.now().strftime("%Y-%m-%d")
        daily = self.db.rows("SELECT COALESCE(SUM(total),0) FROM sales WHERE created_at LIKE ?",(today+"%",))[0][0]
        self.dashboard_products_value.setText(f"{products:,}")
        self.dashboard_customers_value.setText(f"{customers:,}")
        self.dashboard_sales_value.setText(money(daily))
        self.storage_hint.setText(f"ذخیره‌سازی محلی فعال است  •  {DB_PATH}")

    def save_backup_settings(self):
        self.settings.setValue("store/name", self.store_name.text().strip() or "فروشگاه")
        self.settings.setValue("barcode/enabled", "true" if self.barcode_enabled.isChecked() else "false")
        self.settings.setValue("mail/enabled", "true" if self.backup_enabled.isChecked() else "false")
        self.settings.setValue("mail/host", self.backup_host.text().strip())
        self.settings.setValue("mail/port", self.backup_port.value())
        self.settings.setValue("mail/sender", self.backup_sender.text().strip())
        self.settings.setValue("mail/password", self.backup_password.text())
        self.settings.setValue("mail/receiver", self.backup_receiver.text().strip())
        self.settings.setValue("mail/interval_days", self.backup_interval.currentData())
        self.settings.sync()
        QMessageBox.information(self,"تنظیمات","تنظیمات پشتیبان‌گیری ذخیره شد.")

    def create_backup(self):
        target = APP_DIR / f"hesab-dar-backup-{datetime.now():%Y%m%d-%H%M%S}.db"
        dest = sqlite3.connect(target)
        self.db.conn.backup(dest)
        dest.close()
        return target

    def save_local_backup(self):
        path, _ = QFileDialog.getSaveFileName(self,"ذخیره نسخه پشتیبان",str(APP_DIR / "hesab-dar-backup.db"),"Database (*.db)")
        if not path: return
        dest = sqlite3.connect(path)
        self.db.conn.backup(dest); dest.close()
        QMessageBox.information(self,"پشتیبان","نسخه پشتیبان با موفقیت ذخیره شد.")

    def send_backup(self, testing=False):
        self.save_backup_settings_silent()
        required = [self.backup_host.text().strip(),self.backup_sender.text().strip(),self.backup_password.text(),self.backup_receiver.text().strip()]
        if not all(required):
            QMessageBox.warning(self,"تنظیم ایمیل","سرور، ایمیل فرستنده، رمز برنامه و ایمیل دریافت‌کننده را کامل کنید."); return
        backup = self.create_backup()
        try:
            msg = EmailMessage()
            msg["Subject"] = "نسخه پشتیبان Hesab.Dar" + (" - آزمایشی" if testing else "")
            msg["From"] = self.backup_sender.text().strip()
            msg["To"] = self.backup_receiver.text().strip()
            msg.set_content("نسخه پشتیبان پایگاه داده Hesab.Dar پیوست شده است. این فایل حاوی اطلاعات فروش و مشتریان است؛ آن را محرمانه نگه دارید.")
            msg.add_attachment(backup.read_bytes(), maintype="application", subtype="octet-stream", filename=backup.name)
            with smtplib.SMTP_SSL(self.backup_host.text().strip(),self.backup_port.value(),timeout=25) as server:
                server.login(self.backup_sender.text().strip(),self.backup_password.text())
                server.send_message(msg)
            self.settings.setValue("mail/last_backup",datetime.now().isoformat(timespec="seconds"))
            QMessageBox.information(self,"پشتیبان ایمیلی","نسخه پشتیبان با موفقیت ایمیل شد.")
        except Exception as e:
            QMessageBox.critical(self,"خطا در ارسال",f"ارسال ایمیل انجام نشد:\n{e}")
        finally:
            try: backup.unlink()
            except OSError: pass

    def save_backup_settings_silent(self):
        self.settings.setValue("store/name",self.store_name.text().strip() or "فروشگاه")
        self.settings.setValue("barcode/enabled","true" if self.barcode_enabled.isChecked() else "false")
        self.settings.setValue("mail/host",self.backup_host.text().strip())
        self.settings.setValue("mail/port",self.backup_port.value())
        self.settings.setValue("mail/sender",self.backup_sender.text().strip())
        self.settings.setValue("mail/password",self.backup_password.text())
        self.settings.setValue("mail/receiver",self.backup_receiver.text().strip())
        self.settings.setValue("mail/interval_days",self.backup_interval.currentData())
        self.settings.setValue("mail/enabled","true" if self.backup_enabled.isChecked() else "false")
        self.settings.sync()

    def check_scheduled_backup(self):
        if self.settings.value("mail/enabled","false") != "true": return
        last = self.settings.value("mail/last_backup","")
        try: last_dt = datetime.fromisoformat(last) if last else datetime.min
        except ValueError: last_dt = datetime.min
        interval = int(self.settings.value("mail/interval_days",7))
        if datetime.now() - last_dt >= timedelta(days=interval):
            self.send_backup(testing=False)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setLayoutDirection(Qt.RightToLeft)
    window = Omdeyar()
    window.show()
    sys.exit(app.exec())
