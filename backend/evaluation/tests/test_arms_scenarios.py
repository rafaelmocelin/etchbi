from __future__ import annotations

from pathlib import Path

from backend.evaluation.arms.checks import score_case
from backend.evaluation.arms.references import load_scenarios_from_dir
from backend.evaluation.arms.schema import (
    ArmObservation,
    ExecutedResult,
    ProseValuesPresentCheck,
)

SCENARIOS_DIR = Path(__file__).resolve().parents[1] / "scenarios" / "daily_kpis"


def _num(value: str | int | float | bool | None) -> float:
    assert isinstance(value, (str, int, float)) and not isinstance(value, bool)
    return float(value)


def test_daily_kpis_scenarios_parse() -> None:
    assert SCENARIOS_DIR.exists()
    scenarios, paths = load_scenarios_from_dir(SCENARIOS_DIR)
    assert len(scenarios) == 21

    ids = [s.scenario_id for s in scenarios]
    assert len(ids) == len(set(ids)), f"Duplicate scenario IDs: {ids}"

    for s in scenarios:
        assert s.version == "v1"
        assert s.final_prompt.strip()
        assert s.dataset.workspace_id == "11111111-1111-1111-1111-111111111111"
        assert s.dataset.dataset_id == "56877037-634a-41f8-b54c-1c2f3211cf11"
        assert s.dataset.connection_id == "ce218cda-d054-4d2b-b8bb-961760949cd7"

        if s.kind == "question":
            if not s.human_scored and any(
                c.type == "result_matches_reference" for c in s.checklist
            ):
                assert len(s.accepted_references) >= 1
                # Non-empty ref rows unless empty expected (scenario 9)
                if s.scenario_id != "empty-atlantis-squad":
                    assert len(s.accepted_references[0].rows) > 0
        elif s.kind == "report":
            assert len(s.views) >= 1
            for v in s.views:
                assert len(v.accepted_references) >= 1
                assert len(v.accepted_references[0].rows) > 0


def test_daily_kpis_frozen_ground_truth() -> None:
    scenarios, _ = load_scenarios_from_dir(SCENARIOS_DIR)
    by_id = {s.scenario_id: s for s in scenarios}

    # Case 1: Core Growth S2D 69.21% (2113/3053), North Hub 64.68%
    s1 = by_id["s2d-by-squad-aug"]
    s1_rows = {r["squad"]: r for r in s1.accepted_references[0].rows}
    assert s1_rows["Core Growth"]["signups"] == 3053
    assert s1_rows["Core Growth"]["ftd"] == 2113
    assert abs(_num(s1_rows["Core Growth"]["s2d"]) - 0.692106) < 1e-5
    assert abs(_num(s1_rows["North Hub"]["s2d"]) - 0.646823) < 1e-5

    # Case 2: July $3,656,992.67, August $4,780,605.46
    s2 = by_id["revenue-jul-aug-change"]
    s2_rows = {r["month"]: r for r in s2.accepted_references[0].rows}
    assert abs(_num(s2_rows["2026-07"]["revenue"]) - 3656992.67) < 0.01
    assert abs(_num(s2_rows["2026-08"]["revenue"]) - 4780605.46) < 0.01

    # Case 3: June $2,552,883.89; top operator Goldline 1,343 FTDs
    s3 = by_id["report-jun-aug-three-views"]
    s3_rev_rows = {r["month"]: r for r in s3.views[0].accepted_references[0].rows}
    assert abs(_num(s3_rev_rows["2026-06"]["revenue"]) - 2552883.89) < 0.01
    s3_op_rows = {r["operator"]: r for r in s3.views[2].accepted_references[0].rows}
    assert s3_op_rows["Goldline"]["ftd"] == 1343

    # Case 4: Total signups 12,717, total FTDs 8,499
    s4 = by_id["report-aug-signups"]
    assert s4.views[0].accepted_references[0].rows[0]["signups"] == 12717
    assert s4.views[2].accepted_references[0].rows[0]["ftd"] == 8499
    # Accepts both region and region_main
    assert len(s4.views[1].accepted_references) == 2
    assert s4.views[1].accepted_references[0].key_column == "region"
    assert s4.views[1].accepted_references[1].key_column == "region_main"

    # Case 5: Top 10 sites (10 rows, emberwheel top)
    s5 = by_id["top10-sites-aug-revenue"]
    assert len(s5.accepted_references[0].rows) == 10
    assert s5.accepted_references[0].rows[0]["site"] == "emberwheel.com"
    assert abs(_num(s5.accepted_references[0].rows[0]["revenue"]) - 647710.61) < 0.01

    # Case 6: 31 days in August
    s6 = by_id["daily-signups-aug"]
    assert len(s6.accepted_references[0].rows) == 31

    # Case 7: Tracker and Import
    s7 = by_id["revenue-by-source-q3"]
    s7_rows = {r["source"]: r for r in s7.accepted_references[0].rows}
    assert abs(_num(s7_rows["tracker"]["revenue"]) - 6523044.66) < 0.01
    assert abs(_num(s7_rows["import"]["revenue"]) - 2219918.32) < 0.01

    # Case 8: 12 regions ex Brazil
    s8 = by_id["c2d-by-region-ex-brazil"]
    assert len(s8.accepted_references[0].rows) == 12
    assert not any(r["region"] == "Brazil" for r in s8.accepted_references[0].rows)
    assert s8.accepted_references[0].rows[0]["region"] == "Ireland"

    # Case 9: Atlantis squad is empty (sum of signups is None)
    s9 = by_id["empty-atlantis-squad"]
    assert len(s9.accepted_references[0].rows) == 1
    assert s9.accepted_references[0].rows[0]["signups"] is None

    # Case 10: Human scored
    s10 = by_id["ambiguous-august"]
    assert s10.human_scored


