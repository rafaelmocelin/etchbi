"""c2d covers c2d_rate. That is the whole point of this matcher."""

from backend.widgets.measure_aliases import (
    format_hint_for_measure,
    is_rate_like,
    measure_stem,
    measure_title,
    names_refer_to_same_measure,
    resolve_result_column,
)


def test_c2d_covers_c2d_rate() -> None:
    assert names_refer_to_same_measure("c2d", "c2d_rate")
    assert names_refer_to_same_measure("c2d_rate", "c2d")
    columns = ("operator_tag", "total_clicks", "c2d_rate")
    assert resolve_result_column("c2d", columns) == "c2d_rate"


def test_ftd_and_ftds_are_the_same_measure() -> None:
    assert names_refer_to_same_measure("ftd", "ftds")
    assert names_refer_to_same_measure("ftds", "ftd")
    assert measure_stem("ftd") == "ftds"
    assert measure_title("ftd") == "FTDs"
    assert names_refer_to_same_measure("ftds", "total_ftds")
    assert resolve_result_column("ftds", ("total_ftds", "total_clicks")) == "total_ftds"


def test_sign_ups_and_signups_are_the_same_measure() -> None:
    assert names_refer_to_same_measure("sign ups", "signups")
    assert names_refer_to_same_measure("sign-ups", "signups")
    assert measure_title("signups") == "Signups"


def test_a_count_does_not_cover_a_rate() -> None:
    assert not names_refer_to_same_measure("clicks", "c2d_rate")
    assert not names_refer_to_same_measure("ftds", "c2d")


def test_identifiers_cover_a_contract_alias() -> None:
    assert (
        resolve_result_column(
            "c2d_rate",
            ("ftds", "conversion"),
            identifiers={"c2d_rate": ("conversion",)},
        )
        == "conversion"
    )


def test_stem_strips_total_and_rate() -> None:
    assert measure_stem("total_c2d_rate") == "c2d"
    assert measure_stem("c2d") == "c2d"


def test_rate_like_names() -> None:
    assert is_rate_like("c2d")
    assert is_rate_like("c2d_rate")
    assert is_rate_like("conversion")
    assert not is_rate_like("clicks")
    assert not is_rate_like("ftds")


def test_titles_and_percent_hint() -> None:
    assert measure_title("c2d") == "Conversion rate"
    assert measure_title("ftds") == "FTDs"
    assert measure_title("clicks") == "Clicks"
    assert format_hint_for_measure("c2d") == "percent"
    assert format_hint_for_measure("clicks") == "number"
