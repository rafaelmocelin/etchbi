import sharedSseEvents from '../../../../shared/sse-events.json'

import {
  DASHBOARD_OP_APPLIED_OPS,
  SSE_EVENT_SCHEMAS,
  SSE_EVENT_NAMES,
  abortAllSSEClients,
  createSSEClient,
  getActiveSSEClientCount,
  parseSSEStream,
} from '@/lib/sseClient'

describe('sseClient', () => {
  it('stays in lockstep with the shared event vocabulary', () => {
    expect(SSE_EVENT_NAMES).toEqual(sharedSseEvents.events)
    expect(Object.keys(SSE_EVENT_SCHEMAS)).toEqual(sharedSseEvents.events)
  })

  it('parses one backend-style frame for every SSE event', () => {
    const wirePayload = [
      'event: thinking_trace_entry',
      'data: {"text":"Planning the first query."}',
      '',
      'event: heartbeat',
      'data: {}',
      '',
      'event: query_started',
      'data: {"query_id":"query-1","sql":"select * from revenue","purpose":"Inspect revenue rows"}',
      '',
      'event: query_completed',
      'data: {"query_id":"query-1","row_count":42,"duration_ms":180}',
      '',
      'event: ask_clarification_started',
      'data: {"question":"Which region should I focus on?","options":["North","South"]}',
      '',
      'event: prose_chunk',
      'data: {"markdown":"Revenue increased week over week."}',
      '',
      'event: widget',
      'data: {"spec":{"widget":"prose","version":1,"markdown":"Revenue increased week over week."}}',
      '',
      'event: follow_ups',
      'data: {"items":[{"label":"Break that down by region","prefill":"Break revenue growth down by region."}]}',
      '',
      'event: dashboard_op_applied',
      'data: {"op":"report_edited","operation_id":"22222222-2222-2222-2222-222222222222","undoable":true,"summary":"Renamed the report."}',
      '',
      'event: done',
      'data: {}',
      '',
      'event: error',
      'data: {"code":"StatementTimeout","message":"The query timed out.","surface":"inline"}',
      '',
    ].join('\n')

    expect(parseSSEStream(wirePayload)).toEqual([
      {
        event: 'thinking_trace_entry',
        text: 'Planning the first query.',
      },
      {
        event: 'heartbeat',
      },
      {
        event: 'query_started',
        query_id: 'query-1',
        sql: 'select * from revenue',
        purpose: 'Inspect revenue rows',
      },
      {
        event: 'query_completed',
        query_id: 'query-1',
        row_count: 42,
        duration_ms: 180,
      },
      {
        event: 'ask_clarification_started',
        question: 'Which region should I focus on?',
        options: ['North', 'South'],
      },
      {
        event: 'prose_chunk',
        markdown: 'Revenue increased week over week.',
      },
      {
        event: 'widget',
        spec: {
          widget: 'prose',
          version: 1,
          markdown: 'Revenue increased week over week.',
        },
      },
      {
        event: 'follow_ups',
        items: [
          {
            label: 'Break that down by region',
            prefill: 'Break revenue growth down by region.',
          },
        ],
      },
      {
        event: 'dashboard_op_applied',
        op: 'report_edited',
        operation_id: '22222222-2222-2222-2222-222222222222',
        undoable: true,
        summary: 'Renamed the report.',
      },
      {
        event: 'done',
      },
      {
        event: 'error',
        code: 'StatementTimeout',
        message: 'The query timed out.',
        surface: 'inline',
      },
    ])
  })

  it('parses follow-up chips as a label and a composer prefill', () => {
    expect(
      parseSSEStream(
        [
          'event: follow_ups',
          'data: {"items":[{"label":"By region","prefill":"Break that down by region"}]}',
          '',
        ].join('\n'),
      ),
    ).toEqual([
      {
        event: 'follow_ups',
        items: [{ label: 'By region', prefill: 'Break that down by region' }],
      },
    ])
  })

  it('parses Keep eligibility on a chat done event', () => {
    expect(
      parseSSEStream(
        [
          'event: done',
          'data: {"turn_id":"turn-keep","state":"complete","keep_eligible":true}',
          '',
        ].join('\n'),
      ),
    ).toEqual([
      {
        event: 'done',
        turn_id: 'turn-keep',
        state: 'complete',
        keep_eligible: true,
      },
    ])
  })

  it('parses every dashboard operation event op', () => {
    const wirePayload = DASHBOARD_OP_APPLIED_OPS.map(
      (op) => `event: dashboard_op_applied\ndata: {"op":"${op}"}`,
    ).join('\n\n')

    expect(parseSSEStream(wirePayload)).toEqual(
      DASHBOARD_OP_APPLIED_OPS.map((op) => ({
        event: 'dashboard_op_applied',
        op,
      })),
    )
  })

  it('streams SSE frames from fetch responses for POST-backed streams', async () => {
    const encoder = new TextEncoder()
    const onEvent = vi.fn()
    const fetcher = vi.fn().mockResolvedValue(
      new Response(
        new ReadableStream<Uint8Array>({
          start(controller) {
            controller.enqueue(
              encoder.encode('event: thinking_trace_entry\ndata: {"text":"Planning"}\n\n'),
            )
            controller.enqueue(encoder.encode('event: done\ndata: {}\n\n'))
            controller.close()
          },
        }),
        { status: 200 },
      ),
    )

    createSSEClient('/api/chat', onEvent, {
      fetcher,
      fetchInit: { method: 'POST', body: JSON.stringify({ content: 'Hi' }) },
    })

    await vi.waitFor(() => expect(onEvent).toHaveBeenCalledTimes(2))
    expect(fetcher).toHaveBeenCalledWith('/api/chat', expect.objectContaining({ method: 'POST' }))
    expect(onEvent).toHaveBeenNthCalledWith(1, {
      event: 'thinking_trace_entry',
      text: 'Planning',
    })
    expect(onEvent).toHaveBeenNthCalledWith(2, { event: 'done' })
  })

  it('reports fetch SSE EOF before done or error as a transport error', async () => {
    const encoder = new TextEncoder()
    const onEvent = vi.fn()
    const onTransportError = vi.fn()
    const fetcher = vi.fn().mockResolvedValue(
      new Response(
        new ReadableStream<Uint8Array>({
          start(controller) {
            controller.enqueue(
              encoder.encode('event: thinking_trace_entry\ndata: {"text":"Planning"}\n\n'),
            )
            controller.close()
          },
        }),
        { status: 200 },
      ),
    )

    createSSEClient('/api/chat', onEvent, {
      fetcher,
      onTransportError,
    })

    await vi.waitFor(() => expect(onEvent).toHaveBeenCalledTimes(1))
    await vi.waitFor(() => expect(onTransportError).toHaveBeenCalledTimes(1))
  })

  it('separates app error events from transport errors', () => {
    const listeners = new Map<string, Array<(event: Event | MessageEvent<string>) => void>>()
    const onEvent = vi.fn()
    const onTransportError = vi.fn()

    createSSEClient('http://localhost:8000/stream', onEvent, {
      eventSourceFactory: () => ({
        addEventListener(type, listener) {
          listeners.set(type, [...(listeners.get(type) ?? []), listener])
        },
        close() {},
      }),
      onTransportError,
    })

    listeners.get('error')?.forEach((listener) =>
      listener(
        new MessageEvent('error', {
          data: JSON.stringify({
            code: 'StatementTimeout',
            message: 'The query timed out.',
            surface: 'inline',
          }),
        }),
      ),
    )

    expect(onEvent).toHaveBeenCalledWith({
      event: 'error',
      code: 'StatementTimeout',
      message: 'The query timed out.',
      surface: 'inline',
    })
    expect(onTransportError).not.toHaveBeenCalled()

    listeners.get('error')?.forEach((listener) => listener(new Event('error')))

    expect(onTransportError).toHaveBeenCalledTimes(1)
  })

  // UX-016: an in-flight stream must not keep receiving data once the
  // session backing it is dead. The session-recovery coordinator aborts
  // every open stream via this registry rather than each feature having to
  // remember to close its own.
  describe('abortAllSSEClients', () => {
    it('aborts an open fetch-based stream', async () => {
      let capturedSignal: AbortSignal | undefined
      const fetcher = vi.fn((_url: RequestInfo | URL, init?: RequestInit) => {
        capturedSignal = init?.signal ?? undefined
        return new Promise<Response>(() => {
          // never resolves — simulates a live SSE connection
        })
      })

      createSSEClient('/api/chat', vi.fn(), { fetcher })

      expect(capturedSignal?.aborted).toBe(false)
      abortAllSSEClients()
      expect(capturedSignal?.aborted).toBe(true)
    })

    it('closes an open EventSource-based stream', () => {
      const close = vi.fn()
      createSSEClient('http://localhost:8000/stream', vi.fn(), {
        eventSourceFactory: () => ({
          addEventListener() {},
          close,
        }),
      })

      abortAllSSEClients()

      expect(close).toHaveBeenCalledTimes(1)
    })

    it('does not call close twice when the caller also closes the client', async () => {
      const fetcher = vi.fn(() => new Promise<Response>(() => {}))
      const client = createSSEClient('/api/chat', vi.fn(), { fetcher })

      client.close()
      // abortAllSSEClients should be a no-op for a client already closed by
      // its owner — the registry drops it on close(), it is not double-freed.
      expect(() => abortAllSSEClients()).not.toThrow()
    })
  })

  // UX-016 follow-on defect (P2): the registry used to depend entirely on
  // every caller remembering to call `.close()` — ChatPage's transport-error
  // handler and Configurator's give-up branch both forgot, leaking an entry
  // per occurrence for the tab's lifetime. Both call sites are now fixed
  // directly, but a registry that depends on every future caller
  // remembering is the design that produced the bug. A fetch-transport SSE
  // client (unlike EventSource, which auto-reconnects on error and so must
  // stay trackable) is unambiguously done once its transport ends for any
  // reason — so it now deregisters itself, and an explicit `.close()`
  // remains available and idempotent for callers that still want it.
  describe('fetch-transport clients self-deregister on transport end', () => {
    it('removes itself from the registry on a transport error, with no explicit close() call', async () => {
      const encoder = new TextEncoder()
      const fetcher = vi.fn().mockResolvedValue(
        new Response(
          new ReadableStream<Uint8Array>({
            start(controller) {
              controller.enqueue(encoder.encode('event: thinking_trace_entry\ndata: {"text":"x"}\n\n'))
              controller.close()
            },
          }),
          { status: 200 },
        ),
      )
      const before = getActiveSSEClientCount()

      createSSEClient('/api/chat', vi.fn(), { fetcher, onTransportError: vi.fn() })
      expect(getActiveSSEClientCount()).toBe(before + 1)

      await vi.waitFor(() => expect(getActiveSSEClientCount()).toBe(before))
    })

    it('removes itself from the registry on a non-2xx HTTP response, with no explicit close() call', async () => {
      const fetcher = vi.fn().mockResolvedValue(new Response('nope', { status: 500 }))
      const before = getActiveSSEClientCount()

      createSSEClient('/api/chat', vi.fn(), { fetcher, onHttpError: vi.fn() })
      expect(getActiveSSEClientCount()).toBe(before + 1)

      await vi.waitFor(() => expect(getActiveSSEClientCount()).toBe(before))
    })

    it('removes itself once the stream completes normally (a terminal done/error event), before the caller closes it', async () => {
      const encoder = new TextEncoder()
      const fetcher = vi.fn().mockResolvedValue(
        new Response(
          new ReadableStream<Uint8Array>({
            start(controller) {
              controller.enqueue(encoder.encode('event: done\ndata: {}\n\n'))
              controller.close()
            },
          }),
          { status: 200 },
        ),
      )
      const before = getActiveSSEClientCount()

      const client = createSSEClient('/api/chat', vi.fn(), { fetcher })
      expect(getActiveSSEClientCount()).toBe(before + 1)

      await vi.waitFor(() => expect(getActiveSSEClientCount()).toBe(before))

      // The caller's own close() (as ChatPage/ConfiguratorPage do on `done`)
      // stays safe to call and idempotent.
      expect(() => client.close()).not.toThrow()
      expect(getActiveSSEClientCount()).toBe(before)
    })

    it('does not resurrect the registry entry if the caller also calls close() after transport error', async () => {
      const fetcher = vi.fn().mockResolvedValue(new Response('nope', { status: 500 }))
      const before = getActiveSSEClientCount()

      const client = createSSEClient('/api/chat', vi.fn(), { fetcher, onHttpError: vi.fn() })
      await vi.waitFor(() => expect(getActiveSSEClientCount()).toBe(before))

      expect(() => client.close()).not.toThrow()
      expect(getActiveSSEClientCount()).toBe(before)
    })
  })
})