def test_s2d_overall_scenario_does_not_constrain_table_shape() -> None:
    """The overall rate is a prose check; an added overall row must still pass.

    The scenario asks for per-squad S2D *and* the overall S2D. A model may put
    the overall in the table as one more row, which is a valid answer. The
    checks that would reject it (`row_count`, `row_order`) are not part of the
    scenario; per-squad correctness and the overall prose value are.
    """
    from backend.evaluation.arms.matching import match_result

    scenarios, _ = load_scenarios_from_dir(SCENARIOS_DIR)
    scenario = {s.scenario_id: s for s in scenarios}["s2d-by-squad-aug-overall"]

    check_types = {check.type for check in scenario.checklist}
    assert "row_count" not in check_types
    assert "row_order" not in check_types
    assert "result_matches_reference" in check_types

    reference = scenario.accepted_references[0]
    assert reference.exact_keys is False
    observed = [dict(row) for row in reference.rows]
    observed.append(
        {"squad": "All squads", "signups": 12717, "ftd": 8499, "s2d": 0.668319}
    )

    assert len(observed) == 5
    assert match_result(observed, reference).passed
    # The extra row may also lead the table.
    assert match_result([observed[-1], *observed[:-1]], reference).passed


def _scenario(scenario_id: str):
    scenarios, _ = load_scenarios_from_dir(SCENARIOS_DIR)
    return {s.scenario_id: s for s in scenarios}[scenario_id]


def _view(scenario, view_id: str):
    return next(v for v in scenario.views if v.view_id == view_id)


def test_followup_has_no_reference_and_checks_prose_only() -> None:
    # A "why" answer may chart any period that explains the gap, so it has
    # neither a reference result nor a period window.
    scenario = _scenario("followup-why-north-hub-lower")
    assert scenario.final_prompt.startswith("Why is North Hub")
    assert scenario.accepted_references == []
    assert [c.type for c in scenario.checklist] == [
        "prose_numbers_in_result",
        "headline_has_context",
        "answered_without_question",
    ]
    assert scenario.period is None


def test_weekly_reference_accepts_week_start_timestamps_and_iso_weeks() -> None:
    from backend.evaluation.arms.matching import match_result

    scenario = _scenario("report-edit-weekly-and-drop")
    view = _view(scenario, "s2d_weekly_aug")
    by_start, by_week = view.accepted_references
    as_timestamps = [
        {"week": f"{r['week_start']}T00:00:00", "s2d": r["s2d"]} for r in by_start.rows
    ]
    assert match_result(as_timestamps, by_start).passed
    assert match_result(
        [{"w": r["week"], "s2d": r["s2d"]} for r in by_week.rows], by_week
    ).passed
    # The daily view of turn 1 is not the weekly view.
    daily = [{"day": f"2026-08-{d:02d}", "s2d": 0.66} for d in range(1, 32)]
    assert not any(match_result(daily, r).passed for r in view.accepted_references)
    assert [c.type for c in scenario.checklist].count("view_count") == 1


def test_filtered_squads_reference_rejects_the_unfiltered_report() -> None:
    from backend.evaluation.arms.matching import match_result

    filtered = _scenario("report-comparison-filtered-squads")
    unfiltered = _scenario("report-aug-vs-jul-comparison")
    squad_ref = _view(filtered, "s2d_by_squad_aug").accepted_references[0]
    assert squad_ref.exact_keys
    all_squads = [
        dict(r)
        for r in _view(unfiltered, "s2d_by_squad_aug").accepted_references[0].rows
    ]
    assert not match_result(all_squads, squad_ref).passed
    own = [dict(r) for r in squad_ref.rows]
    assert match_result(own, squad_ref).passed
    # Revenue and operators differ from the all-squad values.
    revenue = _view(filtered, "august_revenue_change").accepted_references[0]
    all_revenue = _view(unfiltered, "august_revenue_change").accepted_references[0]
    assert not match_result([dict(r) for r in all_revenue.rows], revenue).passed
    operators = _view(filtered, "top5_operators_aug_ftds").accepted_references[0]
    all_operators = _view(unfiltered, "top5_operators_aug_ftds").accepted_references[0]
    assert not match_result([dict(r) for r in all_operators.rows], operators).passed


