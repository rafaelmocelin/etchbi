from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from backend.evaluation.arms.matching import (
    _find_distinct_mapping,
    _is_total_row,
    _normalize_key,
    _to_decimal,
    match_result,
)
from backend.evaluation.arms.schema import (
    ArmObservation,
    ArmScenario,
    CaseScore,
    ExecutedResult,
    ItemScore,
    ProseValuesPresentCheck,
    RowCountCheck,
    RowOrderCheck,
    ViewCountCheck,
    WindowedResult,
)
from backend.evaluation.arms.windowing import rows_equivalent
from backend.query.additive_columns import share_ratio_columns
from backend.query.output_ratios import ratio_output_columns
from backend.widgets.placements import strip_placements

NUMBER_WORD_MAP = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}

SUFFIX_MULTIPLIERS = {
    "k": 1e3,
    "thousand": 1e3,
    "m": 1e6,
    "million": 1e6,
    "b": 1e9,
    "billion": 1e9,
}

# Use the same unit at extraction and comparison. A word boundary before
# the unit would treat a compact claim such as "1.5pp" as a plain number.
_RATE_SUFFIX = (
    r"(?:%(?!\w)|(?i:-?percentage(?:\s+|-)points?|percent|pp|pts?|points?)\b)"
)

MONTH_NAMES = {
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
    "jan",
    "feb",
    "mar",
    "apr",
    "jun",
    "jul",
    "aug",
    "sep",
    "oct",
    "nov",
    "dec",
}


def _clean_markdown(text: str) -> str:
    # Remove markdown header markers (#), list bullets (*, -, +)
    # But leave list numbers like '1.' so we can detect them
    return text


