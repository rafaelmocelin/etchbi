import { z } from 'zod'

import sharedSseEvents from '../../../shared/sse-events.json'
import { readHttpErrorDetail } from './httpErrorDetail'

export const DASHBOARD_OP_APPLIED_OPS = ['report_built', 'report_edited'] as const

const ThinkingTraceEntrySchema = z.object({
  text: z.string(),
  /** True when `text` is one provider token delta continuing the narration
   *  block already streaming. Consumers append deltas to the open block; a
   *  non-delta entry always starts its own. Optional so a backend that predates
   *  streamed narration still parses. */
  delta: z.boolean().optional(),
})

const HeartbeatSchema = z.object({})

const QueryStartedSchema = z.object({
  query_id: z.string(),
  sql: z.string(),
  purpose: z.string(),
})

const QueryCompletedSchema = z.object({
  query_id: z.string(),
  row_count: z.number().int().nonnegative(),
  duration_ms: z.number().int().nonnegative(),
  result_sample: z.array(z.record(z.string(), z.unknown())).optional(),
})

const QueryFailedSchema = z.object({
  query_id: z.string(),
  duration_ms: z.number().int().nonnegative(),
  error_code: z.string(),
  message: z.string(),
})

const AskClarificationStartedSchema = z.object({
  question_id: z.string().optional(),
  question: z.string(),
  options: z.array(z.string()).default([]),
})

const ProseChunkSchema = z.object({
  markdown: z.string(),
})

const WidgetSchema = z.object({
  spec: z.record(z.string(), z.unknown()),
  visual_id: z.string().nullable().optional(),
})

const FollowUpItemSchema = z.object({
  label: z.string(),
  prefill: z.string(),
})

const FollowUpsSchema = z.object({
  items: z.array(FollowUpItemSchema).default([]),
})

const DashboardOpAppliedSchema = z.object({
  op: z.enum(DASHBOARD_OP_APPLIED_OPS),
  // The persisted operation row this event corresponds to, whether it can be
  // undone, and its timeline copy.
  operation_id: z.string().optional(),
  undoable: z.boolean().optional(),
  summary: z.string().optional(),
})

const DoneSchema = z.object({
  turn_id: z.string().optional(),
  state: z.enum(['complete', 'incomplete']).optional(),
  // Chat `done` stamps Keep eligibility so the button can enable without a
  // reload. Other surfaces omit both fields.
  keep_eligible: z.boolean().optional(),
  keep_ineligible_reason: z.string().nullable().optional(),
  // Keep's decision per visual of the answer, by visual id.
  visual_keep: z
    .record(z.string(), z.object({ eligible: z.boolean(), reason: z.string().nullable() }))
    .optional(),
  operation_ids: z.array(z.string()).optional(),
})

const ErrorSchema = z.object({
  code: z.string(),
  message: z.string(),
  surface: z.enum(['none', 'banner', 'inline', 'user']),
})

export const SSE_EVENT_SCHEMAS = {
  thinking_trace_entry: ThinkingTraceEntrySchema,
  heartbeat: HeartbeatSchema,
  query_started: QueryStartedSchema,
  query_completed: QueryCompletedSchema,
  query_failed: QueryFailedSchema,
  ask_clarification_started: AskClarificationStartedSchema,
  prose_chunk: ProseChunkSchema,
  widget: WidgetSchema,
  follow_ups: FollowUpsSchema,
  dashboard_op_applied: DashboardOpAppliedSchema,
  done: DoneSchema,
  error: ErrorSchema,
} as const

type EventName = keyof typeof SSE_EVENT_SCHEMAS
type EventPayloadByName = {
  [K in EventName]: z.infer<(typeof SSE_EVENT_SCHEMAS)[K]>
}

export type ThinkingTraceEntry = {
  event: 'thinking_trace_entry'
} & EventPayloadByName['thinking_trace_entry']

export type Heartbeat = {
  event: 'heartbeat'
} & EventPayloadByName['heartbeat']

export type QueryStarted = {
  event: 'query_started'
} & EventPayloadByName['query_started']

export type QueryCompleted = {
  event: 'query_completed'
} & EventPayloadByName['query_completed']

export type QueryFailed = {
  event: 'query_failed'
} & EventPayloadByName['query_failed']

