export interface Pin {
  id: string
  workspace_id: string
  dataset_id: string
  conversation_id: string | null
  turn_id: string | null
  origin?: string
  title: string
  original_question: string
  sql: string
  widget_spec: Record<string, unknown>
  prose: string | null
  widget_catalog_version: string
  skill_version: string
  /** Vestigial. The stored column is still returned by the API, but nothing —
   * backend or frontend — branches on it, and pinning no longer asks for it.
   * Rolling and fixed windows were advertised for three phases without ever
   * being built; `refresh_paused` is the control that actually does something. */
  time_reference_mode: string
  last_refreshed_at: string | null
  last_refresh_started_at?: string | null
  last_result_rows: Record<string, unknown>[] | null
  last_refresh_error: string | null
  refresh_paused: boolean
  /**
   * Why this pin holds a number without its comparison pill.
   *
   * A pill is normally computed from a second query, and a pin only keeps one
   * when the arithmetic rebuilding it can be proven — otherwise the delta would
   * quietly go stale. When it cannot, the pill is dropped and this says so,
   * rather than letting half the pinned answer disappear without explanation.
   */
  comparison_unavailable_reason?: string | null
  soft_deleted_at: string | null
  created_at: string
  created_by: string | null
  dashboard_count: number
  semantic_layer_version?: string | null
  context_policy_version?: string | null
  archived_at?: string | null
  verification_status?: 'none' | 'verified' | 'needs_reverification'
  verified_at?: string | null
  accepted_paraphrases?: string[]
  current_version_id?: string | null
  last_result_version_id?: string | null
  result_is_stale?: boolean
}

export interface KeptAnswerChild {
  visual_id: string
  pin_id: string
  saved_pin_version_id: string
  pin: Pin
  recipe_version: KeptAnswerVersion | null
}

export interface KeptAnswerGroup {
  kind: 'answer'
  id: string
  title: string
  dataset_id: string
  original_question: string
  original_markdown: string
  created_at: string
  archived_at: string | null
  soft_deleted_at?: string | null
  source_provenance?: { written_at?: string; scope_label?: string; [key: string]: unknown }
  items: KeptAnswerChild[]
}

export interface VisualSavedItem {
  kind: 'visual'
  pin: Pin
}

export type SavedAnswerItem = KeptAnswerGroup | VisualSavedItem

export interface KeptAnswerRefreshOutcome {
  visual_id: string
  pin_id: string
  status: string
  error: string | null
  pin: Pin | null
}

export interface KeptAnswerRefreshResponse {
  kept_answer_id: string
  status: string
  items: KeptAnswerRefreshOutcome[]
}

export interface KeptAnswerVersion {
  id: string
  pin_id: string
  version: number
  sql: string
  statements: Record<string, unknown>[] | null
  widget_spec: Record<string, unknown>
  semantic_layer_version: string | null
  widget_catalog_version: string
  skill_version: string
  time_reference_mode: string
  change_reason: string
  changed_fields: string[]
  created_at: string
  created_by: string | null
}

export interface PinDependency {
  report_id: string
  title: string
}

export interface VerificationReview {
  pin_id: string
  version_id: string
  version: number
  question: string
  sql: string
  semantic_layer_version: string | null
  current_semantic_layer_version: string
  semantic_version_matches: boolean
  accepted_paraphrases: string[]
  blocking_reasons: string[]
}

import { authFetch } from '@/lib/auth'
import { readHttpErrorDetail } from '@/lib/httpErrorDetail'

/**
 * A pins request that failed, carrying the backend's own `detail` string when
 * the response had one.
 *
 * The split matters: `message` is a developer string (`createPin: 422 — …`)
 * for consoles and stack traces, while `detail` is the ONLY field that is fit
 * to show a user. Callers must read `pinErrorDetail(error)` rather than
 * `error.message` — rendering `message` is exactly the defect this shape
 * exists to make impossible (the pin dialog used to print `createPin: 403`).
 */
export interface PinsRequestError extends Error {
  detail: string | null
  status: number
}

/** Build the error for a failed pins response, reading the server's `detail`
 * explanation off the body. Always call this on the `!resp.ok` path — the
 * body is consumed here and must not be read again. */
async function pinsRequestFailed(resp: Response, operation: string): Promise<PinsRequestError> {
  const detail = await readHttpErrorDetail(resp)
  const error = new Error(
    detail ? `${operation}: ${resp.status} — ${detail}` : `${operation}: ${resp.status}`,
  ) as PinsRequestError
  error.detail = detail
  error.status = resp.status
  return error
}

