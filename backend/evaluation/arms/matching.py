from __future__ import annotations

import datetime
import math
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from backend.evaluation.arms.schema import AcceptedReference

MONTH_REGEX = re.compile(r"^\d{4}-\d{2}$")
YEAR_REGEX = re.compile(r"\b(19\d\d|20\d\d)\b")
MONTH_NAME_MAP = {
    "jan": "01",
    "january": "01",
    "feb": "02",
    "february": "02",
    "mar": "03",
    "march": "03",
    "apr": "04",
    "april": "04",
    "may": "05",
    "jun": "06",
    "june": "06",
    "jul": "07",
    "july": "07",
    "aug": "08",
    "august": "08",
    "sep": "09",
    "september": "09",
    "oct": "10",
    "october": "10",
    "nov": "11",
    "november": "11",
    "dec": "12",
    "december": "12",
}


@dataclass(frozen=True)
class MatchOutcome:
    passed: bool
    evidence: list[str] = field(default_factory=list)
    column_mapping: dict[str, str] = field(default_factory=dict)


def _to_decimal(val: Any) -> Decimal | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float, Decimal)):
        return Decimal(str(val))
    if isinstance(val, str):
        cleaned = val.strip().replace("$", "").replace(",", "")
        if cleaned.endswith("%"):
            try:
                return Decimal(cleaned[:-1]) / Decimal(100)
            except (InvalidOperation, ValueError):
                pass
        try:
            return Decimal(cleaned)
        except (InvalidOperation, ValueError):
            return None
    return None


def _values_close(
    expected: Any,
    actual: Any,
    *,
    rel_tol: float = 0.001,
    abs_floor: float = 1e-9,
    is_ratio: bool = False,
) -> bool:
    if isinstance(expected, bool) or isinstance(actual, bool):
        return expected is actual

    exp_dec = _to_decimal(expected)
    act_dec = _to_decimal(actual)

    if exp_dec is not None and act_dec is not None:
        exp_f = float(exp_dec)
        act_f = float(act_dec)
        if math.isclose(exp_f, act_f, rel_tol=rel_tol, abs_tol=abs_floor):
            return True
        if is_ratio:
            if math.isclose(exp_f * 100.0, act_f, rel_tol=rel_tol, abs_tol=abs_floor):
                return True
            if math.isclose(exp_f, act_f * 100.0, rel_tol=rel_tol, abs_tol=abs_floor):
                return True
        return False

    return str(expected).strip().casefold() == str(actual).strip().casefold()


def _normalize_key(val: Any, is_month: bool = False) -> str:
    if val is None:
        return ""
    if isinstance(val, (datetime.date, datetime.datetime)):
        if is_month:
            return val.strftime("%Y-%m")
        return str(val)

    s = str(val).strip()
    # A date truncated to midnight is the same key as the bare date.
    midnight = re.fullmatch(
        r"(\d{4}-\d{2}-\d{2})[T ]00:00:00(?:\.0+)?(?:Z|[+-]00:?00)?", s
    )
    if midnight:
        s = midnight.group(1)
    if is_month:
        # Check standard YYYY-MM or YYYY-MM-DD
        m = re.match(r"^(\d{4})-(\d{2})(?:-\d{2})?", s)
        if m:
            return f"{m.group(1)}-{m.group(2)}"
        # Check month names and year: e.g., "Jul 2026", "July 2026", "2026 July"
        year_match = YEAR_REGEX.search(s)
        if year_match:
            year = year_match.group(1)
            words = re.findall(r"[A-Za-z]+", s)
            for w in words:
                month_num = MONTH_NAME_MAP.get(w.lower())
                if month_num:
                    return f"{year}-{month_num}"
    return s.casefold()


