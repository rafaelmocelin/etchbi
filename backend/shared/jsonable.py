from __future__ import annotations

import json
from typing import cast


def json_safe(value: object) -> object:
    return json.loads(json.dumps(value, default=str))


def json_safe_rows(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], json_safe(rows))