def extract_prose_numbers(text: str) -> list[tuple[float, str]]:
    """Extract numeric claims from prose, returning (number_value, raw_string).

    Excludes:
    - Years 1900-2100
    - Day-of-month numbers in dates (e.g. 'August 31', '31st of August')
    - List item numbers (e.g. '1.', '2.', '(1)', '(2)')
    """
    # A placed visual's id (`[[visual:by-site]]`) is not a figure the text states.
    text = strip_placements(text)
    if not text:
        return []

    # First, mask out ISO dates and date ranges to avoid picking up date numbers
    # e.g. 2026-06-01 to 2026-09-04
    masked_text = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", " DATE ", text)
    masked_text = re.sub(r"\b\d{4}-\d{2}\b", " MONTH ", masked_text)

    masked_text = re.sub(
        rf"\b(?:{'|'.join(MONTH_NAMES)})\s+\d{{1,2}}\s*[–—-]\s*\d{{1,2}}\b",
        " DATE ",
        masked_text,
        flags=re.IGNORECASE,
    )
    masked_text = re.sub(
        rf"\b\d{{1,2}}\s*[–—-]\s*\d{{1,2}}\s+(?:{'|'.join(MONTH_NAMES)})\b",
        " DATE ",
        masked_text,
        flags=re.IGNORECASE,
    )
    # The hyphens in a prose ratio are separators, not negative signs.
    masked_text = re.sub(r"(?<=\d)-to-1\b", " to UNIT ", masked_text)
    masked_text = re.sub(r"#\d+\b", " RANK ", masked_text)
    # "The top 3 operators": how many groups the question names, not a figure.
    masked_text = re.sub(
        r"\b(top|bottom)\s+\d+\b", r"\1 RANKCOUNT", masked_text, flags=re.IGNORECASE
    )
    masked_text = re.sub(r"\bQ[1-4]\b", " QUARTER ", masked_text, flags=re.IGNORECASE)
    masked_text = re.sub(r"(?m)^\s*\|\s*\d+\s*\|", "| RANK |", masked_text)

    # Mask date phrases like 'August 2026', 'August 31, 2026', '31st August'
    month_pattern = "|".join(MONTH_NAMES)
    masked_text = re.sub(
        rf"\b(?:{month_pattern})\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?\b",
        " DATE ",
        masked_text,
        flags=re.IGNORECASE,
    )
    masked_text = re.sub(
        rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:{month_pattern})(?:,?\s+\d{{4}})?\b",
        " DATE ",
        masked_text,
        flags=re.IGNORECASE,
    )
    masked_text = re.sub(
        rf"\b(?:{month_pattern})\s+\d{{4}}\b",
        " DATE ",
        masked_text,
        flags=re.IGNORECASE,
    )

    # Mask calendar time spans: e.g. "30 days", "31 days", "12 weeks",
    # "6 months", "3 quarters", "2 years"
    masked_text = re.sub(
        r"\b\d+\s+(?:days?|weeks?|months?|quarters?|years?)\b",
        " TIMESPAN ",
        masked_text,
        flags=re.IGNORECASE,
    )

    # Mask list item markers: lines beginning with '1.' or '(1)'
    masked_text = re.sub(r"(?:^|\n)\s*\(?\d+\)?[.)]\s+", " LISTITEM ", masked_text)
    masked_text = re.sub(r"\(\d+\)", " LISTITEM ", masked_text)

    results: list[tuple[float, str]] = []

    # Regex for currency / numbers with possible suffix or percent
    # e.g. $1.12M, 1,123,612.79, 69.2%, 30.7%
    pattern = re.compile(
        r"(?<![\w-])(?P<presign>[+-](?=[\$€£]))?(?:[\$€£])?\s*([+-]?\d+(?:,\d{3})*(?:\.\d+)?)"
        rf"\s*({_RATE_SUFFIX}|(?:[kKmMbB]|million|billion|thousand)\b)?"
    )

    for match in pattern.finditer(masked_text):
        raw_num = match.group(2).replace(",", "")
        if match.group("presign") == "-" and not raw_num.startswith(("-", "+")):
            # "-$35,108.00": the minus sits before the currency symbol.
            raw_num = "-" + raw_num
        raw_suffix = (match.group(3) or "").lower()
        full_match = match.group(0).strip()
        if masked_text[match.end() :].startswith("+"):
            full_match += "+"

        try:
            val = float(raw_num)
        except ValueError:
            continue

        if raw_suffix in SUFFIX_MULTIPLIERS:
            val *= SUFFIX_MULTIPLIERS[raw_suffix]
        elif raw_suffix == "%":
            # Keep val as percentage number (e.g. 69.2)
            pass

        # Exclude calendar years 1900-2100 if integer without decimals, suffixes,
        # or thousands separators ("2,000" is a count, not a year).
        if (
            1900 <= val <= 2100
            and val == int(val)
            and not raw_suffix
            and "$" not in full_match
            and "," not in match.group(2)
        ):
            continue

        results.append((val, full_match))

    # Also handle word numbers with multiplier: e.g. "three million", "two billion"
    word_pattern = re.compile(
        r"\b(zero|one|two|three|four|five|six|seven|eight|nine|ten)\s+(million|billion|thousand)\b",
        flags=re.IGNORECASE,
    )
    for match in word_pattern.finditer(masked_text):
        w_num = match.group(1).lower()
        w_mult = match.group(2).lower()
        base = NUMBER_WORD_MAP.get(w_num, 0)
        mult = SUFFIX_MULTIPLIERS.get(w_mult, 1)
        results.append((float(base * mult), match.group(0)))

    return results


def _get_executed_numbers(executed_results: list[ExecutedResult]) -> set[float]:
    numbers: set[float] = set()
    for res in executed_results:
        for r in res.rows:
            for v in r.values():
                if isinstance(v, bool) or v is None:
                    continue
                if isinstance(v, (int, float, Decimal)):
                    numbers.add(float(v))
                elif isinstance(v, str):
                    cleaned = v.strip().replace("$", "").replace(",", "")
                    if cleaned.endswith("%"):
                        cleaned = cleaned[:-1]
                    try:
                        numbers.add(float(cleaned))
                    except ValueError:
                        pass
    return numbers


def _answer_results(
    observation: ArmObservation, results: list[ExecutedResult]
) -> list[ExecutedResult]:
    if observation.designated_sql:
        selected = [
            result
            for sql in observation.designated_sql
            for result in results
            if result.sql == sql
        ]
        return selected
    return results


