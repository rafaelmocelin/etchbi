"""Short-lived file reader. Input is a bounded byte stream, output is JSON."""

from __future__ import annotations

import json
import resource
import sys

_MEMORY_BYTES = 512 * 1024**2


def _watch_memory() -> None:
    # Darwin reports peak resident memory in bytes. Its setrlimit rejects
    # RLIMIT_DATA and RLIMIT_AS, so this is a sampled limit on developer Macs.
    import os
    import time

    while True:
        if resource.getrusage(resource.RUSAGE_SELF).ru_maxrss > _MEMORY_BYTES:
            os._exit(1)
        time.sleep(0.05)


def _restrict() -> None:
    limits = [
        (resource.RLIMIT_CPU, 12),
        (resource.RLIMIT_FSIZE, 0),
        (resource.RLIMIT_CORE, 0),
    ]
    if sys.platform == "darwin":
        import threading

        threading.Thread(target=_watch_memory, daemon=True).start()
    else:
        limits.append((resource.RLIMIT_AS, _MEMORY_BYTES))
    for key, cap in limits:
        _, hard = resource.getrlimit(key)
        limit = cap if hard == resource.RLIM_INFINITY else min(cap, hard)
        resource.setrlimit(key, (limit, limit))


def main() -> None:
    _restrict()
    from pydantic import TypeAdapter

    from .files import MAX_BYTES, FileProblem, ImportTable, read_file
    from .portable import read_portable

    kind, selector = sys.argv[1:]
    selection = (
        json.loads(sys.stdin.buffer.readline(8192))
        if selector == "label"
        else int(selector)
    )
    data = sys.stdin.buffer.read(MAX_BYTES + 1)
    report = None
    try:
        if len(data) > MAX_BYTES:
            raise FileProblem("Files must be 10 MiB or smaller.")
        if kind == "etchbi":
            table, report = read_portable(data)
        else:
            table = read_file("data." + kind, data, selection)
        table_json = TypeAdapter(ImportTable).dump_json(table)
        report_json = report.model_dump_json().encode() if report else b"null"
        if len(table_json) + len(report_json) > 40 * 1024**2:
            raise FileProblem("Choose a smaller table or a smaller range of dates.")
        sys.stdout.buffer.write(
            b'{"table":' + table_json + b',"report":' + report_json + b"}"
        )
    except FileProblem as error:
        print(json.dumps({"error": str(error), "options": error.options}))


if __name__ == "__main__":
    main()