def match_result(
    rows: list[dict[str, Any]],
    ref: AcceptedReference,
) -> MatchOutcome:
    evidence: list[str] = []
    if not ref.rows:
        if not rows:
            return MatchOutcome(
                passed=True, evidence=["both expected and observed empty"]
            )
        return MatchOutcome(
            passed=False, evidence=["expected empty result but observed rows"]
        )

    if not rows:
        return MatchOutcome(passed=False, evidence=["observed result is empty"])

    # Single-row refs (key_column is None)
    if ref.key_column is None:
        if len(rows) != 1:
            return MatchOutcome(
                passed=False,
                evidence=[f"expected single row result, observed {len(rows)} rows"],
            )
        obs_row = rows[0]
        ref_row = ref.rows[0]
        value_cols = ref.value_columns or list(ref_row.keys())

        # Candidate observed columns
        obs_cols = list(obs_row.keys())
        # Try to find a distinct mapping from each v_col in value_cols to an obs_col
        # For each v_col, list matching obs_cols
        col_matches: dict[str, list[str]] = {}
        for v_col in value_cols:
            is_ratio = v_col in ref.ratio_columns
            exp_val = ref_row[v_col]
            matching_obs = [
                oc
                for oc in obs_cols
                if _values_close(exp_val, obs_row[oc], is_ratio=is_ratio)
            ]
            col_matches[v_col] = matching_obs

        # Find distinct mapping
        distinct_mapping = _find_distinct_mapping(value_cols, col_matches)
        if distinct_mapping is None:
            failed_cols = [vc for vc, matches in col_matches.items() if not matches]
            return MatchOutcome(
                passed=False,
                evidence=[
                    f"failed to map reference columns {value_cols} "
                    "to distinct observed columns",
                    f"unmatched columns: {failed_cols}",
                    f"available matches: {col_matches}",
                ],
            )

        mapping_str = ", ".join(f"{k}->{v}" for k, v in distinct_mapping.items())
        evidence.append(f"single row matched: {mapping_str}")
        return MatchOutcome(
            passed=True, evidence=evidence, column_mapping=distinct_mapping
        )

    # Keyed refs (key_column is not None)
    is_month = any(
        isinstance(r.get(ref.key_column), str)
        and bool(MONTH_REGEX.match(str(r.get(ref.key_column)).strip()))
        for r in ref.rows
    )

    ref_keys = [
        _normalize_key(r.get(ref.key_column), is_month=is_month) for r in ref.rows
    ]
    ref_key_set = set(ref_keys)

    # (1) Find an observed column holding the keys
    all_obs_cols = list(rows[0].keys()) if rows else []
    exact_key_cols: list[str] = []
    subset_key_cols: list[str] = []

    for c in all_obs_cols:
        obs_col_keys = [_normalize_key(r.get(c), is_month=is_month) for r in rows]
        obs_key_set = set(obs_col_keys)
        if obs_key_set == ref_key_set:
            exact_key_cols.append(c)
        elif ref_key_set.issubset(obs_key_set):
            subset_key_cols.append(c)

    candidate_key_cols = exact_key_cols or subset_key_cols
    if not candidate_key_cols and len(rows) == 1:
        # A pivot can express keyed periods as distinct columns in one row.
        value_cols = ref.value_columns or [
            c for c in ref.rows[0] if c != ref.key_column
        ]
        slots = {
            f"{i}:{col}": (r[col], col in ref.ratio_columns)
            for i, r in enumerate(ref.rows)
            for col in value_cols
        }
        matches = {
            slot: [
                c
                for c, value in rows[0].items()
                if _values_close(expected, value, is_ratio=ratio)
            ]
            for slot, (expected, ratio) in slots.items()
        }
        mapping = _find_distinct_mapping(list(slots), matches)
        if mapping is not None:
            # These columns express derived comparisons rather than extra periods.
            derived_names = ("change", "delta", "pct", "diff", "growth")
            extra_periods = [
                c
                for c, value in rows[0].items()
                if c not in mapping.values()
                and _to_decimal(value) is not None
                and not any(name in c.casefold() for name in derived_names)
            ]
            if ref.exact_keys and extra_periods:
                return MatchOutcome(
                    False, [f"extra period columns: {extra_periods}"], mapping
                )
            return MatchOutcome(True, [f"wide row matched: {mapping}"], mapping)
    if not candidate_key_cols:
        return MatchOutcome(
            passed=False,
            evidence=[f"no column holds the keys {sorted(ref_key_set)}"],
        )

    # Try each candidate key column
    for key_col in candidate_key_cols:
        if ref.exact_keys:
            extra = {
                _normalize_key(r.get(key_col), is_month=is_month) for r in rows
            } - ref_key_set
            # A total row ("Total", "All squads", a ROLLUP NULL) is what the
            # instructions ask for, not an extra group: it passes when its
            # values are the sums of the reference rows.
            extra -= {
                _normalize_key(r.get(key_col), is_month=is_month)
                for r in rows
                if _is_total_row(r, ref)
            }
            if extra:
                evidence.append(f"extra keys: {sorted(extra)}")
                continue
        # Check order if required
        if ref.ordered:
            obs_key_order = [
                _normalize_key(r.get(key_col), is_month=is_month)
                for r in rows
                if _normalize_key(r.get(key_col), is_month=is_month) in ref_key_set
            ]
            if obs_key_order != ref_keys:
                evidence.append(
                    f"column '{key_col}' key order mismatch: "
                    f"expected {ref_keys}, got {obs_key_order}"
                )
                continue

        # Map key -> obs_row (first occurrence for that key)
        key_to_obs_row: dict[str, dict[str, Any]] = {}
        for r in rows:
            k = _normalize_key(r.get(key_col), is_month=is_month)
            if k in ref_key_set and k not in key_to_obs_row:
                key_to_obs_row[k] = r

        # Value columns to match
        value_cols = ref.value_columns or [
            c for c in ref.rows[0].keys() if c != ref.key_column
        ]
        remaining_obs_cols = [c for c in all_obs_cols if c != key_col]

        # For each v_col, find all candidate obs_cols that match for ALL ref rows
        col_matches = {}
        for v_col in value_cols:
            is_ratio = v_col in ref.ratio_columns
            valid_for_all: list[str] = []
            for oc in remaining_obs_cols:
                all_match = True
                for ref_row in ref.rows:
                    k = _normalize_key(ref_row.get(ref.key_column), is_month=is_month)
                    obs_r = key_to_obs_row.get(k)
                    if obs_r is None or not _values_close(
                        ref_row[v_col], obs_r.get(oc), is_ratio=is_ratio
                    ):
                        all_match = False
                        break
                if all_match:
                    valid_for_all.append(oc)
            col_matches[v_col] = valid_for_all

        distinct_mapping = _find_distinct_mapping(value_cols, col_matches)
        if distinct_mapping is not None:
            mapping_str = ", ".join(f"{k}->{v}" for k, v in distinct_mapping.items())
            return MatchOutcome(
                passed=True,
                evidence=[f"matched key column '{key_col}' and values: {mapping_str}"],
                column_mapping={ref.key_column: key_col, **distinct_mapping},
            )
        else:
            evidence.append(
                f"key column '{key_col}' found but could not map "
                f"distinct value columns: {col_matches}"
            )

    long_format = _match_long_format(rows, ref, candidate_key_cols, is_month)
    if long_format is not None:
        return long_format

    return MatchOutcome(
        passed=False,
        evidence=evidence
        or ["no candidate key column satisfied all value constraints"],
    )