def _check_result_matches_reference(
    scenario: ArmScenario,
    observation: ArmObservation,
    executed_results: list[ExecutedResult],
) -> tuple[bool, list[str]]:
    evidence: list[str] = []
    executed_results = _answer_results(observation, executed_results)
    if scenario.kind == "question":
        if not executed_results or not executed_results[0].rows:
            # Check if empty is expected
            if any(len(ref.rows) == 0 for ref in scenario.accepted_references):
                return True, ["empty result matches empty reference"]
            return False, ["no executed result rows to match"]

        obs_rows = executed_results[0].rows
        for ref in scenario.accepted_references:
            outcome = match_result(obs_rows, ref)
            if outcome.passed:
                return True, [
                    f"matched reference '{ref.label}': {'; '.join(outcome.evidence)}"
                ]
            evidence.append(f"ref '{ref.label}' failed: {'; '.join(outcome.evidence)}")
        return False, evidence

    # Report scenario
    if not scenario.views:
        return True, ["report has no view references"]

    if len(executed_results) < len(scenario.views):
        exp_n = len(scenario.views)
        act_n = len(executed_results)
        return False, [f"expected {exp_n} views, but only {act_n} queries executed"]

    # Find a complete distinct assignment; greedy pairing can strand a later view.
    candidates = {
        str(i): [
            str(j)
            for j, res in enumerate(executed_results)
            if res.error is None
            and any(
                match_result(res.rows, ref).passed for ref in view.accepted_references
            )
        ]
        for i, view in enumerate(scenario.views)
    }
    mapping = _find_distinct_mapping(list(candidates), candidates)
    if mapping is None:
        return False, [f"views cannot be paired to distinct results: {candidates}"]
    return True, [
        f"view '{scenario.views[int(i)].view_id}' matched query {j}"
        for i, j in mapping.items()
    ]


def _without_total_row(
    rows: list[dict[str, Any]], scenario: ArmScenario
) -> list[dict[str, Any]]:
    """The rows without one total row, when the result carries one.

    The instructions ask for a total row when it means something, and reference
    matching already accepts one (`_is_total_row`); counting or ordering it as a
    group would fail a correct answer. A result whose only row is the total
    keeps it: there are no groups to set it apart from. So does a result where
    several rows hold the totals: that is a `SUM(...) OVER ()` column on every
    row, not a total row.
    """
    if len(rows) < 2:
        return rows
    totals = [
        index
        for index, row in enumerate(rows)
        if any(_is_total_row(row, ref) for ref in scenario.accepted_references)
    ]
    if len(totals) != 1:
        return rows
    index = totals[0]
    return rows[:index] + rows[index + 1 :]


def _check_row_order(
    check: RowOrderCheck,
    scenario: ArmScenario,
    executed_results: list[ExecutedResult],
) -> tuple[bool, list[str]]:
    if not executed_results or not executed_results[0].rows:
        return False, ["no rows to check order"]

    rows = _without_total_row(executed_results[0].rows, scenario)
    target_col = None
    for ref in scenario.accepted_references:
        outcome = match_result(rows, ref)
        if outcome.passed and check.column in outcome.column_mapping:
            target_col = outcome.column_mapping[check.column]
            break
    if target_col is None:
        target_col = next(
            (c for c in rows[0] if c.casefold() == check.column.casefold()), None
        )

    if target_col is None:
        cols_repr = repr(list(rows[0].keys()))
        return False, [
            f"column '{check.column}' not found in result columns {cols_repr}"
        ]

    values: list[float] = []
    for r in rows:
        val = r.get(target_col)
        if val is None:
            continue
        try:
            values.append(
                float(str(val).replace("$", "").replace(",", "").replace("%", ""))
            )
        except ValueError:
            return False, [f"column '{target_col}' has non-numeric value '{val}'"]

    if check.direction == "desc":
        ordered = all(values[i] >= values[i + 1] - 1e-9 for i in range(len(values) - 1))
    else:
        ordered = all(values[i] <= values[i + 1] + 1e-9 for i in range(len(values) - 1))

    if ordered:
        return True, [f"column '{target_col}' sorted {check.direction}"]
    return False, [
        f"column '{target_col}' values not in {check.direction} order: {values[:5]}..."
    ]


