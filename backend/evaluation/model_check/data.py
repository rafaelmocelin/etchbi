"""
The model check's synthetic ``gold.daily_kpis`` table: a pure, deterministic generator.

The model check loads these rows into its built-in schema. The scenario references
use the same rows. Nothing here touches a database.

The generator is fixed by ``SEED``, the date range and the site and operator tables;
changing any of them changes the rows and invalidates the stored scenario references.
"""

from __future__ import annotations

import hashlib
import random
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

TABLE = "gold.daily_kpis"
NAMESPACE = uuid.UUID("7e2c1a90-4b6d-4f11-9c3a-0d8e5f2a1b77")
START = date(2026, 6, 1)
END = date(2026, 9, 4)  # inclusive; three months through "today"
SEED = 42
CREATED_AT = datetime(2026, 9, 4, 12, 0, tzinfo=UTC)

COLUMNS = (
    "id",
    "date",
    "source",
    "squad",
    "franchise",
    "franchise_tag",
    "frequency",
    "region_main",
    "region",
    "site",
    "site_tag",
    "operator",
    "operator_tag",
    "vertical",
    "sitemap",
    "is_manual",
    "sessions",
    "clicks",
    "signups",
    "ftd",
    "cpa",
    "rs",
    "sls",
    "adj",
    "ga4_clicks",
    "created_at",
    "created_by",
    "updated_at",
    "updated_by",
)


@dataclass(frozen=True, slots=True)
class Site:
    url: str
    tag: str
    franchise: str
    franchise_tag: str
    squad: str
    region_main: str
    region: str
    vertical: str
    frequency: str
    weight: float
    operator_tags: tuple[str, ...]


OPERATORS: dict[str, str] = {
    "APEX": "Apex Play",
    "RIVG": "Rivergate",
    "GLDN": "Goldline",
    "NTBR": "Nightbridge",
    "OAKS": "Oakstake",
    "BLPN": "Bluepine",
    "RDMS": "Redmesa",
    "IRLF": "Ironleaf",
}

_SITE_ROWS: tuple[tuple[object, ...], ...] = (
    (
        "emberwheel.com",
        "EMBW",
        "Ember Wheel",
        "EMBW",
        "North Hub",
        "Nordics",
        "Finland",
        "Casino",
        "Daily",
        1.55,
        ("APEX", "RIVG", "GLDN", "OAKS"),
    ),
    (
        "silverbay.bet",
        "SLVB",
        "Silver Harbor",
        "SLVH",
        "North Hub",
        "Nordics",
        "Sweden",
        "Casino",
        "Daily",
        1.35,
        ("APEX", "NTBR", "BLPN"),
    ),
    (
        "orchidplay.net",
        "ORCH",
        "Night Orchid",
        "NTOC",
        "Core Growth",
        "DACH",
        "Germany",
        "Casino",
        "Daily",
        1.25,
        ("RIVG", "GLDN", "RDMS", "IRLF"),
    ),
    (
        "finchcasino.io",
        "FNCH",
        "Copper Finch",
        "CPRF",
        "Core Growth",
        "DACH",
        "Austria",
        "Casino",
        "Daily",
        0.95,
        ("APEX", "OAKS", "IRLF"),
    ),
    (
        "harborluck.com",
        "HARB",
        "Silver Harbor",
        "SLVH",
        "North Hub",
        "Nordics",
        "Norway",
        "Casino",
        "Daily",
        1.10,
        ("NTBR", "BLPN", "GLDN"),
    ),
    (
        "northspin.io",
        "NSPN",
        "Ember Wheel",
        "EMBW",
        "North Hub",
        "Nordics",
        "Denmark",
        "Sports",
        "Daily",
        0.88,
        ("APEX", "RIVG"),
    ),
    (
        "palmwheel.net",
        "PLMW",
        "Night Orchid",
        "NTOC",
        "New Markets",
        "LATAM",
        "Brazil",
        "Casino",
        "Daily",
        1.05,
        ("RDMS", "IRLF", "OAKS", "GLDN"),
    ),
    (
        "duskace.com",
        "DACE",
        "Copper Finch",
        "CPRF",
        "New Markets",
        "LATAM",
        "Mexico",
        "Casino",
        "Weekly",
        0.72,
        ("BLPN", "NTBR", "APEX"),
    ),
    (
        "riverodds.uk",
        "RVOD",
        "Silver Harbor",
        "SLVH",
        "South Hub",
        "UKI",
        "United Kingdom",
        "Sports",
        "Daily",
        0.90,
        ("APEX", "RIVG", "OAKS"),
    ),
    (
        "oakandace.com",
        "OACE",
        "Copper Finch",
        "CPRF",
        "South Hub",
        "UKI",
        "Ireland",
        "Casino",
        "Daily",
        0.68,
        ("GLDN", "IRLF"),
    ),
    (
        "bluepine.bet",
        "BPPN",
        "Ember Wheel",
        "EMBW",
        "Core Growth",
        "DACH",
        "Switzerland",
        "Casino",
        "Daily",
        0.80,
        ("BLPN", "NTBR", "RDMS"),
    ),
    (
        "mesaplay.mx",
        "MSPL",
        "Night Orchid",
        "NTOC",
        "New Markets",
        "LATAM",
        "Mexico",
        "Sports",
        "Weekly",
        0.60,
        ("RDMS", "APEX"),
    ),
    (
        "goldline.fi",
        "GLFI",
        "Silver Harbor",
        "SLVH",
        "North Hub",
        "Nordics",
        "Finland",
        "Casino",
        "Daily",
        0.92,
        ("GLDN", "OAKS", "RIVG"),
    ),
    (
        "nightbridge.de",
        "NTDE",
        "Night Orchid",
        "NTOC",
        "Core Growth",
        "DACH",
        "Germany",
        "Bingo",
        "Weekly",
        0.45,
        ("NTBR", "IRLF"),
    ),
    (
        "redmesa.es",
        "RMES",
        "Copper Finch",
        "CPRF",
        "South Hub",
        "Iberia",
        "Spain",
        "Casino",
        "Daily",
        0.77,
        ("RDMS", "BLPN", "APEX"),
    ),
    (
        "ironleaf.nl",
        "IRNL",
        "Ember Wheel",
        "EMBW",
        "South Hub",
        "Benelux",
        "Netherlands",
        "Casino",
        "Daily",
        0.70,
        ("IRLF", "GLDN", "OAKS"),
    ),
    (
        "apexhall.com",
        "AXHL",
        "Night Orchid",
        "NTOC",
        "New Markets",
        "LATAM",
        "Brazil",
        "Bingo",
        "Weekly",
        0.40,
        ("APEX", "RIVG"),
    ),
    (
        "stakeoak.com",
        "STOK",
        "Copper Finch",
        "CPRF",
        "South Hub",
        "UKI",
        "United Kingdom",
        "Casino",
        "Daily",
        0.58,
        ("OAKS", "NTBR"),
    ),
)
SITES = tuple(Site(*row) for row in _SITE_ROWS)  # type: ignore[arg-type]

