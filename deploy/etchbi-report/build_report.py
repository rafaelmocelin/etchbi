"""Build or validate a local EtchBI Report v1 snapshot using only Python's standard library."""

import argparse
import csv
import io
import json
import math
import os
import re
import sys
import tempfile
import unicodedata
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 50_000
MAX_COLUMNS = 128
MAX_CELLS = 500_000
MAX_TEXT = 32_768
MAX_NUMBER = 2**53 - 1
MAX_NUMERIC_DIGITS = 1_000
LONG_INTEGER_MIN = 10**15
SPEC_KEYS = {"title", "as_of", "source", "summary", "grain", "definitions", "views"}
VIEW_KEYS = {"title", "type", "x", "y", "aggregate", "format", "denominator", "reading"}
NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    if path is None:
        data = sys.stdin.buffer.read(MAX_BYTES + 1)
    else:
        # Reject leaf symlinks only; parent directories are assumed trusted
        # (for example, macOS maps /tmp to /private/tmp).
        check(not path.is_symlink(), f"Refusing symlink: {path}")
        with open(path, "rb", opener=no_follow) as stream:
            data = stream.read(MAX_BYTES + 1)
    check(len(data) <= MAX_BYTES, "Input exceeds 10 MiB.")
    return data.decode("utf-8-sig")


def no_follow(path, flags):
    return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0))


def write(path, report):
    data = json.dumps(
        report, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    payload = (data + "\n").encode("utf-8")
    check(len(payload) <= MAX_BYTES, "Output exceeds 10 MiB. Reduce the export.")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(payload)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def text(value, label, limit=None):
    check(isinstance(value, str) and "\0" not in value, f"Invalid text in {label}.")
    check(len(value.encode("utf-8")) <= MAX_TEXT, f"{label} exceeds 32 KiB.")
    if limit:
        # The browser counts UTF-16 code units.
        check(
            value.strip() and len(value.encode("utf-16-le")) <= limit * 2,
            f"Give {label} a nonempty name up to {limit} characters.",
        )
    return value


def object_fields(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs), "Duplicate JSON key.")
    return result


def reject_constant(_token):
    raise ValueError("Non-finite number (NaN or Infinity).")


def parse_decimal(token):
    try:
        value = Decimal(token)
    except InvalidOperation as exc:
        raise ValueError("Invalid number.") from exc
    check(value.is_finite(), "Non-finite number (NaN or Infinity).")
    return value


def is_integral(value):
    parts = value.as_tuple()
    if not isinstance(parts.exponent, int):
        return False
    if parts.exponent >= 0:
        return True
    frac = -parts.exponent
    return len(parts.digits) > frac and all(d == 0 for d in parts.digits[-frac:])


def finite(token, *, rows=False):
    exact = parse_decimal(token)
    number = float(token)
    check(math.isfinite(number), "Non-finite number (NaN or Infinity).")
    if exact.is_zero():
        return 0.0  # Avoid negative zero, inferred as text by the importer.
    if not number:
        raise ValueError("Number too small to represent. Quote it as text.")
    check(abs(exact) <= MAX_NUMBER, "Unsafe number. Quote long IDs.")
    if rows and abs(exact) >= LONG_INTEGER_MIN and is_integral(exact):
        return LongInteger(token)
    return number


def row_float(token):
    return finite(token, rows=True)


class LongInteger(str):
    """Keep the original digits without Python's limit on integer conversion."""


def integer(token):
    return LongInteger(token) if len(token.lstrip("-")) > 15 else int(token)


def parse_json(source, *, rows=False, strict=False):
    float_parser = parse_decimal if strict else (row_float if rows else finite)
    return json.loads(
        source,
        object_pairs_hook=object_fields,
        parse_constant=reject_constant,
        parse_int=integer if rows else int,
        parse_float=float_parser,
    )


def infer(value):
    text(value, "cell")
    folded = value.lower()
    if folded in ("", "null"):
        return None
    if folded in ("true", "false"):
        return folded == "true"
    if folded.strip().lstrip("+-") in ("nan", "inf", "infinity"):
        raise ValueError("Non-finite number (NaN or Infinity).")
    if NUMBER.fullmatch(value):
        if "." in value or "e" in folded:
            return finite(value, rows=True)
        return integer(value)
    # Dates retain their ISO spelling. Preserve leading zeros and long IDs.
    return value


def column_names(headers, normalize):
    check(
        isinstance(headers, list) and 1 <= len(headers) <= MAX_COLUMNS,
        "Provide 1 to 128 columns.",
    )
    names = []
    for index, raw in enumerate(headers, 1):
        text(raw, "header")
        name = raw
        if normalize and (
            not re.fullmatch("[a-z][a-z0-9_]{0,54}", raw) or raw in names
        ):
            ascii_name = unicodedata.normalize("NFKD", raw.casefold()).encode(
                "ascii", "ignore"
            )
            base = (
                re.sub("[^a-z0-9]+", "_", ascii_name.decode()).strip("_")
                or f"column_{index}"
            )
            if base[0].isdigit():
                base = "col_" + base
            name = base[:55]
            counter = 2
            while name in names:
                suffix = f"_{counter}"
                name = base[: 55 - len(suffix)] + suffix
                counter += 1
            print(f"Column {index}: {raw!r} -> {name}", file=sys.stderr)
        check(
            re.fullmatch("[a-z][a-z0-9_]{0,54}", name) and name not in names,
            "Use distinct lower snake_case columns starting with a letter (max 55).",
        )
        names.append(name)
    return names


