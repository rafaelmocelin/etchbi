import type { ConnectionEngine } from '@/features/connections/connectionEngine'
import type { ModelSetup } from '@/components/ModelSetupHint'
import { authFetch, getActiveWorkspaceId } from '@/lib/auth'
import { createSSEClient, type SSEClient, type SSEEvent } from '@/lib/sseClient'
import type { AnalysisReadiness } from '@/lib/analysisReadiness'
import { ordinaryAnalysisBlockMessage } from '@/lib/analysisReadiness'

export interface DatasetSummary {
  model_setup?: ModelSetup
  engine?: ConnectionEngine
  file_source?: { name: string } | null
  id: string
  display_name?: string
  table_name: string
  starter_questions: string[] | null
  semantic_layer: Record<string, unknown>
  // Deterministic profiler output (row_count, column_count, per-column
  // min/max, etc — see backend/semantic/profiler.py). Already returned by
  // GET /datasets/{id}; only the frontend type omitted it.
  profiling: Record<string, unknown>
  schema_version: string
  can_view_trace: boolean
  can_edit_semantic_layer: boolean
  can_chat: boolean
  can_manage_access: boolean
  can_pin: boolean
  dataset_refresh_paused: boolean
  analysis_readiness?: AnalysisReadiness
}

export interface ConversationSummary {
  id: string
  title: string | null
  created_at: string
  soft_deleted_at: string | null
  archived_at?: string | null
}

/** One visual of an answer: a query and chart request EtchBI drew, in the model's order. */
export interface AnswerVisualRecord {
  id: string
  title?: string | null
  sql?: string
  chart?: Record<string, unknown> | null
  query_id?: string | null
  widget_spec: Record<string, unknown> | null
}

export interface ConversationTurnRecord {
  id: string
  role: 'user' | 'assistant'
  /** Server creation time used to bound recovery checks for persisted turns. */
  created_at?: string
  content: string | null
  sql_runs: Array<{
    query_id?: string
    sql?: string
    purpose?: string
    row_count?: number
    duration_ms?: number
    result_sample?: Record<string, unknown>[]
    error_code?: string
    error?: string
    timeline_seq?: number
    trace_timeline_seq?: number | null
    designated?: boolean
  }>
  widget_spec: Record<string, unknown> | null
  /** The answer's visuals in order; null on a turn written before visual blocks. */
  visuals?: AnswerVisualRecord[] | null
  seeded_from_pin_id?: string | null
  seeded_mode?: 'open' | 'regenerate' | null
  thinking_trace: Array<{ text?: string; timeline_seq?: number }>
  follow_ups: Array<{
    label: string
    prefill: string
  }>
  state: 'streaming' | 'complete' | 'incomplete'
  keep_eligible?: boolean
  keep_ineligible_reason?: string | null
  /** Keep's decision per visual of the answer, by visual id. */
  visual_keep?: Record<string, { eligible: boolean; reason: string | null }> | null
  /** Persisted whole-answer and independent visual Keep state. */
  kept_answer_id?: string | null
  kept_visual_ids?: string[] | null
  semantic_layer_version?: string | null
  /** Exact typed report operations applied by this turn. Empty on older turns. */
  operation_ids?: string[]
}

export interface ConversationDetail extends ConversationSummary {
  turns: ConversationTurnRecord[]
  undone_operation_ids?: string[]
}

export interface ConversationRecord {
  id: string
}

export class ChatApiError extends Error {
  status: number
  code: string
  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'ChatApiError'
    this.status = status
    this.code = code
  }
}

export function memberAnalysisBlockedMessage(
  readiness: AnalysisReadiness | null | undefined,
): string | null {
  return ordinaryAnalysisBlockMessage(readiness)
}

export async function getDataset(datasetId: string): Promise<DatasetSummary> {
  const r = await authFetch(`${datasetsPath()}/${datasetId}`)
  return readJson<DatasetSummary>(r)
}

