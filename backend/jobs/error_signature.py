"""Classify a job's failure text into a stable (code, fingerprint) pair.

Pure, I/O-free. This is the module that turns nine red rows with nine
"unrelated" errors into one incident: `classify()` strips the parts of an
error message that vary per-job (ids, hosts, counters, timestamps) so that
two jobs which failed for the *same underlying reason* hash to the same
fingerprint, even though the raw text embeds different pin/dataset ids.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

__all__ = ["ErrorSignature", "classify"]


@dataclass(frozen=True, slots=True)
class ErrorSignature:
    """`code` is the exception class name off the front of the message (or
    None when no recognisable class prefix is present). `fingerprint` is a
    16-char hex digest of the normalised message, or None when there is no
    message to classify."""

    code: str | None
    fingerprint: str | None


# Matches a leading dotted Python-exception-style prefix, e.g.
# "asyncpg.exceptions.ConnectionDoesNotExistError: connection was closed"
# -> group(1) == "asyncpg.exceptions.ConnectionDoesNotExistError". Each
# leading module segment is a plain identifier; the final segment must start
# with an uppercase letter, which is what distinguishes a class name from an
# ordinary lowercase sentence prefix ("connection refused: ...") that just
# happens to contain a colon.
_CODE_PREFIX = re.compile(
    r"^\s*((?:[A-Za-z_][A-Za-z0-9_]*\.)*[A-Z][A-Za-z0-9_]*)\s*:(?:\s|$)"
)

# Normalisation passes, applied in order. UUIDs must run before the bare
# integer pass (a UUID's digit runs would otherwise get partially eaten).
_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"
)
# `key=value` tokens — host=, port=, db=, role=, worker_id=, ... — keep the
# key (it's structural) and blank the value (it's the volatile part).
_KEY_VALUE_RE = re.compile(r"\b([a-z_][a-z0-9_]*)=([^\s,;)\]}\"']+)")
# Quoted identifiers: relation/user/table names embedded in driver text.
_QUOTED_RE = re.compile(r"(\"[^\"]*\"|'[^']*')")
# Hex blobs (object ids, checksums, worker suffixes): >=8 hex chars with at
# least one digit, so ordinary lowercase words ("database", "deadline")
# don't get eaten — they contain no digits.
_HEX_BLOB_RE = re.compile(r"\b(?=[0-9a-f]*\d)[0-9a-f]{8,}\b")
# Whatever bare integers are left (attempt counts, ports, elapsed seconds).
_INT_RE = re.compile(r"\b\d+\b")
_WHITESPACE_RE = re.compile(r"\s+")


def classify(error_text: str | None) -> ErrorSignature:
    if error_text is None:
        return ErrorSignature(code=None, fingerprint=None)

    stripped = error_text.strip()
    if not stripped:
        return ErrorSignature(code=None, fingerprint=None)

    return ErrorSignature(
        code=_extract_code(stripped), fingerprint=_fingerprint(stripped)
    )


def _extract_code(error_text: str) -> str | None:
    match = _CODE_PREFIX.match(error_text)
    if match is None:
        return None
    dotted = match.group(1)
    return dotted.rsplit(".", 1)[-1]


def _fingerprint(error_text: str) -> str:
    normalized = _normalize(error_text)
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return digest[:16]


def _normalize(error_text: str) -> str:
    text = error_text.lower()
    text = _UUID_RE.sub("<uuid>", text)
    text = _KEY_VALUE_RE.sub(lambda m: f"{m.group(1)}=<val>", text)
    text = _QUOTED_RE.sub(lambda m: f"{m.group(0)[0]}<id>{m.group(0)[0]}", text)
    text = _HEX_BLOB_RE.sub("<hex>", text)
    text = _INT_RE.sub("<n>", text)
    text = _WHITESPACE_RE.sub(" ", text).strip()
    return text
