"""Deterministic Decimal-only budget calculations with explicit currency boundaries."""

from __future__ import annotations

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Protocol

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.schemas.itinerary_planning import BudgetSummary

CENT = Decimal("0.01")
BUDGET_CATEGORIES = (
    "flights",
    "accommodation",
    "food",
    "local_transportation",
    "activities",
    "shopping",
    "miscellaneous",
    "emergency_allowance",
)


class CurrencyConversionQuote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    converted_amount: Decimal = Field(ge=0)
    source_currency: str
    target_currency: str
    rate: Decimal = Field(gt=0)
    provider: str
    retrieved_at: AwareDatetime


class CurrencyConversionPort(Protocol):
    """Future conversion adapter; no exchange rate is assumed by this phase."""

    async def quote(
        self, amount: Decimal, source_currency: str, target_currency: str
    ) -> CurrencyConversionQuote: ...


def calculate_budget(
    *,
    currency: str,
    traveler_count: int,
    day_dates: list[date],
    budget: Decimal | None,
    cost_items: list[dict],
) -> BudgetSummary:
    """Sum only known prices in the requested currency; never silently convert."""
    categories: dict[str, Decimal | None] = dict.fromkeys(BUDGET_CATEGORIES)
    daily: dict[str, Decimal] = {day.isoformat(): Decimal("0.00") for day in day_dates}
    warnings: list[str] = []
    mismatched: set[str] = set()
    known_categories: set[str] = set()
    total = Decimal("0.00")

    for item in cost_items:
        category = str(item.get("category", "miscellaneous"))
        amount = item.get("amount")
        item_currency = item.get("currency")
        if category not in categories or amount is None:
            continue
        amount = Decimal(str(amount))
        if amount < 0:
            raise ValueError("Budget cost amounts cannot be negative")
        if item_currency != currency:
            mismatched.add(category)
            warnings.append(
                f"{category.replace('_', ' ').title()} was excluded because its currency "
                f"({item_currency or 'unknown'}) differs from {currency}; "
                "no exchange rate was applied."
            )
            continue
        categories[category] = (categories[category] or Decimal("0.00")) + amount
        total += amount
        known_categories.add(category)
        day_value = item.get("date")
        if isinstance(day_value, datetime):
            day_value = day_value.date()
        if isinstance(day_value, date):
            day_key = day_value.isoformat()
            if day_key in daily:
                daily[day_key] += amount

    missing = [category for category in BUDGET_CATEGORIES if category not in known_categories]
    missing = list(dict.fromkeys([*missing, *sorted(mismatched)]))
    total = total.quantize(CENT, rounding=ROUND_HALF_UP)
    per_person = (
        (total / Decimal(traveler_count)).quantize(CENT, rounding=ROUND_HALF_UP)
        if traveler_count > 0
        else None
    )
    remaining = (
        (budget - total).quantize(CENT, rounding=ROUND_HALF_UP) if budget is not None else None
    )
    if missing:
        warnings.append(
            "Estimated total is a known-cost subtotal; "
            "some expense categories have no verified price."
        )
    for day, value in daily.items():
        daily[day] = value.quantize(CENT, rounding=ROUND_HALF_UP)
    return BudgetSummary(
        currency=currency,
        categories=categories,
        estimated_total=total,
        per_person_estimate=per_person,
        daily_totals=daily,
        user_budget=budget,
        remaining_budget=remaining,
        over_budget=total > budget if budget is not None else None,
        complete=not missing,
        missing_categories=missing,
        warnings=list(dict.fromkeys(warnings)),
    )
