from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

PENCE = Decimal("0.01")


def money(value: Decimal) -> Decimal:
    return value.quantize(PENCE, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class CostSummary:
    imported: Decimal
    standing_charge: Decimal
    export_income: Decimal
    rewards_confirmed: Decimal = Decimal("0")
    rewards_pending: Decimal = Decimal("0")

    @property
    def net_cost(self) -> Decimal:
        """Supplier cost only: rewards are deliberately excluded."""
        return money(self.imported + self.standing_charge - self.export_income)


def interval_cost(kwh: Decimal, pence_per_kwh: Decimal) -> Decimal:
    return money(kwh * pence_per_kwh / Decimal("100"))


def period_cop(heat_kwh: Decimal | None, electrical_kwh: Decimal | None) -> Decimal | None:
    if heat_kwh is None or electrical_kwh is None or electrical_kwh <= 0 or heat_kwh < 0:
        return None
    return (heat_kwh / electrical_kwh).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
