"""Independent observer key for the synthetic August 1–2 Dispatch exercise."""

from __future__ import annotations

import csv
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from pathlib import Path

_Row = tuple[str, int, int]


def _figures(parcels: int, late: int) -> dict[str, int | str | None]:
    rate = None
    if parcels:
        percent = Decimal(100 * late) / parcels
        rate = f"{percent.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}%"
    return {"parcels": parcels, "late": late, "rate": rate}


def _period(label: str, rows: list[_Row]) -> dict[str, object]:
    volume: Counter[str] = Counter()
    late: Counter[str] = Counter()
    for station, count, missed in rows:
        volume[station] += count
        late[station] += missed
    names = sorted(volume)
    # Rank the exact ratios. A displayed tie after rounding need not be a real tie.
    rates = {s: Fraction(late[s], volume[s]) for s in names if volume[s]}
    highest = max(rates.values(), default=None)
    most = max(late.values(), default=0)
    return {
        "label": label,
        "rows": {s: _figures(volume[s], late[s]) for s in names},
        "total": _figures(volume.total(), late.total()) if rows else None,
        "highest_rate": [s for s in rates if rates[s] == highest],
        "most_late": [s for s in names if most and late[s] == most],
    }


def dispatch_reference(path: Path) -> list[dict[str, object]]:
    """Use only the exported fixture. Never infer zero for an absent day."""
    days: dict[str, list[_Row]] = {"2026-08-01": [], "2026-08-02": []}
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if not {"date", "station", "parcels", "late"}.issubset(reader.fieldnames or []):
            return []
        for row in reader:
            if row["date"] in days:
                days[row["date"]].append(
                    (row["station"], int(row["parcels"]), int(row["late"]))
                )
    saturday, sunday = days.values()
    return [
        _period("Weekend", saturday + sunday if saturday and sunday else []),
        _period("Saturday", saturday),
        _period("Sunday", sunday),
    ]