export type AskClarificationStarted = {
  event: 'ask_clarification_started'
} & z.infer<typeof AskClarificationStartedSchema>

export type ProseChunk = {
  event: 'prose_chunk'
} & EventPayloadByName['prose_chunk']

export type Widget = {
  event: 'widget'
} & EventPayloadByName['widget']

export type FollowUps = {
  event: 'follow_ups'
} & EventPayloadByName['follow_ups']

export type DashboardOpApplied = {
  event: 'dashboard_op_applied'
} & EventPayloadByName['dashboard_op_applied']

export type Done = {
  event: 'done'
} & EventPayloadByName['done']

export type Error = {
  event: 'error'
} & EventPayloadByName['error']

export type SSEEvent =
  | ThinkingTraceEntry
  | Heartbeat
  | QueryStarted
  | QueryCompleted
  | QueryFailed
  | AskClarificationStarted
  | ProseChunk
  | Widget
  | FollowUps
  | DashboardOpApplied
  | Done
  | Error

export const SSE_EVENT_NAMES = sharedSseEvents.events as EventName[]

export interface EventSourceLike {
  addEventListener(type: string, listener: (event: MessageEvent<string> | Event) => void): void
  close(): void
}

export interface SSEClientOptions {
  eventSourceFactory?: (url: string) => EventSourceLike
  fetcher?: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
  fetchInit?: RequestInit
  onTransportError?: (event: Event) => void
  /** Fetch transport only: called instead of onTransportError when the
   * response is non-2xx before any stream opened, with the HTTP status and
   * the JSON `detail` string when the body carries one (e.g. a 404 for a
   * stale selected tile). */
  onHttpError?: (status: number, detail: string | null) => void
}

export interface SSEClient {
  close(): void
}

export function parseSSEFrame(frame: string): SSEEvent {
  const lines = frame
    .split(/\r?\n/)
    .map((line) => line.trimEnd())
    .filter(Boolean)

  let eventName: string | undefined
  const dataLines: string[] = []

  for (const line of lines) {
    if (line.startsWith('event:')) {
      eventName = line.slice('event:'.length).trim()
      continue
    }

    if (line.startsWith('data:')) {
      dataLines.push(line.slice('data:'.length).trimStart())
    }
  }

  if (eventName === undefined) {
    throw new Error('Missing SSE event name.')
  }

  if (!(eventName in SSE_EVENT_SCHEMAS)) {
    throw new Error(`Unknown SSE event: ${eventName}`)
  }

  const payload = JSON.parse(dataLines.join('\n')) as unknown
  const event = eventName as EventName

  return {
    event,
    ...SSE_EVENT_SCHEMAS[event].parse(payload),
  } as SSEEvent
}

export function parseSSEStream(stream: string): SSEEvent[] {
  return stream
    .split(/\r?\n\r?\n/)
    .map((frame) => frame.trim())
    .filter((frame) => frame.length > 0)
    .map(parseSSEFrame)
}

// UX-016: every open stream registers here so a session-recovery transition
// (frontend/src/lib/sessionRecovery.ts) can abort all of them in one call —
// an in-flight Chat/dashboard-authoring/configurator SSE stream must not
// keep delivering data once the session backing it is dead. This module has
// no knowledge of auth; sessionRecovery.ts imports `abortAllSSEClients`,
// never the other way around.
const activeClients = new Set<SSEClient>()

export function abortAllSSEClients(): void {
  const clients = Array.from(activeClients)
  activeClients.clear()
  for (const client of clients) {
    client.close()
  }
}

/** Exposed for tests and for future health/observability use — a registry
 * whose size can be inspected is a registry whose leaks are provable, not
 * just theorized. Not otherwise used in product code. */
export function getActiveSSEClientCount(): number {
  return activeClients.size
}

function trackClient(client: SSEClient): SSEClient {
  const tracked: SSEClient = {
    close() {
      activeClients.delete(tracked)
      client.close()
    },
  }
  activeClients.add(tracked)
  return tracked
}