export async function createConversation(datasetId: string): Promise<ConversationRecord> {
  const r = await authFetch(`${datasetsPath()}/${datasetId}/conversations`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({}),
  })
  return readJson<ConversationRecord>(r)
}

export async function listConversations(
  datasetId: string,
  includeDeleted = false,
  includeArchived = false,
): Promise<ConversationSummary[]> {
  const params = new URLSearchParams()
  if (includeDeleted) {
    params.set('include_deleted', 'true')
  }
  if (includeArchived) {
    params.set('include_archived', 'true')
  }
  const search = params.toString()
  const r = await authFetch(
    `${datasetsPath()}/${datasetId}/conversations${search ? `?${search}` : ''}`,
  )
  return readJson<ConversationSummary[]>(r)
}

export async function getConversation(conversationId: string): Promise<ConversationDetail> {
  const r = await authFetch(`${workspacePath()}/conversations/${conversationId}`)
  return readJson<ConversationDetail>(r)
}

export async function softDeleteConversation(conversationId: string): Promise<void> {
  const r = await authFetch(`${workspacePath()}/conversations/${conversationId}`, {
    method: 'DELETE',
  })
  await readJson<null>(r)
}

export async function restoreConversation(conversationId: string): Promise<ConversationSummary> {
  const r = await authFetch(`${workspacePath()}/conversations/${conversationId}/restore`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({}),
  })
  return readJson<ConversationSummary>(r)
}

export async function setConversationArchived(
  conversationId: string,
  archived: boolean,
): Promise<ConversationSummary> {
  const action = archived ? 'archive' : 'unarchive'
  const r = await authFetch(`${workspacePath()}/conversations/${conversationId}/${action}`, {
    method: 'POST',
  })
  return readJson<ConversationSummary>(r)
}

/** A turn's answer, one visual, a saved answer group, or a legacy Pin. */
export type AddToReportRef =
  | { turn_id: string; scope?: 'answer' | 'visual'; visual_id?: string }
  | { kept_answer_id: string; visual_id?: string }
  | { pin_id: string }

export function postMessage(
  datasetId: string,
  conversationId: string,
  text: string,
  onEvent: (event: SSEEvent) => void,
  onTransportError?: () => void,
  selected?: { selectedTileId?: string; expectedVersion?: number },
  /** Ask the model to add an Answer to the report: a turn of this
   *  conversation or a Kept Answer. Exactly one of the two. */
  addToReport?: AddToReportRef,
  requestId?: string,
  onHttpError?: (status: number, detail: string | null) => void,
): SSEClient {
  return createSSEClient(chatSSEPath(datasetId, conversationId), onEvent, {
    fetcher: authFetch,
    fetchInit: {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        content: text,
        ...(requestId ? { request_id: requestId } : {}),
        ...(selected?.selectedTileId
          ? { selected_tile_id: selected.selectedTileId }
          : {}),
        ...(selected?.expectedVersion != null
          ? { expected_version: selected.expectedVersion }
          : {}),
        ...(addToReport ? { add_to_report: addToReport } : {}),
      }),
    },
    onTransportError,
    onHttpError,
  })
}

export function chatSSEPath(_datasetId: string, conversationId: string): string {
  return `${workspacePath()}/conversations/${conversationId}/messages`
}

function workspacePath(): string {
  return `/api/workspaces/${getActiveWorkspaceId()}`
}

function datasetsPath(): string {
  return `${workspacePath()}/datasets`
}

async function readJson<T>(response: Response): Promise<T> {
  const text = await response.text()
  const body = text ? (JSON.parse(text) as unknown) : null
  if (!response.ok) {
    const message =
      typeof body === 'object' && body !== null && 'detail' in body && typeof (body as Record<string, unknown>).detail === 'string'
        ? (body as Record<string, string>).detail
        : `Request failed with status ${response.status}`
    const code =
      typeof body === 'object' && body !== null && 'code' in body && typeof (body as Record<string, unknown>).code === 'string'
        ? (body as Record<string, string>).code
        : 'CHAT_API_ERROR'
    throw new ChatApiError(response.status, code, message)
  }
  return body as T
}
