from __future__ import annotations

from collections.abc import AsyncIterable, AsyncIterator, Iterable

from fastapi.responses import StreamingResponse

from backend.shared.sse_events import TypedSSEEvent


def serialize_sse_event(event: TypedSSEEvent) -> bytes:
    payload_json = event.payload.model_dump_json(exclude_none=True)
    return f"event: {event.event.value}\ndata: {payload_json}\n\n".encode()


async def _stream_events(
    generator: AsyncIterable[TypedSSEEvent] | Iterable[TypedSSEEvent],
) -> AsyncIterator[bytes]:
    if isinstance(generator, AsyncIterable):
        async for event in generator:
            yield serialize_sse_event(event)
        return

    for event in generator:
        yield serialize_sse_event(event)


def event_stream(
    generator: AsyncIterable[TypedSSEEvent] | Iterable[TypedSSEEvent],
) -> StreamingResponse:
    return StreamingResponse(
        _stream_events(generator),
        media_type="text/event-stream",
    )
