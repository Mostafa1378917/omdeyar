"""Exact, shared financial and unit-conversion calculations for Omdeyar."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def decimal_value(value, field="value"):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{field} is not a valid number")
    if not result.is_finite():
        raise ValueError(f"{field} must be finite")
    return result


def rial(value):
    """Round a monetary amount to the nearest whole rial, half up."""
    return int(decimal_value(value, "amount").quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def convert_quantity(quantity, factor):
    """Convert a displayed-unit quantity to the product's base unit."""
    qty = decimal_value(quantity, "quantity")
    conversion = decimal_value(factor, "conversion factor")
    if qty < 0:
        raise ValueError("quantity cannot be negative")
    if conversion <= 0:
        raise ValueError("conversion factor must be greater than zero")
    return qty * conversion


def unit_price_for_conversion(base_price, factor):
    """Return a whole-rial price for one displayed unit."""
    price = decimal_value(base_price, "base price")
    conversion = decimal_value(factor, "conversion factor")
    if price < 0:
        raise ValueError("base price cannot be negative")
    if conversion <= 0:
        raise ValueError("conversion factor must be greater than zero")
    return rial(price * conversion)


def line_amount(quantity, unit_price):
    """Calculate one invoice row using the same rounding shown to the user."""
    qty = decimal_value(quantity, "quantity")
    price = decimal_value(unit_price, "unit price")
    if qty < 0 or price < 0:
        raise ValueError("quantity and unit price cannot be negative")
    return rial(qty * price)


def total_amount(items, quantity_key, price_key):
    """Sum individually rounded invoice rows so table, invoice and total agree."""
    return sum(line_amount(item[quantity_key], item[price_key]) for item in items)


def weighted_average_cost(old_cost, old_stock, incoming_cost, incoming_quantity):
    """Weighted average purchase cost per base unit, without premature rounding."""
    previous_cost = decimal_value(old_cost, "previous cost")
    previous_stock = decimal_value(old_stock, "previous stock")
    added_cost = decimal_value(incoming_cost, "incoming cost")
    added_quantity = decimal_value(incoming_quantity, "incoming quantity")
    if previous_cost < 0 or added_cost < 0:
        raise ValueError("purchase cost cannot be negative")
    if previous_stock < 0:
        raise ValueError("negative stock must be corrected before purchase")
    if added_quantity <= 0:
        raise ValueError("incoming quantity must be greater than zero")
    total_stock = previous_stock + added_quantity
    return ((previous_cost * previous_stock) + (added_cost * added_quantity)) / total_stock