def test_july_references_reject_the_august_report() -> None:
    from backend.evaluation.arms.matching import match_result

    july = _scenario("add-to-report-then-july")
    august = _scenario("report-edit-weekly-and-drop")
    july_ops = _view(july, "top5_operators_jul_ftds").accepted_references[0]
    aug_ops = _view(august, "top5_operators_aug_ftds").accepted_references[0]
    assert match_result([dict(r) for r in july_ops.rows], july_ops).passed
    assert not match_result([dict(r) for r in aug_ops.rows], july_ops).passed
    assert july.period is not None and july.period.end.isoformat() == "2026-08-01"


def test_s2d_jul_vs_jun_frozen_ground_truth() -> None:
    scenarios, _ = load_scenarios_from_dir(SCENARIOS_DIR)
    scenario = {s.scenario_id: s for s in scenarios}["s2d-by-squad-jul-vs-jun"]

    wide = {r["squad"]: r for r in scenario.accepted_references[0].rows}
    assert wide["Core Growth"]["jul_ftd"] == 1704
    assert wide["Core Growth"]["jul_signups"] == 2583
    assert abs(_num(wide["Core Growth"]["jul_s2d"]) - 0.659698) < 1e-5
    assert abs(_num(wide["New Markets"]["change_pts"]) - (-0.002225)) < 1e-5
    # The overall rates the prose is checked for are the sums of the squads.
    jul = sum(_num(r["jul_ftd"]) for r in wide.values()) / sum(
        _num(r["jul_signups"]) for r in wide.values()
    )
    jun = sum(_num(r["jun_ftd"]) for r in wide.values()) / sum(
        _num(r["jun_signups"]) for r in wide.values()
    )
    values = [
        v.value
        for c in scenario.checklist
        if isinstance(c, ProseValuesPresentCheck)
        for v in c.values
    ]
    assert values == [
        round(jul * 100, 2),
        round(jun * 100, 2),
        round((jul - jun) * 100, 2),
    ]
    assert scenario.previous is not None


def test_squad_share_frozen_ground_truth() -> None:
    scenarios, _ = load_scenarios_from_dir(SCENARIOS_DIR)
    scenario = {s.scenario_id: s for s in scenarios}["squad-share-of-signups-aug"]

    rows = {r["squad"]: r for r in scenario.accepted_references[0].rows}
    signups = sum(_num(r["signups"]) for r in rows.values())
    ftds = sum(_num(r["ftd"]) for r in rows.values())
    assert (signups, ftds) == (12717, 8499)  # the overall S2D case's totals
    for row in rows.values():
        assert abs(_num(row["signups_share"]) - _num(row["signups"]) / signups) < 1e-5
        assert abs(_num(row["ftd_share"]) - _num(row["ftd"]) / ftds) < 1e-5
    # The prose is checked for the signup and FTD shares of two squads, as percents.
    values = [
        v.value
        for c in scenario.checklist
        if isinstance(c, ProseValuesPresentCheck)
        for v in c.values
    ]
    assert values == [
        round(_num(rows["New Markets"]["signups_share"]) * 100, 2),
        round(_num(rows["North Hub"]["signups_share"]) * 100, 2),
        round(_num(rows["New Markets"]["ftd_share"]) * 100, 2),
        round(_num(rows["North Hub"]["ftd_share"]) * 100, 2),
    ]
    # Each tolerance accepts the share rounded to one decimal and rejects the
    # rounding 0.1 either side, so a share divided wrongly in the head fails.
    for check in scenario.checklist:
        if not isinstance(check, ProseValuesPresentCheck):
            continue
        for spec in check.values:
            correct = round(spec.value, 1)
            band = spec.value * spec.tolerance_rel
            assert abs(correct - spec.value) <= band
            assert abs(correct + 0.1 - spec.value) > band
            assert abs(correct - 0.1 - spec.value) > band