def check_row(row, count, width):
    check(count <= MAX_ROWS, "More than 50,000 rows.")
    check(count * width <= MAX_CELLS, "More than 500,000 cells.")
    check(
        isinstance(row, list) and len(row) == width, f"Row {count} needs {width} cells."
    )


def records(source, fmt):
    if fmt in ("csv", "tsv"):
        reader = csv.reader(
            io.StringIO(source, newline=""),
            strict=True,
            delimiter="," if fmt == "csv" else "\t",
        )
        return next(reader, []), reader
    if fmt == "json":
        data = parse_json(source, rows=True)
        if isinstance(data, dict):
            check(
                set(data) == {"columns", "rows"} and isinstance(data["rows"], list),
                "Provide columns and rows arrays.",
            )
            return data["columns"], data["rows"]
        check(isinstance(data, list), "Provide a JSON array of objects.")
        objects = iter(data)
    else:
        objects = (
            parse_json(line, rows=True) for line in io.StringIO(source) if line.strip()
        )
    first = next(objects, None)
    check(
        isinstance(first, dict) and first, "Provide at least one nonempty row object."
    )

    def ordered_rows():
        yield list(first.values())
        for index, obj in enumerate(objects, 2):
            check(
                isinstance(obj, dict) and obj.keys() == first.keys(),
                f"Row {index} needs the same keys as row 1.",
            )
            yield [obj[name] for name in first]

    return list(first), ordered_rows()


def build_rows(source, fmt, normalize):
    headers, records_iter = records(source, fmt)
    names = column_names(headers, normalize)
    rows = []
    ids = set()
    for count, row in enumerate(records_iter, 1):
        check_row(row, count, len(names))
        for i, raw in enumerate(row):
            value = infer(raw) if fmt in ("csv", "tsv") else raw
            if isinstance(value, LongInteger):
                value = str(value)
                ids.add(i)
            elif (
                fmt in ("csv", "tsv")
                and isinstance(value, str)
                and re.fullmatch("-?[0-9]+", value)
            ):
                ids.add(i)
            row[i] = value
        rows.append(row)
    # A column containing long IDs must also quote its shorter integers.
    for i in ids:
        for row in rows:
            if type(row[i]) is int:
                row[i] = str(row[i])
    return names, rows


def validate_view(view, types):
    check(
        isinstance(view, dict) and view.keys() <= VIEW_KEYS, "Unsupported view fields."
    )
    text(view.get("title"), "view title", 240)
    if "reading" in view:
        text(view["reading"], "reading")
    kind = view.get("type")
    agg = view.get("aggregate", "sum")
    check(kind in ("number", "line", "bar", "table"), "Invalid view type.")
    check(agg in ("sum", "avg", "min", "max", "count", "ratio"), "Invalid aggregate.")
    check(
        view.get("format", "number") in ("number", "percent", "currency"),
        "Invalid format.",
    )
    for key in ("x", "y", "denominator"):
        if key in view:
            check(
                isinstance(view[key], str) and view[key] in types,
                f"Unknown {key} column. Use output names: {', '.join(types)}.",
            )
    if kind in ("line", "bar"):
        check("x" in view, "Charts need an x column.")
    # With all-null values the measure itself supplies the numeric type.
    if kind != "table" and agg != "count":
        check(
            "y" in view and types[view["y"]] in (None, "number"),
            "Use a numeric y column.",
        )
    if agg == "ratio":
        check(
            kind != "table"
            and "denominator" in view
            and types[view["denominator"]] in (None, "number"),
            "A ratio needs a numeric denominator on a number or chart view.",
        )
    else:
        check("denominator" not in view, "Only a ratio uses a denominator.")


