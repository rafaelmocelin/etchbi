from __future__ import annotations

from backend.jobs.error_signature import classify


def test_classify_none_and_blank_text_produce_no_signature() -> None:
    for blank in (None, "", "   "):
        signature = classify(blank)
        assert signature.code is None
        assert signature.fingerprint is None


def test_classify_extracts_the_exception_class_off_the_front() -> None:
    signature = classify(
        "asyncpg.exceptions.ConnectionDoesNotExistError: connection was "
        "closed in the middle of operation"
    )
    assert signature.code == "ConnectionDoesNotExistError"


def test_classify_extracts_a_single_segment_class_name() -> None:
    signature = classify(
        'WidgetSpecInvalid: tile 3 — measure "net_revenue" is not defined '
        'in the semantic model for dataset "orders"'
    )
    assert signature.code == "WidgetSpecInvalid"


def test_classify_falls_back_to_none_when_there_is_no_class_prefix() -> None:
    signature = classify('password authentication failed for user "etchbi_ro"')
    assert signature.code is None
    # Still gets a fingerprint — grouping doesn't require a recognised class.
    assert signature.fingerprint is not None


def test_classify_falls_back_to_none_for_a_lowercase_sentence_prefix() -> None:
    signature = classify("connection refused: could not connect to server")
    assert signature.code is None


def test_two_jobs_with_identical_text_share_a_fingerprint() -> None:
    text = (
        "asyncpg.exceptions.ConnectionDoesNotExistError: connection was "
        "closed in the middle of operation\n"
        "  host=warehouse.internal port=5432 db=analytics role=etchbi_ro\n"
        "  last successful query 14:01:58 · 212 attempts refused since"
    )
    assert classify(text).fingerprint == classify(text).fingerprint
    first = classify(text)
    second = classify(text)
    assert first.fingerprint == second.fingerprint
    assert first.fingerprint is not None


def test_fingerprint_ignores_an_embedded_pin_id_so_different_pins_group_together() -> (
    None
):
    first = classify(
        "RuntimeError: failed to refresh pin 3fa85f64-5717-4562-b3fc-"
        "2c963f66afa6: connection reset by peer (host=warehouse.internal)"
    )
    second = classify(
        "RuntimeError: failed to refresh pin 7c9e6679-7425-40de-944b-"
        "e07fc1f90ae7: connection reset by peer (host=warehouse.internal)"
    )

    assert first.fingerprint == second.fingerprint
    assert first.fingerprint is not None


def test_fingerprint_ignores_volatile_attempt_counts_and_timestamps() -> None:
    first = classify("timed out after 3 attempts at 14:02:07")
    second = classify("timed out after 9 attempts at 09:11:41")

    assert first.fingerprint == second.fingerprint


def test_fingerprint_ignores_hex_object_ids() -> None:
    first = classify("object 4b28a91c9f could not be locked")
    second = classify("object 7ac03de210 could not be locked")

    assert first.fingerprint == second.fingerprint


def test_fingerprint_ignores_quoted_identifiers() -> None:
    first = classify('relation "orders_2024_01" does not exist')
    second = classify('relation "orders_2024_02" does not exist')

    assert first.fingerprint == second.fingerprint


def test_fingerprint_is_case_insensitive() -> None:
    first = classify("Connection Refused")
    second = classify("connection refused")

    assert first.fingerprint == second.fingerprint


def test_fingerprint_collapses_whitespace_differences() -> None:
    first = classify("connection   refused\n\nby   host")
    second = classify("connection refused by host")

    assert first.fingerprint == second.fingerprint


def test_different_root_causes_do_not_collide() -> None:
    warehouse_down = classify(
        "asyncpg.exceptions.ConnectionDoesNotExistError: connection was "
        "closed in the middle of operation\n"
        "  host=warehouse.internal port=5432 db=analytics role=etchbi_ro"
    )
    bad_password = classify(
        'asyncpg.exceptions.InvalidPasswordError: password authentication '
        'failed for user "etchbi_ro"\n'
        "  host=eu.analytics.internal port=5432 db=analytics_eu"
    )

    assert warehouse_down.fingerprint != bad_password.fingerprint
    assert warehouse_down.code == "ConnectionDoesNotExistError"
    assert bad_password.code == "InvalidPasswordError"


def test_fingerprint_is_a_short_stable_hex_digest() -> None:
    signature = classify("boom")
    assert signature.fingerprint is not None
    assert len(signature.fingerprint) == 16
    int(signature.fingerprint, 16)  # raises ValueError if not hex