SITEMAPS = ("Homepage", "Reviews", "Comparison", "Bonuses")
SITEMAP_WEIGHTS = (0.46, 0.28, 0.16, 0.10)


def dates() -> list[date]:
    out: list[date] = []
    current = START
    while current <= END:
        out.append(current)
        current += timedelta(days=1)
    return out


def _dow_factor(day: date) -> float:
    # Mild weekend dip so calendar-day comparisons (1st–3rd) are not
    # dominated by Sat/Sun when those dates fall on a weekend.
    return (1.04, 1.06, 1.02, 1.00, 0.96, 0.88, 0.84)[day.weekday()]


def _month_factors(day: date) -> tuple[float, float, float, float]:
    """click, signup, ftd-given-signup, cpa-per-ftd multipliers.

    June is a quiet baseline, July builds, August is a signup promo,
    September is click-heavy with weaker conversion.
    """
    if day.month == 6:
        return 0.92, 0.96, 1.00, 0.98
    if day.month == 7:
        return 1.04, 1.10, 1.02, 1.04
    if day.month == 8:
        return 0.94, 1.48, 1.06, 1.16
    if day.month == 9:
        return 1.16, 0.70, 0.96, 0.90
    return 1.0, 1.0, 1.0, 1.0


def _bounded_int(rng: random.Random, mean: float, lo: int = 0) -> int:
    if mean <= 0:
        return lo
    drawn = int(round(rng.gauss(mean, max(mean * 0.28, 0.6))))
    return max(lo, drawn)


def _money(rng: random.Random, mean: float) -> Decimal:
    if mean <= 0:
        return Decimal("0.00")
    cents = max(0, int(round(rng.gauss(mean, mean * 0.22) * 100)))
    return Decimal(cents) / Decimal(100)


def _choose_sitemaps(rng: random.Random, site_weight: float) -> tuple[str, ...]:
    primary = rng.choices(SITEMAPS, weights=SITEMAP_WEIGHTS, k=1)[0]
    # Heavier sites often split volume across a second page zone.
    if site_weight >= 1.0 and rng.random() < 0.45:
        second = rng.choice([s for s in SITEMAPS if s != primary])
        return (primary, second)
    return (primary,)