def validate(report):
    check(
        isinstance(report, dict)
        and report.keys() <= SPEC_KEYS | {"version", "columns", "rows"},
        "Unsupported Report fields.",
    )
    check(
        type(report.get("version")) is int and report["version"] == 1,
        "Expected version 1.",
    )
    text(report.get("title"), "Report title", 240)
    day = text(report.get("as_of"), "as_of")
    check(re.fullmatch("[0-9]{4}-[0-9]{2}-[0-9]{2}", day), "Use YYYY-MM-DD for as_of.")
    date.fromisoformat(day)
    for key in ("source", "summary", "grain"):
        if key in report:
            text(report[key], key)
    definitions = report.get("definitions", {})
    check(
        isinstance(definitions, dict) and len(definitions) <= 256,
        "Use up to 256 definitions.",
    )
    for key, value in definitions.items():
        text(key, "definition key", 128)
        text(value, "definition")
    columns = column_names(report.get("columns"), False)
    rows = report.get("rows")
    check(isinstance(rows, list) and rows, "Provide at least one data row.")
    types = dict.fromkeys(columns)
    for index, row in enumerate(rows, 1):
        check_row(row, index, len(columns))
        for name, value in zip(columns, row):
            if value is None:
                continue
            if type(value) in (int, float, Decimal):
                if isinstance(value, Decimal):
                    parts = value.as_tuple()
                    check(value.is_finite(), "Non-finite number (NaN or Infinity).")
                    check(
                        not (value.is_signed() and value.is_zero()),
                        f"Negative zero in {name} is imported as text. Use 0.",
                    )
                    check(
                        len(parts.digits) <= MAX_NUMERIC_DIGITS
                        and isinstance(parts.exponent, int)
                        and abs(parts.exponent) <= MAX_NUMERIC_DIGITS,
                        f"Number precision in {name} exceeds importer limits. Quote it as text.",
                    )
                elif isinstance(value, float):
                    check(math.isfinite(value), "Non-finite number (NaN or Infinity).")
                check(
                    abs(value) <= MAX_NUMBER,
                    f"Unsafe number in {name}. Quote long IDs.",
                )
                kind = "number"
            elif isinstance(value, bool):
                kind = "boolean"
            else:
                text(value, f"row {index}, column {name}")
                kind = "string"
            check(
                types[name] in (None, kind),
                f"Mixed types in column {name}, row {index}.",
            )
            types[name] = kind
    views = report.get("views")
    check(isinstance(views, list) and 1 <= len(views) <= 12, "Provide 1 to 12 views.")
    for view in views:
        validate_view(view, types)


def notes(value):
    items = value if isinstance(value, list) else [value]
    return "; ".join(text(item, "semantic note") for item in items)


def merge_semantic(spec, semantic):
    check(isinstance(semantic, dict), "Expected a semantic JSON object.")
    definitions = spec.setdefault("definitions", {})
    check(isinstance(definitions, dict), "Expected a definitions object.")
    for group in ("fields", "dimensions", "metrics"):
        entries = semantic.get(group, {})
        check(isinstance(entries, dict), f"Expected an object for {group}.")
        for name, entry in entries.items():
            if isinstance(entry, str):
                entry = {"description": entry}
            check(isinstance(entry, dict), f"Invalid entry in {group}.")
            parts = [text(entry.get("description", ""), "description")]
            for key in ("unit", "formula", "exclusions", "caveats"):
                if key in entry:
                    parts.append(f"{key.capitalize()}: {notes(entry[key])}")
            if any(parts):
                definitions.setdefault(name, " ".join(filter(None, parts)))
    for key in ("exclusions", "caveats"):
        if semantic.get(key):
            definitions.setdefault(key, notes(semantic[key]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--validate", type=Path, help="Check an existing .etchbi.json file"
    )
    mode.add_argument("--input", help="Rows file or - for stdin with --format")
    formats = ("csv", "tsv", "json", "jsonl")
    parser.add_argument("--format", choices=formats)
    parser.add_argument(
        "--spec", type=Path, help="JSON title, views and optional metadata"
    )
    parser.add_argument(
        "--semantic", type=Path, help="JSON field and metric definitions"
    )
    parser.add_argument("--output", type=Path, help="Destination .etchbi.json")
    parser.add_argument("--normalize-headers", action=argparse.BooleanOptionalAction)
    args = parser.parse_args()
    try:
        if args.validate:
            check(
                not any((args.spec, args.semantic, args.output, args.format))
                and args.normalize_headers is None,
                "Use --validate alone.",
            )
            validate(parse_json(read(args.validate), strict=True))
            return
        check(args.spec and args.output, "Building requires --spec and --output.")
        path = None if args.input == "-" else Path(args.input)
        fmt = args.format or (path and path.suffix[1:].lower())
        check(fmt in formats, "Specify --format csv, tsv, json or jsonl.")
        check(not args.output.is_symlink(), f"Refusing symlink: {args.output}")
        for source in (path, args.spec, args.semantic):
            if source is not None:
                check(
                    args.output.resolve() != source.resolve(),
                    "Use a separate output file.",
                )
        spec = parse_json(read(args.spec))
        check(
            isinstance(spec, dict) and spec.keys() <= SPEC_KEYS,
            "Unsupported spec fields.",
        )
        spec.setdefault("as_of", datetime.now(timezone.utc).date().isoformat())
        if args.semantic:
            merge_semantic(spec, parse_json(read(args.semantic)))
        columns, rows = build_rows(read(path), fmt, args.normalize_headers is not False)
        report = dict(version=1, **spec, columns=columns, rows=rows)
        validate(report)
        write(args.output, report)
    except (ValueError, OSError, csv.Error, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
