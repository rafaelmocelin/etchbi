import { authFetch } from '@/lib/auth'

export interface TraceTokens {
  input: number
  output: number
  cache_read: number
  cache_write: number
}

export interface TraceLlmCall {
  turn_id: string | null
  purpose: string
  model_id: string
  skill_role: string | null
  skill_version: string | null
  tokens: TraceTokens
  cost_usd_estimated: string
  usage_unknown: boolean
  started_at: string | null
  completed_at: string | null
  context_manifest: TraceContextManifest
  context_policy_version: string | null
  reasoning_effort?: string | null
  first_byte_ms?: number | null
  first_reasoning_ms?: number | null
  first_content_ms?: number | null
  stream_end_ms?: number | null
  reasoning_tokens?: number | null
  transport_attempts?: number | null
  tool_metadata?: Array<Record<string, unknown>>
}

export interface TraceContextSection {
  name: string
  status: 'included' | 'omitted' | 'truncated'
  source_type: string
  source_id: string | null
  source_version: string | null
  estimated_chars: number
  estimated_tokens: number
  cacheable: boolean
  omission_reason: string | null
  truncation_reason: string | null
  selected_ids: string[]
  omitted_ids: string[]
}

export interface TraceContextManifest {
  version?: number
  policy_version?: string
  role?: string
  workspace_id?: string
  dataset_id?: string | null
  sections?: TraceContextSection[]
  estimated_chars?: number
  estimated_tokens?: number
  omitted_sections?: string[]
  truncated_sections?: string[]
}

export interface TraceSqlRun {
  sql: string
  purpose: string
  duration_ms: number
  row_count: number
  result_sample: Record<string, unknown>[]
  /** The query the model's Answer stands behind (the chart and Keep use it). */
  designated?: boolean
}

export interface TraceFeedbackAggregate {
  positive: number
  negative: number
}

export interface TraceFeedbackEntry {
  submitted_by: string
  rating: 1 | -1
  reason_code: string | null
  comment: string | null
  submitted_at: string
}

export interface TraceFeedback {
  aggregate: TraceFeedbackAggregate
  entries: TraceFeedbackEntry[] | null
}

export interface TraceTimeAccounting {
  span_ms: number
  model_ms: number
  sql_ms: number
  unexplained_ms: number
  calls_recorded: number
  calls_missing_timing: number
}

/** An error EtchBI sent back to the model for one of its tool calls. */
export interface TraceToolError {
  tool: string
  error: string
  /** The call's arguments as JSON, cut to 8 KB. */
  input: string
}

/** Narration (`text`) or an error sent back to the model (`tool_error`). */
export interface TraceEntry {
  text?: string
  tool_error?: TraceToolError
  timeline_seq?: number
}

export interface TraceRecord {
  turn_id: string
  state: 'complete' | 'incomplete'
  thinking_trace: TraceEntry[]
  sql_runs: TraceSqlRun[]
  llm_calls: TraceLlmCall[]
  widget_spec: Record<string, unknown> | null
  semantic_layer_version: string | null
  context_policy_version: string | null
  feedback: TraceFeedback
  time_accounting?: TraceTimeAccounting
}

class TraceApiError extends Error {
  code: string

  constructor(code: string, message: string) {
    super(message)
    this.name = 'TraceApiError'
    this.code = code
  }
}

export async function getTrace(conversationId: string, turnId: string): Promise<TraceRecord> {
  const response = await authFetch(tracePath(conversationId, turnId))
  return readJson<TraceRecord>(response)
}

function tracePath(conversationId: string, turnId: string): string {
  return `/api/conversations/${conversationId}/turns/${turnId}/trace`
}

async function readJson<T>(response: Response): Promise<T> {
  const text = await response.text()
  const body = text ? (JSON.parse(text) as unknown) : null
  if (!response.ok) {
    const message =
      typeof body === 'object' &&
      body !== null &&
      'detail' in body &&
      typeof body.detail === 'string'
        ? body.detail
        : `Request failed with status ${response.status}`
    const code =
      typeof body === 'object' && body !== null && 'code' in body && typeof body.code === 'string'
        ? body.code
        : 'TRACE_API_ERROR'
    throw new TraceApiError(code, message)
  }
  return body as T
}