MAX_LONG_FORMAT_PARTITIONS = 24


def _partition_value(value: Any) -> str:
    return _normalize_key(value, is_month=True)


def _match_long_format(
    rows: list[dict[str, Any]],
    ref: AcceptedReference,
    key_columns: list[str],
    is_month: bool,
) -> MatchOutcome | None:
    """Match a long-format result (one row per key per period) to a keyed ref.

    A wide reference holds one row per key. A result that carries the same key
    once per period (squad x month) has the right values but repeats each key,
    so first-row-wins pairing reads the wrong period. Pivot the result by
    slicing it on another column: when the rows of one value of that column hold
    each reference key at most once and match the reference, the result holds
    exactly the reference values. Wrong values match no slice and still fail.
    """
    if not ref.key_column:
        return None
    ref_key_set = {
        _normalize_key(r.get(ref.key_column), is_month=is_month) for r in ref.rows
    }
    for key_col in key_columns:
        keys = [
            _normalize_key(r.get(key_col), is_month=is_month)
            for r in rows
            if _normalize_key(r.get(key_col), is_month=is_month) in ref_key_set
        ]
        if len(keys) == len(set(keys)):
            continue  # not long format; the direct match already decided
        for column in rows[0]:
            if column == key_col:
                continue
            groups: dict[str, list[dict[str, Any]]] = {}
            for r in rows:
                groups.setdefault(_partition_value(r.get(column)), []).append(r)
            if not 2 <= len(groups) <= MAX_LONG_FORMAT_PARTITIONS:
                continue
            for group_value, group_rows in groups.items():
                if len(group_rows) >= len(rows):
                    continue
                outcome = match_result(group_rows, ref)
                if outcome.passed:
                    return MatchOutcome(
                        passed=True,
                        evidence=[
                            f"long format: rows with {column}={group_value!r} "
                            f"matched ({'; '.join(outcome.evidence)})"
                        ],
                        column_mapping=outcome.column_mapping,
                    )
    return None


def _is_total_row(row: dict[str, Any], ref: Any) -> bool:
    """True when `row` holds the totals of the reference rows.

    Every additive (non-ratio) value column of the reference must have its sum
    somewhere in the row. A reference with no additive column has no total row.
    """
    additive = [
        col for col in (ref.value_columns or []) if col not in ref.ratio_columns
    ]
    if not additive or not ref.rows:
        return False
    for col in additive:
        total = Decimal(0)
        for r in ref.rows:
            value = _to_decimal(r.get(col))
            if value is None:
                return False
            total += value
        if not any(_values_close(total, actual) for actual in row.values()):
            return False
    return True


def _find_distinct_mapping(
    ref_cols: list[str],
    col_matches: dict[str, list[str]],
) -> dict[str, str] | None:
    """Find a 1-to-1 mapping from ref_cols to distinct observed columns."""
    if not ref_cols:
        return {}

    mapping: dict[str, str] = {}
    used: set[str] = set()

    def backtrack(idx: int) -> bool:
        if idx == len(ref_cols):
            return True
        col = ref_cols[idx]
        for candidate in col_matches.get(col, []):
            if candidate not in used:
                used.add(candidate)
                mapping[col] = candidate
                if backtrack(idx + 1):
                    return True
                used.remove(candidate)
                del mapping[col]
        return False

    if backtrack(0):
        return mapping
    return None
