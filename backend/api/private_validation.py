"""Validation errors that never echo what the client sent.

FastAPI's default 422 body repeats each failing value under `input` (for a missing
field or a model-level error that is the whole request body) and sometimes under
`ctx`. On routes whose body carries a password or an invitation token that would
reflect credentials back, so these routes keep only each error's type, location and
message.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine, Sequence
from typing import Any

from fastapi import Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

_KEPT_KEYS = ("type", "loc", "msg")


def private_validation_errors(errors: Sequence[Any]) -> list[dict[str, Any]]:
    return [
        {key: error[key] for key in _KEPT_KEYS if key in error}
        for error in errors
        if isinstance(error, dict)
    ]


class PrivateValidationRoute(APIRoute):
    """An `APIRoute` whose request-validation errors carry no submitted values."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def private_handler(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                raise RequestValidationError(
                    private_validation_errors(exc.errors())
                ) from None

        return private_handler
