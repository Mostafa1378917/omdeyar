import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

class MobileApiReadOnlyTests(unittest.TestCase):
    def test_api_module_imports_and_declares_read_only_routes(self):
        # Import uses the user's normal Documents path only for token setup;
        # redirect paths into a temporary directory for an isolated test.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.dict(os.environ, {"HESABDAR_MOBILE_TOKEN": "test-token"}):
                import mobile_api
                mobile_api.DB_PATH = root / "omdeyar.db"
                mobile_api.TOKEN = "test-token"
                routes = {route.path: route.methods for route in mobile_api.app.routes}
                self.assertIn("/health", routes)
                self.assertIn("/api/v1/dashboard", routes)
                self.assertIn("/api/v1/products", routes)
                self.assertIn("/api/v1/sales/{sale_id}", routes)
                for path, methods in routes.items():
                    if path.startswith("/api/"):
                        self.assertEqual(methods, {"GET"})

    def test_database_connection_is_read_only(self):
        import mobile_api
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sample.db"
            import sqlite3
            conn = sqlite3.connect(path)
            conn.execute("CREATE TABLE sample (id INTEGER)")
            conn.execute("INSERT INTO sample VALUES (1)")
            conn.commit()
            conn.close()
            old_path = mobile_api.DB_PATH
            mobile_api.DB_PATH = path
            try:
                self.assertEqual(mobile_api.db_rows("SELECT id FROM sample"), [{"id": 1}])
                with self.assertRaises(Exception):
                    mobile_api.db_rows("DELETE FROM sample")
            finally:
                mobile_api.DB_PATH = old_path

if __name__ == "__main__":
    unittest.main()