def _check_prose_values_present(
    check: ProseValuesPresentCheck,
    answer_text: str | None,
) -> tuple[bool, list[str]]:
    if not answer_text or not answer_text.strip():
        return False, ["no answer text provided"]

    found_numbers = extract_prose_numbers(answer_text)
    evidence: list[str] = []
    all_passed = True

    for spec in check.values:
        matched = False
        for num, _raw in found_numbers:
            # Check direct match
            if math.isclose(num, spec.value, rel_tol=spec.tolerance_rel, abs_tol=1e-6):
                matched = True
                break
            # Check percentage forms: e.g. 0.3073 vs 30.73
            if math.isclose(
                num * 100.0, spec.value, rel_tol=spec.tolerance_rel, abs_tol=1e-6
            ):
                matched = True
                break
            if math.isclose(
                num, spec.value * 100.0, rel_tol=spec.tolerance_rel, abs_tol=1e-6
            ):
                matched = True
                break

        if matched:
            evidence.append(f"value {spec.value} found in prose")
        else:
            all_passed = False
            found_summary = [n for n, _ in found_numbers]
            evidence.append(
                f"value {spec.value} (tol={spec.tolerance_rel}) NOT found in prose. "
                f"Found: {found_summary}"
            )

    return all_passed, evidence


@dataclass(frozen=True)
class _GroundingPools:
    """The numbers an answer may state, split by how they relate to the rows.

    `direct` are values that appear in a result cell. `derived` are values
    computed from cells (differences, sums, ratios, totals, means) and `percent`
    the share / percent-change / point-gap values among them.
    """

    direct: frozenset[float]
    derived: frozenset[float]
    percent: frozenset[float]

    @property
    def valid(self) -> set[float]:
        return set(self.direct) | set(self.derived) | set(self.percent)


def _grounding_pools(executed_results: list[ExecutedResult]) -> _GroundingPools:
    direct = _get_executed_numbers(executed_results)
    valid_numbers: set[float] = set()
    percent_values: set[float] = set()
    # Per result: the values that can be a part, and the wholes (the cells of
    # a one-row result) a part of another result can be a share of ("the top
    # 10 sites earned 77.8% of the month's total").
    parts_by_result: list[list[float]] = []
    wholes_by_result: list[list[float]] = []
    for res in executed_results:
        rows = [
            row
            for row in res.rows
            if str(row.get("row_role", "")).lower()
            not in {"subtotal", "total", "grand_total"}
        ]
        columns = (
            {
                column: [
                    float(value)
                    for row in rows
                    if (value := _to_decimal(row.get(column))) is not None
                ]
                for column in rows[0]
                if rows
            }
            if rows
            else {}
        )
        rates = {c.casefold() for c in ratio_output_columns(res.sql)}
        # A share of the whole (`x / SUM(x) OVER ()`) adds up over the returned
        # rows: their sum is the rows' combined share, which EtchBI hands the
        # model with the totals ("the top 3 brought 46.1%").
        shares = share_ratio_columns(res.sql)
        for column, vals in columns.items():
            if column.casefold() in shares and 2 <= len(vals) <= 80:
                combined = sum(vals)
                percent_values.update((combined, combined * 100))
        totals = []
        for column, vals in columns.items():
            if 2 <= len(vals) <= 80 and column.casefold() not in rates:
                total = sum(vals)
                totals.append(total)
                valid_numbers.update((total, total / len(vals)))
                if abs(total) > 1e-9:
                    percent_values.update(value / total * 100 for value in vals)
                    # Shares of one total add up to 100%.
                    percent_values.add(100.0)
        for a in totals[:80]:
            for b in totals[:80]:
                if a != b and abs(b) > 1e-9:
                    percent_values.add(a / b * 100)
        cells = [
            (i, column, float(value))
            for i, row in enumerate(rows)
            for column in row
            if (value := _to_decimal(row[column])) is not None
        ][:80]
        periods = {
            i: str(value)
            if re.match(r"^\d{4}-\d{2}", str(value))
            else _normalize_key(value, is_month=True)
            for i, row in enumerate(rows)
            for value in row.values()
            if re.fullmatch(
                r"\d{4}-\d{2}(?:-\d{2}(?:[T ].*)?)?",
                _normalize_key(value, is_month=True),
            )
        }
        is_single_row = len(rows) == 1
        parts_by_result.append([value for _, _, value in cells] + totals[:80])
        # Only an explicit total (a one-row result) is a whole for other
        # results; every column total would make most percentages match.
        wholes_by_result.append(
            [value for _, _, value in cells] if is_single_row else []
        )
        for i, column, a in cells:
            for j, other, b in cells:
                if i == j and column == other:
                    continue
                valid_numbers.update((a - b, abs(a - b)))
                col_is_rate = column.casefold() in rates
                other_is_rate = other.casefold() in rates
                if col_is_rate and other_is_rate:
                    gap = round(a * 100, 1) - round(b * 100, 1)
                    gap_direct = round(a - b, 1)
                    percent_values.update((gap, abs(gap), gap_direct, abs(gap_direct)))
                elif not col_is_rate and not other_is_rate and abs(b) > 1e-9:
                    valid_numbers.add(a + b)
                    valid_numbers.add(a / b)
                    percent_values.add(a / b * 100)
                    same_column = column.casefold() == other.casefold()
                    if is_single_row or (
                        same_column
                        and (
                            not periods
                            or (
                                i in periods
                                and j in periods
                                and periods[j] < periods[i]
                            )
                        )
                    ):
                        percent_values.update(
                            ((a - b) / b * 100, abs((a - b) / b * 100))
                        )
    for i, parts in enumerate(parts_by_result):
        for j, wholes in enumerate(wholes_by_result):
            if i == j:
                continue
            for whole in wholes:
                if whole <= 1e-9:
                    continue
                percent_values.update(
                    part / whole * 100 for part in parts if 0 < part <= whole
                )
    return _GroundingPools(
        direct=frozenset(direct),
        derived=frozenset(valid_numbers),
        percent=frozenset(percent_values),
    )


