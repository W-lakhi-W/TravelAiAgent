from decimal import Decimal

import pytest

from app.services.price_verification import PriceComparisonService


@pytest.mark.parametrize(
    ("original", "current", "difference", "percentage", "changed"),
    [
        ("12000", "12000", "0", "0", False),
        ("12000", "13500", "1500", "12.5", True),
        ("12000", "9000", "-3000", "-25", True),
        ("0", "1.25", "1.25", None, True),
        ("1.01", "1.02", "0.01", "0.9900990099009900990099009901", True),
    ],
)
def test_decimal_price_comparison(original, current, difference, percentage, changed):
    result = PriceComparisonService.compare(Decimal(original), "INR", Decimal(current), "INR")
    assert result[0] == Decimal(difference)
    assert result[1] == (Decimal(percentage) if percentage is not None else None)
    assert result[2] is changed


def test_comparison_rejects_currency_mismatch():
    with pytest.raises(ValueError, match="currencies differ"):
        PriceComparisonService.compare(Decimal("10"), "USD", Decimal("10"), "EUR")
