import os
import tempfile
import unittest
from pathlib import Path

# Every GUI smoke test gets its own database and app settings directory.
_TEST_APP_DIR = Path(tempfile.mkdtemp(prefix="omdeyar-smoke-"))
os.environ["HESABDAR_APP_DIR"] = str(_TEST_APP_DIR)
os.environ["HESABDAR_DB_PATH"] = str(_TEST_APP_DIR / "test.db")
os.environ["HESABDAR_SETTINGS_FILE"] = str(_TEST_APP_DIR / "settings.ini")
os.environ["HESABDAR_DISABLE_SCHEDULED_BACKUP"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from main import DB_PATH, Omdeyar


class ApplicationSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_explicit_test_database_is_not_redirected_to_user_database(self):
        self.assertEqual(Path(DB_PATH), _TEST_APP_DIR / "test.db")
        self.assertTrue(str(DB_PATH).startswith(str(_TEST_APP_DIR)))

    def test_main_window_and_dashboard_initialize_without_external_backup(self):
        window = Omdeyar()
        try:
            self.assertEqual(window.tabs.count(), 8)
            self.assertIsNotNone(window.dashboard_products_value)
            self.assertIsNotNone(window.dashboard_customers_value)
            self.assertIsNotNone(window.dashboard_sales_value)
            self.assertIsNotNone(window.purchase_unit_combo)
            self.assertIsNotNone(window.sale_unit_combo)
            self.assertFalse(hasattr(window, "backup_timer"))
        finally:
            window.close()
            window.db.conn.close()


if __name__ == "__main__":
    unittest.main()