/**
 * The statuses whose `detail` the backend actually WRITES AS USER COPY.
 *
 * This gate is the whole point, and its absence was a real defect caught in
 * review: a first version surfaced any `detail` the server sent, which merely
 * traded one internal string for a worse one. A 403 here is not bare —
 * `PermissionDenied` is serialised as `{"code": …, "detail": str(exc)}`
 * (`backend/api/app.py:106-115`), and those exception messages are internal
 * vocabulary: `"Missing dataset access: chat"`
 * (`backend/permissions/dataset_access.py:207`) and
 * `"Missing capability: pin_create"` (`backend/permissions/decorators.py:83`),
 * both pinned by `backend/api/tests/test_pins_api.py:1085-1089`. Those read
 * like real sentences while naming capability identifiers, which is worse than
 * the obvious code fragment they replaced. 404 is the same shape
 * (`"Pin not found for workspace"`).
 *
 * Only these statuses carry copy a person should read, verified against
 * `backend/api/routes/pins.py`:
 * - **409** — lifecycle conflicts such as archiving an answer still used by a report.
 * - **422** — the four pin-validity guards at :163, :168, :181, :197, e.g.
 *   "Only validated assistant turns can be pinned."
 * - **410** — :426, "Pin can no longer be restored".
 */
const USER_FACING_DETAIL_STATUSES: ReadonlySet<number> = new Set([409, 410, 422])

/** The HTTP status a pins failure carries, or `null` if it was not an HTTP
 * failure at all (a dropped socket rejects with a bare `TypeError`). */
export function pinErrorStatus(error: unknown): number | null {
  if (!error || typeof error !== 'object') return null
  const { status } = error as { status?: unknown }
  return typeof status === 'number' ? status : null
}

/**
 * The server explanation that is fit to show a user, or `null` when the caller
 * must supply its own copy. Returns `null` for every status outside
 * `USER_FACING_DETAIL_STATUSES` even when the response carried a `detail`.
 */
export function pinErrorDetail(error: unknown): string | null {
  const status = pinErrorStatus(error)
  if (status === null || !USER_FACING_DETAIL_STATUSES.has(status)) return null
  const { detail } = error as { detail?: unknown }
  return typeof detail === 'string' && detail ? detail : null
}

export async function listPins(
  workspaceId: string,
  datasetId: string,
  opts?: { includeDeleted?: boolean; includeArchived?: boolean },
): Promise<Pin[]> {
  const query = new URLSearchParams()
  if (opts?.includeDeleted) query.set('include_deleted', 'true')
  if (opts?.includeArchived) query.set('include_archived', 'true')
  const params = query.size > 0 ? `?${query.toString()}` : ''
  const resp = await authFetch(`/api/workspaces/${workspaceId}/datasets/${datasetId}/pins${params}`)
  if (!resp.ok) throw await pinsRequestFailed(resp, 'listPins')
  return resp.json()
}

/** List standalone Pins and complete saved Answers through the discriminated library API. */
export async function listSavedAnswers(
  workspaceId: string,
  datasetId: string,
  opts?: { includeDeleted?: boolean; includeArchived?: boolean },
): Promise<SavedAnswerItem[]> {
  const items: SavedAnswerItem[] = []
  const seenCursors = new Set<string>()
  let cursor: string | null = null
  do {
    const query = new URLSearchParams({ dataset_id: datasetId })
    if (opts?.includeDeleted) query.set('include_deleted', 'true')
    if (opts?.includeArchived) query.set('include_archived', 'true')
    if (cursor) query.set('cursor', cursor)
    const resp = await authFetch(`/api/workspaces/${workspaceId}/kept-answers?${query.toString()}`)
    if (!resp.ok) throw await pinsRequestFailed(resp, 'listSavedAnswers')
    const payload = (await resp.json()) as { items: SavedAnswerItem[]; next_cursor?: string | null }
    items.push(...payload.items)
    const next = payload.next_cursor ?? null
    if (next && seenCursors.has(next)) {
      const error = new Error('listSavedAnswers: repeated pagination cursor') as PinsRequestError
      error.detail = null
      error.status = 0
      throw error
    }
    if (next) seenCursors.add(next)
    cursor = next
  } while (cursor)
  return items
}

export async function getKeptAnswer(workspaceId: string, keptAnswerId: string): Promise<KeptAnswerGroup> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/kept-answers/${keptAnswerId}`)
  if (!resp.ok) throw await pinsRequestFailed(resp, 'getKeptAnswer')
  return resp.json()
}

export async function refreshKeptAnswer(
  workspaceId: string,
  keptAnswerId: string,
): Promise<KeptAnswerRefreshResponse> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/kept-answers/${keptAnswerId}/refresh`, {
    method: 'POST',
  })
  if (!resp.ok) throw await pinsRequestFailed(resp, 'refreshKeptAnswer')
  return resp.json()
}

export async function archiveKeptAnswer(workspaceId: string, id: string): Promise<KeptAnswerGroup> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/kept-answers/${id}/archive`, { method: 'POST' })
  if (!resp.ok) throw await pinsRequestFailed(resp, 'archiveKeptAnswer')
  return resp.json()
}

export async function unarchiveKeptAnswer(workspaceId: string, id: string): Promise<KeptAnswerGroup> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/kept-answers/${id}/unarchive`, { method: 'POST' })
  if (!resp.ok) throw await pinsRequestFailed(resp, 'unarchiveKeptAnswer')
  return resp.json()
}