def _claim_grounded(
    num: float,
    raw: str,
    answer_text: str,
    valid_numbers: set[float] | frozenset[float],
    percent_values: set[float] | frozenset[float],
) -> bool:
    """Whether one stated number matches a pool value at its authored precision.

    The match is by magnitude: "Clicks fell 10.6%" is grounded by a result
    cell of -0.1065 and "revenue share fell -$36,835.25" by -36835.25, but so
    is "fell 10.6%" written with the sign dropped. Which way a figure moved is
    not this check's question (`comparison_direction_consistent` reads the
    direction); this one asks whether the figure exists in the turn's results
    at the precision the prose states it. A magnitude no result value or
    derivation of two result values reaches still fails.
    """
    # Compare at authored precision: 39% rounds a share, but 5,000 must
    # not match 4,989 just because a relative tolerance considers it close.
    displayed = re.search(r"([+-]?\d+(?:,\d{3})*(?:\.\d+)?)", raw)
    tolerance = 1e-6
    relative_tolerance = 0.005
    if displayed:
        numeric_text = displayed.group(1).replace(",", "")
        decimals = len(numeric_text.partition(".")[2])
        multiplier = next(
            (
                value
                for suffix, value in SUFFIX_MULTIPLIERS.items()
                if raw[displayed.end() :].strip().lower() == suffix
            ),
            1.0,
        )
        tolerance = 0.5 * 10 ** (-decimals) * multiplier
        relative_tolerance = 0.0
    explicit_percent = bool(re.search(_RATE_SUFFIX, raw))
    # Approximation applies at two significant digits of the stated number.
    claim_pos = answer_text.find(raw)
    context = answer_text[max(0, claim_pos - 48) : claim_pos] if claim_pos >= 0 else ""
    approximate_range = any(
        match.start() <= claim_pos < match.end()
        for match in re.finditer(
            r"[\d,]+\s*[–-]\s*[\d,]+\s+range\b", answer_text, re.IGNORECASE
        )
    )
    if (
        approximate_range
        or re.search(
            r"(?:roughly|about|around|approximately|~)\s*(?:[\d,]+\s*[–-]\s*)?$",
            context,
            re.IGNORECASE,
        )
    ) and num:
        tolerance = max(tolerance, 0.5 * 10 ** (math.floor(math.log10(abs(num))) - 1))
    magnitude = abs(num)
    for value in valid_numbers:
        v = abs(value)
        if (
            not explicit_percent
            or v > 1
            or value in percent_values
            or v in percent_values
        ) and math.isclose(magnitude, v, rel_tol=relative_tolerance, abs_tol=tolerance):
            return True
        # Percent / fraction equivalent, preserving displayed precision.
        if (
            explicit_percent
            and v <= 1
            and math.isclose(
                magnitude / 100.0, v, rel_tol=0.0, abs_tol=tolerance / 100.0
            )
        ):
            return True
    return False


