import unittest
from decimal import Decimal

from calculations import (
    convert_quantity, line_amount, rial, total_amount,
    unit_price_for_conversion, weighted_average_cost,
)


class CalculationTests(unittest.TestCase):
    def test_package_and_carton_conversion(self):
        units_per_pack = Decimal("12")
        packs_per_carton = Decimal("24")
        units_per_carton = units_per_pack * packs_per_carton
        self.assertEqual(units_per_carton, Decimal("288"))
        self.assertEqual(convert_quantity(3, units_per_carton), Decimal("864"))
        self.assertEqual(unit_price_for_conversion(1000, units_per_carton), 288000)
        self.assertEqual(line_amount(3, 288000), 864000)

    def test_pack_sale_reduces_base_stock(self):
        stock = convert_quantity(3, 288)
        stock -= convert_quantity(10, 1)
        stock -= convert_quantity(1, 12)
        self.assertEqual(stock, Decimal("842"))

    def test_weighted_unit_conversions(self):
        self.assertEqual(convert_quantity(500, "0.001"), Decimal("500.000"))
        self.assertEqual(convert_quantity(2, 1000), Decimal("2000"))
        self.assertEqual(unit_price_for_conversion(200000, "0.001"), 200)

    def test_rounding_is_half_up(self):
        self.assertEqual(rial("1.5"), 2)
        self.assertEqual(rial("2.5"), 3)
        self.assertEqual(rial("1.49"), 1)

    def test_invoice_total_matches_sum_of_displayed_rounded_rows(self):
        items = [
            {"quantity": "0.5", "price": 1},
            {"quantity": "0.5", "price": 1},
        ]
        self.assertEqual(line_amount("0.5", 1), 1)
        self.assertEqual(total_amount(items, "quantity", "price"), 2)

    def test_weighted_average_cost(self):
        result = weighted_average_cost(1000, 10, 1500, 2)
        self.assertEqual(result, Decimal("1083.333333333333333333333333"))

    def test_invalid_conversion_is_rejected(self):
        with self.assertRaises(ValueError):
            convert_quantity(1, 0)
        with self.assertRaises(ValueError):
            unit_price_for_conversion(100, -1)

    def test_negative_stock_is_not_silently_averaged(self):
        with self.assertRaises(ValueError):
            weighted_average_cost(1000, -2, 1200, 1)


if __name__ == "__main__":
    unittest.main()