export async function restoreKeptAnswer(workspaceId: string, id: string): Promise<KeptAnswerGroup> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/kept-answers/${id}/restore`, { method: 'POST' })
  if (!resp.ok) throw await pinsRequestFailed(resp, 'restoreKeptAnswer')
  return resp.json()
}

export async function deleteKeptAnswer(workspaceId: string, id: string): Promise<void> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/kept-answers/${id}`, { method: 'DELETE' })
  if (!resp.ok) throw await pinsRequestFailed(resp, 'deleteKeptAnswer')
}

/** Load one Pin by id. Kept ahead of its first caller for UX-026, whose plan
 * requires opening a Pin's detail directly by id rather than depending on the
 * library's current page/search containing it. */
export async function getPin(workspaceId: string, pinId: string): Promise<Pin> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/pins/${pinId}`)
  if (!resp.ok) throw await pinsRequestFailed(resp, 'getPin')
  return resp.json()
}

export async function softDeletePin(workspaceId: string, pinId: string): Promise<void> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/pins/${pinId}`, {
    method: 'DELETE',
  })
  if (!resp.ok) throw await pinsRequestFailed(resp, 'softDeletePin')
}

/** Undo a soft delete. Kept ahead of its first caller for the same reason as
 * `getPin`: UX-011's evidence is literally "Pin restore exists but is absent
 * from UI", and its plan is to wire this existing client into the shared
 * lifecycle rather than to write a new one. */
export async function restorePin(workspaceId: string, pinId: string): Promise<Pin> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/pins/${pinId}/restore`, {
    method: 'POST',
  })
  if (!resp.ok) throw await pinsRequestFailed(resp, 'restorePin')
  return resp.json()
}

/**
 * Pause or resume the scheduled refresh for one Pin.
 *
 * Pinning asks nothing about refresh — the reader saves the answer, then makes
 * this call later if they want it to stop moving. The backend keeps
 * `refresh_paused` meaning only "a person paused this": the give-up-after-
 * failures threshold is derived from `consecutive_failures` server-side, so a
 * manual retry can never silently resume a Pin someone stopped on purpose.
 */
export async function setPinRefreshPaused(
  workspaceId: string,
  pinId: string,
  paused: boolean,
): Promise<Pin> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/pins/${pinId}`, {
    method: 'PATCH',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ refresh_paused: paused }),
  })
  if (!resp.ok) throw await pinsRequestFailed(resp, 'setPinRefreshPaused')
  return resp.json()
}

export async function triggerRefresh(
  workspaceId: string,
  pinId: string,
): Promise<{ job_id: string }> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/pins/${pinId}/refresh`, {
    method: 'POST',
  })
  if (!resp.ok) throw await pinsRequestFailed(resp, 'triggerRefresh')
  return resp.json()
}

export async function listPinVersions(
  workspaceId: string,
  pinId: string,
): Promise<KeptAnswerVersion[]> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/pins/${pinId}/versions`)
  if (!resp.ok) throw await pinsRequestFailed(resp, 'listPinVersions')
  return resp.json()
}

export async function listPinDependencies(
  workspaceId: string,
  pinId: string,
): Promise<PinDependency[]> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/pins/${pinId}/dependencies`)
  if (!resp.ok) throw await pinsRequestFailed(resp, 'listPinDependencies')
  return resp.json()
}

export async function archivePin(workspaceId: string, pinId: string): Promise<Pin> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/pins/${pinId}/archive`, {
    method: 'POST',
  })
  if (!resp.ok) throw await pinsRequestFailed(resp, 'archivePin')
  return resp.json()
}

export async function unarchivePin(workspaceId: string, pinId: string): Promise<Pin> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/pins/${pinId}/unarchive`, {
    method: 'POST',
  })
  if (!resp.ok) throw await pinsRequestFailed(resp, 'unarchivePin')
  return resp.json()
}

export async function permanentlyErasePin(workspaceId: string, pinId: string): Promise<void> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/pins/${pinId}/permanent`, {
    method: 'DELETE',
  })
  if (!resp.ok) throw await pinsRequestFailed(resp, 'permanentlyErasePin')
}

export async function getVerificationReview(
  workspaceId: string,
  pinId: string,
): Promise<VerificationReview> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/pins/${pinId}/verification`)
  if (!resp.ok) throw await pinsRequestFailed(resp, 'getVerificationReview')
  return resp.json()
}

export async function verifyPin(
  workspaceId: string,
  pinId: string,
  acceptedParaphrases: string[],
): Promise<Pin> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/pins/${pinId}/verify`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ accepted_paraphrases: acceptedParaphrases }),
  })
  if (!resp.ok) throw await pinsRequestFailed(resp, 'verifyPin')
  return resp.json()
}

export async function revokePinVerification(workspaceId: string, pinId: string): Promise<Pin> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/pins/${pinId}/verify`, {
    method: 'DELETE',
  })
  if (!resp.ok) throw await pinsRequestFailed(resp, 'revokePinVerification')
  return resp.json()
}
