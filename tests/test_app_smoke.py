import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from main import Omdeyar


class ApplicationSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_main_window_and_dashboard_initialize(self):
        window = Omdeyar()
        try:
            self.assertEqual(window.tabs.count(), 9)
            self.assertIsNotNone(window.dashboard_products_value)
            self.assertIsNotNone(window.dashboard_customers_value)
            self.assertIsNotNone(window.dashboard_sales_value)
            self.assertIsNotNone(window.purchase_unit_combo)
            self.assertIsNotNone(window.sale_unit_combo)
        finally:
            window.close()
            window.db.conn.close()


if __name__ == "__main__":
    unittest.main()