export function createSSEClient(
  url: string,
  onEvent: (event: SSEEvent) => void,
  options: SSEClientOptions = {},
): SSEClient {
  if (options.fetcher !== undefined || options.fetchInit !== undefined) {
    // Self-registering: see createFetchSSEClient — a fetch-backed stream
    // deregisters itself the moment its transport ends, for any reason, so
    // a caller that forgets to call `.close()` on transport/HTTP error (the
    // bug this fixed twice — ChatPage's onTransportError, Configurator's
    // give-up branch) can no longer leak a registry entry.
    return createFetchSSEClient(url, onEvent, options)
  }

  const source =
    options.eventSourceFactory?.(url) ?? (new EventSource(url) as unknown as EventSourceLike)

  for (const eventName of SSE_EVENT_NAMES) {
    source.addEventListener(eventName, (message) => {
      if (!(message instanceof MessageEvent)) {
        return
      }

      onEvent(parseSSEFrame(`event: ${eventName}\ndata: ${message.data}\n`))
    })
  }

  if (options.onTransportError !== undefined) {
    source.addEventListener('error', (event) => {
      if (event instanceof MessageEvent) {
        return
      }

      options.onTransportError?.(event)
    })
  }

  // Native EventSource auto-reconnects on a transport error unless closed,
  // so — unlike the fetch path below — it must stay registered (and
  // abortable) through a transport error; only an explicit `.close()` (or
  // `abortAllSSEClients()`) ends it.
  return trackClient({
    close() {
      source.close()
    },
  })
}

// UX-016 follow-on (P2): a fetch-backed SSE stream has no such thing as "may
// still be alive" once its transport ends — there is no native retry to
// preserve, unlike EventSource above. So this client removes itself from
// the registry at every exit point (HTTP error, null body, transport error,
// or the stream simply reaching EOF, terminal event or not) instead of
// only when a caller remembers to call `.close()`. `.close()` itself stays
// available and is idempotent, so callers that already call it (as the
// `done`/`error` SSE-event handlers do) see no change in behavior.
function createFetchSSEClient(
  url: string,
  onEvent: (event: SSEEvent) => void,
  options: SSEClientOptions,
): SSEClient {
  const abortController = new AbortController()
  const fetcher = options.fetcher ?? fetch
  let sawTerminalEvent = false
  let closed = false

  const handleEvent = (event: SSEEvent) => {
    if (event.event === 'done' || event.event === 'error') {
      sawTerminalEvent = true
    }
    onEvent(event)
  }

  const client: SSEClient = {
    close() {
      if (closed) {
        return
      }
      closed = true
      activeClients.delete(client)
      abortController.abort()
    },
  }
  activeClients.add(client)

  void (async () => {
    try {
      const response = await fetcher(url, {
        ...options.fetchInit,
        signal: abortController.signal,
      })

      if (!response.ok) {
        if (options.onHttpError !== undefined) {
          const detail = await readHttpErrorDetail(response)
          options.onHttpError(response.status, detail)
        } else {
          options.onTransportError?.(new Event('error'))
        }
        client.close()
        return
      }

      if (response.body === null) {
        options.onTransportError?.(new Event('error'))
        client.close()
        return
      }

      await readSSEBody(response.body, handleEvent)
      if (!abortController.signal.aborted && !sawTerminalEvent) {
        options.onTransportError?.(new Event('error'))
      }
      client.close()
    } catch {
      if (!abortController.signal.aborted) {
        options.onTransportError?.(new Event('error'))
      }
      client.close()
    }
  })()

  return client
}

async function readSSEBody(
  body: ReadableStream<Uint8Array>,
  onEvent: (event: SSEEvent) => void,
): Promise<void> {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { done, value } = await reader.read()
    if (done) {
      break
    }

    buffer += decoder.decode(value, { stream: true })
    buffer = drainSSEFrames(buffer, onEvent)
  }

  buffer += decoder.decode()
  drainSSEFrames(buffer, onEvent)
}

function drainSSEFrames(buffer: string, onEvent: (event: SSEEvent) => void): string {
  const normalized = buffer.replace(/\r\n/g, '\n')
  const frames = normalized.split('\n\n')
  const remainder = frames.pop() ?? ''

  for (const frame of frames) {
    const trimmed = frame.trim()
    if (trimmed) {
      onEvent(parseSSEFrame(trimmed))
    }
  }

  return remainder
}