def generate_rows() -> list[tuple[object, ...]]:
    """
    Every row of the table, in ``COLUMNS`` order, from ``SEED``. Pure and repeatable.
    """
    rng = random.Random(SEED)
    rows: list[tuple[object, ...]] = []
    seq = 0
    for day in dates():
        click_m, signup_m, ftd_m, cpa_m = _month_factors(day)
        dow = _dow_factor(day)
        for site in SITES:
            for op_tag in site.operator_tags:
                zones = _choose_sitemaps(rng, site.weight)
                zone_share = [0.72, 0.28][: len(zones)]
                for zone, share in zip(zones, zone_share, strict=True):
                    seq += 1
                    is_manual = rng.random() < 0.035
                    source = (
                        "manual"
                        if is_manual
                        else rng.choice(("tracker", "tracker", "tracker", "import"))
                    )
                    mean_clicks = 82.0 * site.weight * dow * click_m * share
                    clicks = _bounded_int(rng, mean_clicks, lo=0)
                    sessions = _bounded_int(
                        rng, clicks * rng.uniform(1.08, 1.32), lo=clicks
                    )
                    ga4_clicks = min(
                        clicks,
                        _bounded_int(rng, clicks * rng.uniform(0.82, 0.94), lo=0),
                    )
                    signups = min(
                        ga4_clicks,
                        _bounded_int(rng, ga4_clicks * 0.125 * signup_m, lo=0),
                    )
                    ftd = min(
                        signups,
                        _bounded_int(rng, signups * 0.64 * ftd_m, lo=0),
                    )
                    cpa = _money(rng, ftd * 230.0 * cpa_m)
                    rs = _money(rng, ftd * 295.0)
                    sls = (
                        _money(rng, ftd * 12.0)
                        if rng.random() < 0.06
                        else Decimal("0.00")
                    )
                    adj = Decimal("0.00")
                    if rng.random() < 0.08:
                        adj = Decimal(rng.randint(-40, 55))
                    row_id = str(
                        uuid.uuid5(
                            NAMESPACE,
                            f"{day.isoformat()}|{site.tag}|{op_tag}|{zone}|{seq}",
                        )
                    )
                    rows.append(
                        (
                            row_id,
                            day,
                            source,
                            site.squad,
                            site.franchise,
                            site.franchise_tag,
                            site.frequency,
                            site.region_main,
                            site.region,
                            site.url,
                            site.tag,
                            OPERATORS[op_tag],
                            op_tag,
                            site.vertical,
                            zone,
                            is_manual,
                            sessions,
                            clicks,
                            signups,
                            ftd,
                            cpa,
                            rs,
                            sls,
                            adj,
                            ga4_clicks,
                            CREATED_AT,
                            "seed",
                            None,
                            None,
                        )
                    )
    return rows


def quoted_relation(schema: str) -> str:
    """
    ``"schema"."gold.daily_kpis"``: the table's name is dotted, so it is always quoted.
    """
    return f'"{schema}"."{TABLE}"'


def create_table_sql(schema: str) -> str:
    """
    Idempotent DDL for the table and its indexes in ``schema``. Grants are the caller's
    job.
    """
    rel = quoted_relation(schema)
    return f"""
CREATE TABLE IF NOT EXISTS {rel} (
    id              text PRIMARY KEY,
    date            date NOT NULL,
    source          text,
    squad           text,
    franchise       text,
    franchise_tag   text,
    frequency       text,
    region_main     text,
    region          text,
    site            text,
    site_tag        text,
    operator        text,
    operator_tag    text,
    vertical        text,
    sitemap         text,
    is_manual       boolean NOT NULL DEFAULT false,
    sessions        bigint,
    clicks          bigint,
    signups         bigint,
    ftd             bigint,
    cpa             numeric(14, 2),
    rs              numeric(14, 2),
    sls             numeric(14, 2),
    adj             numeric(14, 2),
    ga4_clicks      bigint,
    created_at      timestamptz NOT NULL DEFAULT now(),
    created_by      text,
    updated_at      timestamptz,
    updated_by      text
);
CREATE INDEX IF NOT EXISTS idx_gold_daily_kpis_date ON {rel} (date);
CREATE INDEX IF NOT EXISTS idx_gold_daily_kpis_site ON {rel} (site);
CREATE INDEX IF NOT EXISTS idx_gold_daily_kpis_operator ON {rel} (operator);
CREATE INDEX IF NOT EXISTS idx_gold_daily_kpis_franchise ON {rel} (franchise);
CREATE INDEX IF NOT EXISTS idx_gold_daily_kpis_region ON {rel} (region);
CREATE INDEX IF NOT EXISTS idx_gold_daily_kpis_squad ON {rel} (squad);
CREATE INDEX IF NOT EXISTS idx_gold_daily_kpis_vertical ON {rel} (vertical);
COMMENT ON TABLE {rel} IS
  'Dummy affiliate daily KPIs (fictional properties). '
  'Grain: date × site × operator × sitemap.';
"""


def _canonical(value: object) -> str:
    """
    One value as text, the same whether it came from the generator or from Postgres.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "t" if value else "f"
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(UTC).isoformat()
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def rows_checksum(rows: Iterable[Sequence[object]]) -> str:
    """
    SHA-256 over the rows sorted by ``id``, each value canonicalised.

    Used to decide whether the built-in table must be reloaded: equal count and checksum
    means the rows are the generator's rows, whatever order the database returns them
    in.
    """
    digest = hashlib.sha256()
    for row in sorted(rows, key=lambda r: str(r[0])):
        digest.update("\x1f".join(_canonical(v) for v in row).encode("utf-8"))
        digest.update(b"\x1e")
    return digest.hexdigest()