def test_top3_combined_share_frozen_ground_truth() -> None:
    """RB-11: the top 3 together is one share of one total, accepted as the three
    operators' rows or as the combined row, and only correctly rounded in prose."""
    scenarios, _ = load_scenarios_from_dir(SCENARIOS_DIR)
    scenario = {s.scenario_id: s for s in scenarios}[
        "top3-operators-combined-share-aug"
    ]
    per_operator, combined, combined_only = scenario.accepted_references
    rows = per_operator.rows
    ftd = sum(_num(r["ftd"]) for r in rows)
    share = sum(_num(r["ftd_share"]) for r in rows)
    (total,) = combined.rows
    assert ftd == _num(total["ftd"]) == 3918
    assert abs(share - _num(total["ftd_share"])) < 1e-5
    assert abs(_num(total["ftd_share"]) - 3918 / 8499) < 1e-6
    # AV-2: the share alone, derived from the combined row.
    assert combined_only.rows == [{"ftd_share": total["ftd_share"]}]
    assert combined_only.value_columns == ["ftd_share"]
    (check,) = [c for c in scenario.checklist if isinstance(c, ProseValuesPresentCheck)]
    (spec,) = check.values
    assert spec.value == round(_num(total["ftd_share"]) * 100, 2)
    band = spec.value * spec.tolerance_rel
    correct = round(spec.value, 1)
    assert abs(correct - spec.value) <= band
    assert abs(correct + 0.1 - spec.value) > band
    assert abs(correct - 0.1 - spec.value) > band


def test_squad_shares_without_counts_derive_from_the_full_reference() -> None:
    """AV-2: the shares-only reference holds the full reference's exact share
    values, so it cannot drift from the frozen counts."""
    scenarios, _ = load_scenarios_from_dir(SCENARIOS_DIR)
    scenario = {s.scenario_id: s for s in scenarios}["squad-share-of-signups-aug"]
    full, only = scenario.accepted_references
    assert (full.label, only.label) == ("squad_shares", "squad_shares_only")
    assert only.rows == [
        {k: r[k] for k in ("squad", "signups_share", "ftd_share")} for r in full.rows
    ]
    assert only.value_columns == ["signups_share", "ftd_share"]
    assert only.ratio_columns == ["signups_share", "ftd_share"]
    assert "signups," not in only.reference_sql  # no count columns selected


def _reference_score(scenario_id: str, rows: list[dict[str, object]]) -> bool | None:
    scenarios, _ = load_scenarios_from_dir(SCENARIOS_DIR)
    scenario = {s.scenario_id: s for s in scenarios}[scenario_id]
    sql = "SELECT 1"
    observation = ArmObservation(
        arm="etchbi",
        scenario_id=scenario_id,
        rep=1,
        completed=True,
        designated_sql=[sql],
    )
    scored = score_case(
        scenario,
        observation,
        [ExecutedResult(sql=sql, rows=rows, row_count=len(rows))],
    )
    return next(i for i in scored.items if i.type == "result_matches_reference").passed


SQUAD_SHARES = [
    ("North Hub", "0.39230950695918848785", "0.37969172843863983998"),
    ("Core Growth", "0.24007234410631438232", "0.24861748440993058007"),
    ("South Hub", "0.20020388011148", "0.20378868"),
    ("New Markets", "0.16741426", "0.16790209"),
]


def test_a_shares_only_squad_result_matches_the_question() -> None:
    rows: list[dict[str, object]] = [
        {"squad": s, "signup_share": a, "ftd_share": b} for s, a, b in SQUAD_SHARES
    ]
    assert _reference_score("squad-share-of-signups-aug", rows)


def test_squad_shares_that_are_wrong_still_fail() -> None:
    rows: list[dict[str, object]] = [
        {"squad": s, "signup_share": a, "ftd_share": b} for s, a, b in SQUAD_SHARES
    ]
    rows[0] = {**rows[0], "signup_share": "0.40"}
    assert not _reference_score("squad-share-of-signups-aug", rows)
    # The squads without a second share column is not the question's answer.
    only_signups: list[dict[str, object]] = [
        {"squad": s, "signup_share": a} for s, a, _ in SQUAD_SHARES
    ]
    assert not _reference_score("squad-share-of-signups-aug", only_signups)


def test_a_combined_share_alone_matches_and_a_wrong_one_does_not() -> None:
    ok: list[dict[str, object]] = [
        {"august_share": "0.46099541", "july_share": "0.45302013"}
    ]
    assert _reference_score("top3-operators-combined-share-aug", ok)
    with_counts = [
        {"top_ftds": 3918, "total_ftds": 8499, "share": "0.4609954112248"},
    ]
    assert _reference_score("top3-operators-combined-share-aug", with_counts)
    wrong: list[dict[str, object]] = [
        {"august_share": "0.45302013", "july_share": "0.41"}
    ]
    assert not _reference_score("top3-operators-combined-share-aug", wrong)


def test_top3_against_the_rest_rows_are_not_a_combined_share_row() -> None:
    """The grouped 'Top 3 operators' / 'Other operators' shape is two rows: it
    is still not accepted (a known gap, not loosened here)."""
    grouped: list[dict[str, object]] = [
        {"grp": "Top 3 operators", "share": "0.46099541"},
        {"grp": "Other operators", "share": "0.53900459"},
    ]
    assert not _reference_score("top3-operators-combined-share-aug", grouped)
