import { authFetch, getActiveWorkspaceId } from '@/lib/auth'

export interface KeepVisualResult {
  kind?: 'visual'
  report_id: string | null
  tile_id: string | null
  pin_id: string
  operation_id: string | null
  title: string
  created_report: boolean
  run_continuation: boolean
}

export interface KeepAnswerResult {
  kind: 'answer'
  kept_answer_id: string
  title: string
  visual_count: number
  items: Array<{
    visual_id: string
    pin_id: string
    saved_pin_version_id: string
  }>
}

/** Whole-answer Keep is a saved group; visual and legacy Keep remain Pin-shaped. */
export type KeepResult = KeepAnswerResult | KeepVisualResult

export type KeepTurnOptions =
  | { scope: 'answer' }
  | { scope: 'visual'; visualId: string }

export interface ConversationCanvas {
  report_id: string
  title: string
  visibility: string
}

export interface AppliedContextEntry {
  entry_id: string
  key: string
  category: string
  content: string
  trust_level: string
  source_kind: string
  active: boolean
  superseded_by: string | null
}

export interface AppliedContext {
  conversation_id: string
  dataset_id: string
  selected: AppliedContextEntry[]
  omitted_entry_ids: string[]
  clarification: string | null
}

function workspacePath(): string {
  return `/api/workspaces/${getActiveWorkspaceId()}`
}

async function readJson<T>(response: Response): Promise<T> {
  const text = await response.text()
  const body = text ? (JSON.parse(text) as unknown) : null
  if (!response.ok) {
    throw new Error(editErrorMessage(body, response.status))
  }
  return body as T
}

function editErrorMessage(body: unknown, status: number): string {
  if (typeof body === 'object' && body !== null && 'detail' in body) {
    const detail = (body as { detail: unknown }).detail
    if (typeof detail === 'string' && detail) return detail
    if (
      typeof detail === 'object' &&
      detail !== null &&
      'summary' in detail &&
      typeof (detail as { summary: unknown }).summary === 'string'
    ) {
      return (detail as { summary: string }).summary
    }
  }
  return `Request failed (${status})`
}

export interface ConversationEditInput {
  tool: string
  arguments?: Record<string, unknown>
  selected_tile_id?: string | null
  expected_version: number
  utterance?: string
}

export interface ConversationEditResult {
  status: string
  operation_id: string | null
  dashboard_version: number | null
  summary: string | null
  undoable: boolean
  clarification: string | null
  incompatibilities: string[]
}

export async function applyConversationEdit(
  conversationId: string,
  payload: ConversationEditInput,
): Promise<ConversationEditResult> {
  const response = await authFetch(
    `${workspacePath()}/conversations/${conversationId}/edits`,
    {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        tool: payload.tool,
        arguments: payload.arguments ?? {},
        selected_tile_id: payload.selected_tile_id ?? null,
        expected_version: payload.expected_version,
        utterance: payload.utterance ?? '',
      }),
    },
  )
  const text = await response.text()
  const body = text ? (JSON.parse(text) as unknown) : null
  if (!response.ok) {
    const detail =
      typeof body === 'object' && body !== null && 'detail' in body
        ? (body as { detail: unknown }).detail
        : body
    if (typeof detail === 'object' && detail !== null && 'status' in detail) {
      return detail as ConversationEditResult
    }
    throw new Error(editErrorMessage(body, response.status))
  }
  return body as ConversationEditResult
}

/** Keep a visual or a complete answer. Omitted options preserve legacy behavior. */
export async function keepTurn(
  conversationId: string,
  turnId: string,
  options?: string | KeepTurnOptions,
): Promise<KeepResult> {
  const body = typeof options === 'string'
    ? { scope: 'visual', visual_id: options }
    : options?.scope === 'answer'
      ? { scope: 'answer' }
      : options?.scope === 'visual'
        ? { scope: 'visual', visual_id: options.visualId }
        : null
  const response = await authFetch(
    `${workspacePath()}/conversations/${conversationId}/turns/${turnId}/keep`,
    body
      ? {
          method: 'POST',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify(body),
        }
      : { method: 'POST' },
  )
  return readJson<KeepResult>(response)
}

export async function getConversationCanvas(
  conversationId: string,
): Promise<ConversationCanvas | null> {
  const response = await authFetch(`${workspacePath()}/conversations/${conversationId}/canvas`)
  if (response.status === 404) return null
  return readJson<ConversationCanvas>(response)
}

export async function correctMemoryEntry(
  conversationId: string,
  entryId: string,
  content: string,
): Promise<AppliedContextEntry> {
  const response = await authFetch(
    `${workspacePath()}/conversations/${conversationId}/memory/${encodeURIComponent(
      entryId,
    )}/correct`,
    {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ content }),
    },
  )
  return readJson<AppliedContextEntry>(response)
}

export async function forgetMemoryEntry(
  conversationId: string,
  entryId: string,
): Promise<void> {
  const response = await authFetch(
    `${workspacePath()}/conversations/${conversationId}/memory/${encodeURIComponent(
      entryId,
    )}/forget`,
    { method: 'POST' },
  )
  if (!response.ok) {
    throw new Error(`Unable to forget that (${response.status}).`)
  }
}

export async function getAppliedContext(conversationId: string): Promise<AppliedContext> {
  const response = await authFetch(
    `${workspacePath()}/conversations/${conversationId}/applied-context`,
  )
  return readJson<AppliedContext>(response)
}