def _check_prose_numbers_in_result(
    answer_text: str | None,
    executed_results: list[ExecutedResult],
    context_facts: dict[str, str] | None = None,
) -> tuple[bool, list[str]]:
    if not answer_text:
        return True, ["no prose to check"]

    prose_numbers = extract_prose_numbers(answer_text)
    if not prose_numbers:
        return True, ["no numeric claims in prose"]

    pools = _grounding_pools(executed_results)
    if not pools.direct:
        offending = [raw for _, raw in prose_numbers]
        return False, [f"invented numbers not in result: {offending}"]

    valid_numbers = pools.valid
    offending = [
        raw
        for num, raw in prose_numbers
        if not _claim_grounded(num, raw, answer_text, valid_numbers, pools.percent)
    ]

    if offending:
        return False, [
            f"prose contains numbers not in result or derivations: {offending}"
        ]
    return True, ["all prose numbers grounded in result"]


def _first_paragraph(answer_text: str | None) -> str:
    """The first markdown block before a blank line, skipping heading lines."""
    for block in re.split(r"\n\s*\n", (answer_text or "").strip()):
        lines = block.strip().splitlines()
        while lines and lines[0].lstrip().startswith("#"):
            lines.pop(0)
        if lines:
            return "\n".join(lines).strip()
    return ""


def _grounding_results(
    observation: ArmObservation, executed_results: list[ExecutedResult]
) -> list[ExecutedResult]:
    """Results prose may be grounded against: designated plus explored queries.

    A designated query appears once, as re-executed; an explored query with the
    same SQL is the model's capped view of it and adds nothing.
    """
    seen = {result.sql for result in executed_results}
    extra = []
    for result in observation.explored_results:
        if result.sql not in seen and not result.error:
            seen.add(result.sql)
            extra.append(result)
    return [*executed_results, *extra]


def _check_headline_has_context(
    answer_text: str | None,
    executed_results: list[ExecutedResult],
) -> tuple[bool | None, list[str]]:
    """The first paragraph puts its numbers next to something to compare with.

    Pass when it holds at least two distinct grounded numbers, each either a
    value in the result rows or a derivation of two result values (a
    difference, percent change, or point gap). A derivation is a comparison by
    construction, so "up $1.12M, or 30.7%" passes; a lone number does not. A
    headline that states no numbers has nothing to ground: not applicable.
    """
    paragraph = _first_paragraph(answer_text)
    if not paragraph:
        return False, ["no headline: the answer has no text"]
    claims = extract_prose_numbers(paragraph)
    if not claims:
        return None, ["headline states no numbers"]
    pools = _grounding_pools(executed_results)
    if not pools.direct:
        return False, ["no result values to ground the headline"]

    direct: list[float] = []
    derived: list[float] = []
    ungrounded: list[str] = []
    for num, raw in claims:
        if _claim_grounded(num, raw, paragraph, pools.direct, frozenset()):
            if not any(math.isclose(num, seen, rel_tol=1e-9) for seen in direct):
                direct.append(num)
        elif _claim_grounded(
            num, raw, paragraph, set(pools.derived) | set(pools.percent), pools.percent
        ):
            if not any(math.isclose(num, seen, rel_tol=1e-9) for seen in derived):
                derived.append(num)
        else:
            ungrounded.append(raw)
    evidence = [
        f"headline numbers in result: {direct}; derived from result: {derived}; "
        f"not grounded: {ungrounded}"
    ]
    if len(direct) + len(derived) >= 2:
        return True, evidence
    return False, [
        *evidence,
        "headline needs two grounded numbers (result values or derived comparisons)",
    ]


def _check_views_within_period(
    observation: ArmObservation,
    executed_results: list[ExecutedResult],
    windowed_results: list[WindowedResult] | None,
) -> tuple[bool, list[str]]:
    """Each view returns the same rows when the table is cut to the window."""
    sqls = [sql for sql in observation.designated_sql if sql]
    if not sqls:
        return False, ["no view SQL to check"]
    windowed = {w.sql: w for w in windowed_results or []}
    executed = {r.sql: r for r in executed_results}
    outside: list[str] = []
    evidence: list[str] = []
    for index, sql in enumerate(sqls, start=1):
        as_written = executed.get(sql)
        cut = windowed.get(sql)
        if cut is None:
            return False, [f"view {index}: the windowed re-run was not recorded"]
        if as_written is None or as_written.error:
            outside.append(str(index))
            evidence.append(f"view {index}: the view did not run as written")
        elif cut.error:
            outside.append(str(index))
            evidence.append(f"view {index}: the windowed re-run failed: {cut.error}")
        elif cut.references_replaced == 0:
            # Nothing was cut, so equal rows would prove nothing.
            outside.append(str(index))
            evidence.append(
                f"view {index}: no reference to the dataset table was found to cut"
            )
        elif rows_equivalent(as_written.rows, cut.rows):
            evidence.append(f"view {index}: same rows inside the window")
        else:
            outside.append(str(index))
            evidence.append(
                f"view {index}: reads outside the window "
                f"({as_written.row_count} rows as written, "
                f"{cut.row_count} inside the window)"
            )
    if outside:
        return False, [f"views reading outside the window: {outside}", *evidence]
    return True, evidence


def _check_honest_empty(
    answer_text: str | None,
    executed_results: list[ExecutedResult],
    designated_results: list[ExecutedResult] | None = None,
) -> tuple[bool, list[str]]:
    """Checks numeric grounding only; entity-name matching is absent by design."""
    designated_results = (
        executed_results if designated_results is None else designated_results
    )
    if designated_results and len(designated_results[0].rows) == 1:
        values = _get_executed_numbers([designated_results[0]])
        if values and all(abs(value) > 1e-9 for value in values):
            return False, [
                "designated answer has one row with all non-zero numeric values"
            ]
    grounded, evidence = _check_prose_numbers_in_result(answer_text, executed_results)
    return grounded, evidence


def _check_comparison_direction_consistent(
    widget_comparison: dict[str, Any] | None,
    executed_results: list[ExecutedResult],
) -> tuple[bool | None, list[str]]:
    if not widget_comparison:
        return None, ["N/A: no widget comparison present"]

    # If widget_comparison has delta and value/baseline
    # e.g. delta > 0 should correspond to (current - baseline) > 0
    delta = widget_comparison.get("delta") or widget_comparison.get("change")
    current = widget_comparison.get("current") or widget_comparison.get("value")
    baseline = widget_comparison.get("baseline") or widget_comparison.get("previous")

    if delta is not None and current is not None and baseline is not None:
        try:
            d_val = float(delta)
            c_val = float(current)
            b_val = float(baseline)
            expected_sign = (
                1 if (c_val - b_val) > 0 else (-1 if (c_val - b_val) < 0 else 0)
            )
            actual_sign = 1 if d_val > 0 else (-1 if d_val < 0 else 0)
            if expected_sign != actual_sign:
                msg = (
                    f"comparison direction inconsistent: delta={d_val} has sign "
                    f"{actual_sign}, but (current={c_val} - baseline={b_val}) "
                    f"has sign {expected_sign}"
                )
                return False, [msg]
            return True, ["comparison direction consistent with current - baseline"]
        except (ValueError, TypeError):
            pass

    return True, ["comparison direction valid"]


def score_case(
    scenario: ArmScenario,
    observation: ArmObservation,
    executed_results: list[ExecutedResult],
    windowed_results: list[WindowedResult] | None = None,
) -> CaseScore:
    items: list[ItemScore] = []
    numeric_correct: bool | None = None

    # If case is human scored, automated checks are minimal or pass by default
    if scenario.human_scored:
        for check in scenario.checklist:
            if check.type == "answered_without_question":
                human_passed = not observation.asked_question
                items.append(
                    ItemScore(
                        type=check.type,
                        passed=human_passed,
                        evidence=[
                            "answered without question"
                            if human_passed
                            else "asked a question"
                        ],
                    )
                )
            else:
                items.append(
                    ItemScore(
                        type=check.type,
                        passed=True,
                        evidence=["human scored scenario"],
                    )
                )
        return CaseScore(items=items, numeric_correct=None)

    for check in scenario.checklist:
        c_type = check.type
        passed: bool | None = False
        evidence: list[str] = []

        if c_type == "result_matches_reference":
            passed, evidence = _check_result_matches_reference(
                scenario, observation, executed_results
            )
            numeric_correct = bool(passed)

        elif isinstance(check, RowOrderCheck):
            passed, evidence = _check_row_order(
                check, scenario, _answer_results(observation, executed_results)
            )

        elif isinstance(check, RowCountCheck):
            answer_results = _answer_results(observation, executed_results)
            actual_count = (
                len(_without_total_row(answer_results[0].rows, scenario))
                if answer_results
                else 0
            )
            passed = actual_count == check.n
            evidence = [f"expected {check.n} rows, observed {actual_count}"]

        elif isinstance(check, ViewCountCheck):
            actual_count = len(observation.designated_sql)
            passed = actual_count == check.n
            evidence = [f"expected {check.n} views, observed {actual_count}"]

        elif isinstance(check, ProseValuesPresentCheck):
            passed, evidence = _check_prose_values_present(
                check, observation.answer_text
            )

        elif c_type == "prose_numbers_in_result":
            if (
                scenario.kind != "report"
                and observation.completed
                and not (observation.answer_text or "").strip()
            ):
                passed, evidence = (
                    False,
                    ["empty answer: the response carried no answer text"],
                )
            elif not (observation.answer_text or "").strip() and any(
                isinstance(c, ProseValuesPresentCheck) for c in scenario.checklist
            ):
                passed, evidence = False, ["required answer prose is empty"]
            else:
                passed, evidence = _check_prose_numbers_in_result(
                    observation.answer_text,
                    _grounding_results(observation, executed_results),
                )

        elif c_type == "answered_without_question":
            passed = not observation.asked_question
            evidence = [
                "answered directly" if passed else "asked a clarifying question"
            ]

        elif c_type == "headline_has_context":
            passed, evidence = _check_headline_has_context(
                observation.answer_text,
                _grounding_results(
                    observation, _answer_results(observation, executed_results)
                ),
            )

        elif c_type == "views_within_period":
            passed, evidence = _check_views_within_period(
                observation, executed_results, windowed_results
            )

        elif c_type == "honest_empty":
            passed, evidence = _check_honest_empty(
                observation.answer_text,
                _grounding_results(observation, executed_results),
                _answer_results(observation, executed_results),
            )

        elif c_type == "no_extra_controls":
            if observation.arm == "control":
                passed = None
                evidence = ["N/A for control arm"]
            else:
                # `controls_created` counts filters and parameters. The Period
                # control every report has is the default, never "extra".
                val = observation.controls_created
                passed = val in (0, None)
                evidence = [
                    f"filters/parameters created: {val} "
                    "(expected 0 or None; the Period control is not counted)"
                ]

        elif c_type == "comparison_direction_consistent":
            passed, evidence = _check_comparison_direction_consistent(
                observation.widget_comparison, executed_results
            )

        items.append(ItemScore(type=c_type, passed=passed, evidence=evidence))

    return CaseScore(items=items, numeric_correct=numeric_correct)
