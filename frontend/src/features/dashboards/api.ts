import type { ModelSetup } from '@/components/ModelSetupHint'
import { authFetch } from '@/lib/auth'
import { readHttpErrorDetail } from '@/lib/httpErrorDetail'
import type { AnalysisReadiness } from '@/lib/analysisReadiness'
import type { CsvExportSource, PublishReadiness } from './lib/publication'

// Re-exported so every caller of the publish flow imports its types from
// this module, the same as every other dashboard type, rather than reaching
// into `./lib/publication` directly.
export type {
  CsvExportSource,
  DraftChangeKind,
  PublishBlocker,
  PublishBlockerCode,
  PublishGap,
  PublishReadiness,
  PublishRefusalDetail,
  PublishSourceOutage,
  RecipeChange,
  RecipeChangeReason,
} from './lib/publication'

export type DashboardVisibility = 'private' | 'dataset' | 'workspace'

/** One tile's placement + widget kind, as surfaced on the list endpoint for the
 * grouped-gallery mini layout preview (dashboards list redesign). Absent /
 * partial on older rows — callers must degrade gracefully (empty array). */
export interface TilePreview {
  kind: string | null
  title: string | null
  x: number
  y: number
  w: number
  h: number
}

export interface Dashboard {
  id: string
  workspace_id: string
  dataset_id: string
  title: string
  layout: Record<string, unknown>[]
  version: number
  soft_deleted_at: string | null
  archived_at?: string | null
  created_at: string
  created_by: string | null
  authoring_conversation_id?: string | null
  /** All list-surface fields below are optional and additive — the backend
   * list endpoint is being extended in parallel (dashboards list redesign).
   * Callers must fall back: tile_count from non-decoration layout items,
   * last_edited_at from created_at, tile_previews from an empty array,
   * visibility from 'private'. */
  visibility?: DashboardVisibility
  tile_count?: number
  last_edited_at?: string
  needs_attention?: boolean
  tile_previews?: TilePreview[]
}

export interface LayoutItem {
  i: string
  x: number
  y: number
  w: number
  h: number
  item_type?: 'pin' | 'decoration'
  widget_override?: Record<string, unknown> | null
  widget_spec?: Record<string, unknown> | null
  pin_title_override?: string | null
  user_placed?: boolean
}

/** A report's period, as the model submitted it (ADR 0024). A fixed period's
 * `end` is exclusive; a preset resolves against the Dataset's latest data date
 * at view time. */
export type ReportPeriodSpec =
  | { kind: 'fixed'; start: string; end: string }
  | { kind: 'preset'; preset: string }

/** The selected period and the one before it, as ISO dates. `*_end` is
 * exclusive: a window over August 2026 ends on 2026-09-01. */
export interface PeriodWindow {
  period_start: string
  period_end: string
  previous_start: string
  previous_end: string
}

/** What a view's Reading was written for: the window it was read against and
 * any population filters in force. */
export interface ReadingLabel extends Partial<PeriodWindow> {
  /** The displayed result can change even when the selection stays the same. */
  result_status?: 'changed' | 'unverified'
  /** Read directly from a portable Report, which may have no date column. */
  file_snapshot?: boolean
  written_at?: string
  filters?: Array<{ column: string; values: Array<string | null> }>
  /** The breakdown column the Reading was written for, when the view has one. */
  breakdown?: string
}

/** One column a report view can be grouped by. `label` is optional; the column
 * is formatted for display when it is absent. */
export interface BreakdownOption {
  column: string
  label?: string | null
}

/** The columns a report view can be grouped by (readers and editors switch it
 * from the tile header). `default` names one of `options`. */
export interface BreakdownDeclaration {
  options: BreakdownOption[]
  default: string
}

export interface HydratedLayoutItem extends LayoutItem {
  item_type?: 'pin' | 'decoration'
  pin_unavailable: boolean
  pin_title: string | null
  pin_original_question?: string | null
  pin_result_columns: string[]
  widget_spec: Record<string, unknown> | null
  refresh_status: 'ok' | 'refreshing' | 'failed' | 'paused' | null
  last_refreshed_at: string | null
  last_refresh_error: string | null
  drift_status: string[]
  // Provenance for the tile origin badge; absent on legacy pins / decorations.
  origin?: 'harvested' | 'generated' | 'manual' | null
  // Originating conversation turn, so the tile's "view trace" can deep-link.
  source_turn_id?: string | null
  source_conversation_id?: string | null
  /** Report views only (ADR 0024): whether the view's SQL has period slots, so
   * the Period control moves it. Null on any other tile. */
  period_applies?: boolean | null
  /** Report views only: whether the view's SQL reads the previous period, so
   * the Period control may say "vs Jul 2026". Null on any other tile, and on
   * publications made before the field existed. */
  period_compares?: boolean | null
  /** The period the view was built for. Present on report views only. */
  period_default?: ReportPeriodSpec | null
  /** Columns the view can be grouped by; null or absent when it cannot be. */
  breakdown?: BreakdownDeclaration | null
  /** What the view's Reading was written for. Present on report views only. */
  reading_label?: ReadingLabel | null
  /** The view's Reading, as the model wrote it (report views only). */
  reading?: string | null
  /** Report views only (RB-11): the conditions the view's own SQL puts on its
   * rows (`is_manual = false`), and whether they differ from the other views'. */
  population?: string[] | null
  population_differs?: boolean | null
}

/** A requested section the report does not cover; carried verbatim as an
 * acknowledged gap on a publication. */
export type PendingSection = Record<string, unknown>

/** Authoring-workspace metadata returned on hydration for editors (story 67):
 * whether a durable authoring conversation exists, when it last moved, and
 * whether the most recent AI work failed. */
export interface DashboardAuthoringMeta {
  has_authoring_conversation: boolean
  last_activity_at: string | null
  last_turn_failed: boolean
}

export interface HydratedDashboard {
  id: string
  workspace_id: string
  dataset_id: string
  title: string
  visibility: DashboardVisibility
  layout: HydratedLayoutItem[]
  version: number
  soft_deleted_at: string | null
  authoring_conversation_id?: string | null
  created_at: string
  created_by: string | null
  can_edit?: boolean
  can_manage_sharing?: boolean
  /** Editors receive the mutable draft; readers receive one immutable publication. */
  is_draft?: boolean
  published_version?: number | null
  /** Whether the draft differs from the last publication. Editor-only — a
   * viewer never sees a draft, so this is always null for them. */
  has_unpublished_changes?: boolean | null
  /** Whether an editor has explicitly accepted the current title (REP-012 /
   * UX 8.1). Editor-only — null for a viewer. */
  title_accepted?: boolean | null
  published_at?: string | null
  published_last_refreshed_at?: string | null
  published_refresh_error?: string | null
  published_refresh_started_at?: string | null
  published_is_stale?: boolean
  freshness_policy_seconds?: number
  refresh_schedule?: 'off' | 'daily'
  /** Dataset data anchor (`MAX(canonical_timestamp)`) for the
   * "Latest data available" label; null until first computed. */
  latest_data_date?: string | null
  /** Declared control bar; null until an editor declares filter kinds or
   * cascading dependencies. */
  controls?: DashboardControls | null
  /** Saved control selections attached to the share token that opened this dashboard. */
  saved_view?: DashboardSavedView | null
  /** Failed tile specs covering a requested_section that did not build
   * successfully. Present after a partial build; cleared when a retry
   * succeeds. See slice 20 (#221). */
  pending_sections?: PendingSection[]
  /** Authoring metadata for the docked AI panel; editors only, null otherwise. */
  authoring?: DashboardAuthoringMeta | null
}

export interface ReportVersion {
  id: string
  version: number
  source_dashboard_version: number
  title: string
  layout: Record<string, unknown>[]
  controls: DashboardControls | null
  tile_snapshots: Record<string, Record<string, unknown>>
  acknowledged_gaps: PendingSection[]
  last_refreshed_at: string | null
  last_refresh_error: string | null
  refresh_started_at: string | null
  published_at: string
  published_by: string | null
  is_current: boolean
}

export interface UpdateDashboardPayload {
  title?: string
  layout?: LayoutItem[]
  expected_version?: number
}

export interface UpdateDashboardVisibilityPayload {
  visibility: DashboardVisibility
}

export interface SwapOption {
  widget: string
  compatible: boolean
  reason: string | null
}

/**
 * How a filter behaves on the control bar.
 *
 * - `multi_select`: zero or more values; "(All)" means the filter is removed
 *   from state entirely and no predicate is sent (new dimension values are
 *   never silently excluded).
 * - `required_single`: exactly one value, no "(All)" — it can only be
 *   switched, never cleared.
 *
 * Selections live in local UI state today; the kind is structured so a
 * dashboard-persisted control declaration (control bar, phase 15 slice 5)
 * can carry the same field later.
 */
export type DashboardFilterKind = 'multi_select' | 'required_single'

export interface DashboardFilter {
  column: string
  values: Array<string | null>
  kind: DashboardFilterKind
}

/**
 * One declared filter on the dashboard's control bar (phase 15 slice 4).
 *
 * `depends_on` names the cascading parent column: when the parent has an
 * active selection, this filter's live value list is narrowed to values that
 * exist under it.
 */
export interface ControlFilterDeclaration {
  column: string
  kind: DashboardFilterKind
  depends_on: string | null
}

/** Version-stamped `controls` blob persisted on the dashboard row. */
export interface DashboardControls {
  version: 1
  /** The report's Period control (ADR 0024): the default period every
   * period-slotted view is filled with. */
  period?: ReportPeriodSpec | null
  filters: ControlFilterDeclaration[]
}

export interface FilterValuesResponse {
  column: string
  values: Array<string | null>
  /** True when the live list was cut at the server-side cap (200). */
  truncated: boolean
}

export interface DashboardDateRange {
  preset: string
  /** Absolute bounds — only present for the `custom` preset. Relative
   * presets are tokens resolved server-side against the Dataset's
   * latest data date at view time. */
  start?: string
  end?: string
  label: string
}

export interface DashboardTileDataQuery {
  filters: DashboardFilter[]
  dateRange?: DashboardDateRange | null
  forceRefresh?: boolean
}

export interface DashboardSavedView {
  version: 1
  filters: DashboardFilter[]
  date_range?: DashboardDateRange | null
}

export interface TileDataResponse {
  widget_spec?: Record<string, unknown>
  applied_columns: string[]
  /** Filter columns this tile does not narrow, including `constrained_columns`. */
  not_affected_columns: string[]
  /** Report views only: filter columns the view's own SQL already sets, so the
   * filter left it alone. A subset of `not_affected_columns`. */
  constrained_columns?: string[]
  date_range_status?: 'applied' | 'not_affected' | 'failed'
  empty_reason?: string
  reason?: string
  /** Machine-readable reason why the view's period comparison was omitted. */
  comparison_unavailable_reason?: string
  /** Report views only (ADR 0024). False when the view's SQL has no period
   * slots, so the Period control does not move it. */
  period_applies?: boolean
  /** Report views only: whether the view's SQL reads the previous period. */
  period_compares?: boolean
  /** The SQL that ran with the slots filled. Editors and trace viewers only. */
  executed_sql?: string
  /** The window this response was computed for. Null when the view has no
   * period slots. */
  window?: PeriodWindow | null
  reading_label?: ReadingLabel | null
  /** False when the Reading was written for a different window than the one
   * on screen. */
  reading_matches?: boolean
  /** This query reads a replacement file. The original summary no longer applies. */
  reading_obsolete?: boolean
  /** The breakdown column this response was computed for; null or absent when
   * the view has none or the default applies. */
  breakdown?: string | null
}

export interface DashboardDatasetSummary {
  schema_version?: string
  can_chat?: boolean
  model_setup?: ModelSetup
  display_name?: string
  table_name: string
  semantic_layer: Record<string, unknown>
  analysis_readiness?: AnalysisReadiness
}

export type DashboardShareRole = 'admin' | 'member' | 'viewer'

export interface DashboardShareViewer {
  id: string
  email: string
  display_name: string
  role: DashboardShareRole
  has_viewer_grant: boolean
  has_dataset_access?: boolean
}

export interface DashboardShareLink {
  id: string
  created_at: string
  expires_at: string | null
  share_url: string | null
  saved_view?: DashboardSavedView | null
}

export interface DashboardShares {
  viewers: DashboardShareViewer[]
  links: DashboardShareLink[]
}

export class DashboardsApiError extends Error {
  readonly status: number
  /** The refusal's typed code (e.g. `title_required`, `version_conflict`) —
   * null when the response carried no structured `detail`, or carried a
   * bare string (`readHttpErrorDetail`'s shape) rather than `{code, message}`. */
  readonly code: string | null
  /** The tile a per-tile refusal (e.g. `result_not_current`) names, so a
   * caller can route the error straight to that tile without re-parsing. */
  readonly tileId: string | null

  constructor(
    status: number,
    message: string,
    options?: { code?: string | null; tileId?: string | null },
  ) {
    super(message)
    this.name = 'DashboardsApiError'
    this.status = status
    this.code = options?.code ?? null
    this.tileId = options?.tileId ?? null
  }
}

/** A structured `{code, message, tile_id?}` refusal body, as the publish
 * endpoint returns on a 422. Distinct from the plain-string `detail` other
 * dashboard routes use (`readHttpErrorDetail`) — this reads only the shape
 * publish refusals actually carry, and returns null for anything else
 * (including a bare string) so callers fall back to the generic label. */
async function readStructuredErrorDetail(
  resp: Response,
): Promise<{ code: string | null; message: string | null; tileId: string | null } | null> {
  try {
    const body = (await resp.json()) as { detail?: unknown }
    const detail = body.detail
    if (typeof detail !== 'object' || detail === null) return null
    const record = detail as Record<string, unknown>
    return {
      code: typeof record.code === 'string' ? record.code : null,
      message: typeof record.message === 'string' ? record.message : null,
      tileId: typeof record.tile_id === 'string' ? record.tile_id : null,
    }
  } catch {
    return null
  }
}

async function _checked(resp: Response, label: string): Promise<Response> {
  if (!resp.ok) {
    const structured = await readStructuredErrorDetail(resp)
    throw new DashboardsApiError(resp.status, structured?.message ?? `${label}: ${resp.status}`, {
      code: structured?.code ?? null,
      tileId: structured?.tileId ?? null,
    })
  }
  return resp
}

export async function listDashboards(
  workspaceId: string,
  datasetId: string,
  opts?: { includeDeleted?: boolean; includeArchived?: boolean },
): Promise<Dashboard[]> {
  const query = new URLSearchParams()
  if (opts?.includeDeleted) query.set('include_deleted', 'true')
  if (opts?.includeArchived) query.set('include_archived', 'true')
  const suffix = query.size ? `?${query}` : ''
  const resp = await authFetch(`/api/workspaces/${workspaceId}/datasets/${datasetId}/dashboards${suffix}`)
  await _checked(resp, 'listDashboards')
  return resp.json()
}

export async function getDashboard(
  workspaceId: string,
  dashboardId: string,
  options?: { shareToken?: string | null; source?: 'published' },
): Promise<HydratedDashboard> {
  const query = buildDashboardQuery(options?.shareToken, options?.source)
  const resp = await authFetch(`/api/workspaces/${workspaceId}/dashboards/${dashboardId}${query}`)
  await _checked(resp, 'getDashboard')
  return resp.json()
}

export async function updateDashboard(
  workspaceId: string,
  dashboardId: string,
  payload: UpdateDashboardPayload,
): Promise<HydratedDashboard> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/dashboards/${dashboardId}`, {
    method: 'PUT',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(payload),
  })
  await _checked(resp, 'updateDashboard')
  return resp.json()
}

export async function publishReport(
  workspaceId: string,
  dashboardId: string,
  payload: {
    expected_version: number
    acknowledged_gap_keys?: string[]
    acknowledge_source_outage?: boolean
  },
): Promise<ReportVersion> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/dashboards/${dashboardId}/publish`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(payload),
  })
  await _checked(resp, 'publishReport')
  return resp.json()
}

/** The pre-flight the Publish dialog opens on: every blocker, gap, and the
 * source-outage state, plus what changed since the last publish. Computed
 * fresh server-side every time — never cached across a dialog session,
 * because an autosave flush or another editor's edit can change the answer
 * between opening the dialog and clicking Publish. */
export async function getPublishReadiness(
  workspaceId: string,
  dashboardId: string,
): Promise<PublishReadiness> {
  const resp = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/publish-readiness`,
  )
  await _checked(resp, 'getPublishReadiness')
  return resp.json()
}

export async function listReportVersions(
  workspaceId: string,
  dashboardId: string,
): Promise<ReportVersion[]> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/dashboards/${dashboardId}/versions`)
  await _checked(resp, 'listReportVersions')
  return resp.json()
}

export async function refreshPublishedReport(
  workspaceId: string,
  dashboardId: string,
): Promise<{
  status: 'refreshed' | 'failed'
  error: string | null
  report: ReportVersion
}> {
  const resp = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/published/refresh`,
    { method: 'POST' },
  )
  await _checked(resp, 'refreshPublishedReport')
  return resp.json()
}

export async function updateReportRefreshPolicy(
  workspaceId: string,
  dashboardId: string,
  payload: { freshness_policy_seconds: number; refresh_schedule: 'off' | 'daily' },
): Promise<HydratedDashboard> {
  const response = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/refresh-policy`,
    {
      method: 'PUT',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
  await _checked(response, 'updateReportRefreshPolicy')
  return response.json()
}

export interface DashboardExportFile {
  blob: Blob
  filename: string
}

/** A leading colon is outside the legacy column:value grammar. Keep normal
 * requests small while preserving missing values, empty text and spacing. */
export function filterParameter(column: string, value: string | null): string {
  if (value === null) return `:missing:${column}`
  return `${column}:${value}`
}

function appendTileDataQuery(search: URLSearchParams, queryInput: DashboardTileDataQuery): void {
  for (const filter of queryInput.filters) {
    for (const value of filter.values) search.append('filters', filterParameter(filter.column, value))
  }
  if (queryInput.dateRange) {
    if (queryInput.dateRange.preset !== 'custom') {
      search.set('date_preset', queryInput.dateRange.preset)
    } else if (queryInput.dateRange.start && queryInput.dateRange.end) {
      search.set('date_range', `${queryInput.dateRange.start}:${queryInput.dateRange.end}`)
    }
  }
}

function exportFilename(response: Response, fallback: string): string {
  const disposition = response.headers.get('content-disposition') ?? ''
  return disposition.match(/filename="([^"]+)"/)?.[1] ?? fallback
}

export async function exportDashboardTileCsv(
  workspaceId: string,
  dashboardId: string,
  tileId: string,
  queryInput: DashboardTileDataQuery,
  options?: { source?: CsvExportSource; shareToken?: string | null; breakdown?: string },
): Promise<DashboardExportFile> {
  const search = new URLSearchParams({ timezone: Intl.DateTimeFormat().resolvedOptions().timeZone })
  appendTileDataQuery(search, queryInput)
  if (options?.breakdown) {
    search.set('breakdown', options.breakdown)
  }
  if (options?.shareToken !== undefined && options.shareToken !== null) {
    search.set('share_token', options.shareToken)
    search.set('source', 'published')
  } else if (options?.source) {
    search.set('source', options.source)
  }
  const response = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/tiles/${tileId}/export.csv?${search.toString()}`,
  )
  await _checked(response, 'exportDashboardTileCsv')
  return { blob: await response.blob(), filename: exportFilename(response, 'artifact.csv') }
}

export async function exportPublishedReportPdf(
  workspaceId: string,
  dashboardId: string,
  queryInput: DashboardTileDataQuery,
  options?: { shareToken?: string | null },
): Promise<DashboardExportFile> {
  const search = new URLSearchParams({ timezone: Intl.DateTimeFormat().resolvedOptions().timeZone })
  appendTileDataQuery(search, queryInput)
  if (options?.shareToken !== undefined && options.shareToken !== null) {
    search.set('share_token', options.shareToken)
  }
  const response = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/export.pdf?${search.toString()}`,
  )
  await _checked(response, 'exportPublishedReportPdf')
  return { blob: await response.blob(), filename: exportFilename(response, 'report.pdf') }
}

/** Restoring is itself an undoable structural edit — the response carries the
 * `dashboard_operations` row it was recorded as, so the caller can offer
 * Undo through the same operation-undo client as every other edit. */
export interface RestoreReportVersionResponse extends HydratedDashboard {
  operation_id: string
}

export async function restoreReportVersion(
  workspaceId: string,
  dashboardId: string,
  reportVersion: number,
  payload: { expected_version: number },
): Promise<RestoreReportVersionResponse> {
  const resp = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/versions/${reportVersion}/restore`,
    {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
  await _checked(resp, 'restoreReportVersion')
  return resp.json()
}

export async function updateDashboardVisibility(
  workspaceId: string,
  dashboardId: string,
  payload: UpdateDashboardVisibilityPayload,
): Promise<HydratedDashboard> {
  const resp = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/visibility`,
    {
      method: 'PUT',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
  await _checked(resp, 'updateDashboardVisibility')
  return resp.json()
}

export async function getDashboardShares(
  workspaceId: string,
  dashboardId: string,
): Promise<DashboardShares> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/dashboards/${dashboardId}/shares`)
  await _checked(resp, 'getDashboardShares')
  return resp.json()
}

export async function grantDashboardViewer(
  workspaceId: string,
  dashboardId: string,
  userId: string,
): Promise<DashboardShareViewer> {
  const resp = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/shares/viewers/${userId}`,
    {
      method: 'PUT',
    },
  )
  await _checked(resp, 'grantDashboardViewer')
  return resp.json()
}

export async function revokeDashboardViewer(
  workspaceId: string,
  dashboardId: string,
  userId: string,
): Promise<void> {
  const resp = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/shares/viewers/${userId}`,
    {
      method: 'DELETE',
    },
  )
  await _checked(resp, 'revokeDashboardViewer')
}

export async function createDashboardShareLink(
  workspaceId: string,
  dashboardId: string,
  payload?: { saved_view?: DashboardSavedView | null },
): Promise<DashboardShareLink> {
  const resp = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/shares/links`,
    {
      method: 'POST',
      ...(payload
        ? {
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify(payload),
          }
        : {}),
    },
  )
  await _checked(resp, 'createDashboardShareLink')
  return resp.json()
}

export async function revokeDashboardShareLink(
  workspaceId: string,
  dashboardId: string,
  linkId: string,
): Promise<void> {
  const resp = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/shares/links/${linkId}`,
    {
      method: 'DELETE',
    },
  )
  await _checked(resp, 'revokeDashboardShareLink')
}

export async function saveDashboard(
  workspaceId: string,
  dashboardId: string,
  payload: UpdateDashboardPayload,
): Promise<HydratedDashboard> {
  return updateDashboard(workspaceId, dashboardId, payload)
}

export async function softDeleteDashboard(workspaceId: string, dashboardId: string): Promise<void> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/dashboards/${dashboardId}`, {
    method: 'DELETE',
  })
  await _checked(resp, 'softDeleteDashboard')
}

export async function restoreDashboard(
  workspaceId: string,
  dashboardId: string,
): Promise<HydratedDashboard> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/dashboards/${dashboardId}/restore`, {
    method: 'POST',
  })
  await _checked(resp, 'restoreDashboard')
  return resp.json()
}

export async function setDashboardArchived(
  workspaceId: string,
  dashboardId: string,
  archived: boolean,
): Promise<Dashboard> {
  const action = archived ? 'archive' : 'unarchive'
  const resp = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/${action}`,
    { method: 'POST' },
  )
  await _checked(resp, 'setDashboardArchived')
  return resp.json()
}

export async function openReportConversation(
  workspaceId: string,
  dashboardId: string,
): Promise<string> {
  const resp = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/conversation`,
    { method: 'POST' },
  )
  await _checked(resp, 'openReportConversation')
  const body: { conversation_id: string } = await resp.json()
  return body.conversation_id
}

export async function getSwapOptions(
  workspaceId: string,
  dashboardId: string,
  tileId: string,
): Promise<SwapOption[]> {
  const resp = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/tiles/${tileId}/swap-options`,
  )
  await _checked(resp, 'getSwapOptions')
  const data = (await resp.json()) as { options: SwapOption[] }
  return data.options
}

export async function swapTileWidget(
  workspaceId: string,
  dashboardId: string,
  tileId: string,
  targetWidget: string,
): Promise<Record<string, unknown>> {
  const resp = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/tiles/${tileId}/swap`,
    {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ target_widget: targetWidget }),
    },
  )
  await _checked(resp, 'swapTileWidget')
  return resp.json()
}

export async function reorderTileColumns(
  workspaceId: string,
  pinId: string,
  columnOrder: string[],
): Promise<{ id: string; widget_spec: Record<string, unknown> }> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/pins/${pinId}`, {
    method: 'PATCH',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ column_order: columnOrder }),
  })
  await _checked(resp, 'reorderTileColumns')
  return resp.json()
}

export async function getDashboardDataset(
  workspaceId: string,
  datasetId: string,
): Promise<DashboardDatasetSummary> {
  const resp = await authFetch(`/api/workspaces/${workspaceId}/datasets/${datasetId}`)
  await _checked(resp, 'getDashboardDataset')
  return resp.json()
}

export async function fetchFilterValues(
  workspaceId: string,
  dashboardId: string,
  column: string,
  upstreamFilters: DashboardFilter[],
  options?: { shareToken?: string | null },
): Promise<FilterValuesResponse> {
  const search = new URLSearchParams({ column })
  for (const filter of upstreamFilters) {
    // Same wire format as tile data: repeated same-column params merge into
    // one IN predicate server-side.
    for (const value of filter.values) {
      search.append('filters', filterParameter(filter.column, value))
    }
  }
  if (options?.shareToken) {
    search.set('share_token', options.shareToken)
  }
  const resp = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/filter-values?${search.toString()}`,
  )
  await _checked(resp, 'fetchFilterValues')
  return resp.json()
}

export async function updateDashboardControls(
  workspaceId: string,
  dashboardId: string,
  controls: DashboardControls,
): Promise<HydratedDashboard> {
  const resp = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/controls`,
    {
      method: 'PUT',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(controls),
    },
  )
  await _checked(resp, 'updateDashboardControls')
  return resp.json()
}

export async function fetchTileData(
  workspaceId: string,
  dashboardId: string,
  tileId: string,
  queryInput: DashboardTileDataQuery,
  options?: { shareToken?: string | null; source?: 'published'; breakdown?: string },
): Promise<TileDataResponse> {
  const search = new URLSearchParams()
  appendTileDataQuery(search, queryInput)
  if (queryInput.forceRefresh) {
    search.set('force_refresh', 'true')
  }
  if (options?.shareToken) {
    search.set('share_token', options.shareToken)
  }
  if (options?.source) {
    search.set('source', options.source)
  }
  // Sent only for a non-default breakdown selection; see `breakdownRequestParam`.
  if (options?.breakdown) {
    search.set('breakdown', options.breakdown)
  }
  const query = search.toString()
  const resp = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/tiles/${tileId}/data${query ? `?${query}` : ''}`,
  )
  await _checked(resp, 'fetchTileData')
  return resp.json()
}

export interface UpdateReadingResult {
  title: string
  reading: string
  reading_label: ReadingLabel
  operation_id: string
}

/**
 * Update reading (ADR 0024): rewrite one report view's Reading and its label
 * for the selection on screen; the title is kept (the response echoes it, so
 * nothing here reads a new one). The body carries the same selection the
 * tile-data request used, in the same wire forms. Throws a
 * `DashboardsApiError` with the server's message on 403/404/409/502.
 */
export async function updateReading(
  workspaceId: string,
  dashboardId: string,
  tileId: string,
  queryInput: DashboardTileDataQuery,
  options?: { breakdown?: string },
): Promise<UpdateReadingResult> {
  const search = new URLSearchParams()
  appendTileDataQuery(search, queryInput)
  const resp = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/tiles/${tileId}/reading`,
    {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        filters: search.getAll('filters'),
        date_range: search.get('date_range'),
        date_preset: search.get('date_preset'),
        ...(queryInput.forceRefresh ? { force_refresh: true } : {}),
        ...(options?.breakdown ? { breakdown: options.breakdown } : {}),
      }),
    },
  )
  if (!resp.ok) {
    throw new DashboardsApiError(
      resp.status,
      await _detailOr(resp, `updateReading: ${resp.status}`),
    )
  }
  return resp.json()
}

function buildDashboardQuery(shareToken?: string | null, source?: 'published'): string {
  const search = new URLSearchParams()
  if (shareToken) search.set('share_token', shareToken)
  if (source) search.set('source', source)
  const query = search.toString()
  return query ? `?${query}` : ''
}

export type DashboardOperationStatus = 'applied' | 'undone' | 'failed' | 'noop'

/** One structured operation timeline item. `seq` is present on fetched items;
 * live-appended items (from `dashboard_op_applied`) omit it. */
export interface DashboardOperationItem {
  id: string
  seq?: number
  op_type: string
  status: DashboardOperationStatus
  summary: string
  created_at: string
  undoable: boolean
  undone_at?: string | null
}

export interface DashboardOperationsPage {
  items: DashboardOperationItem[]
  next_cursor: string | null
}

export interface UndoDashboardOperationResponse {
  operation: DashboardOperationItem
  dashboard: HydratedDashboard
}

export async function listDashboardOperations(
  workspaceId: string,
  dashboardId: string,
  options?: { limit?: number; cursor?: string | null },
): Promise<DashboardOperationsPage> {
  const search = new URLSearchParams()
  if (options?.limit !== undefined) search.set('limit', String(options.limit))
  if (options?.cursor) search.set('cursor', options.cursor)
  const query = search.toString()
  const resp = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/operations${query ? `?${query}` : ''}`,
  )
  await _checked(resp, 'listDashboardOperations')
  return resp.json()
}

/** Read a JSON `{detail}` body off an error response so 409/404 copy can be
 * shown plainly, falling back to a generic label. */
async function _detailOr(resp: Response, fallback: string): Promise<string> {
  return (await readHttpErrorDetail(resp)) ?? fallback
}

export async function undoDashboardOperation(
  workspaceId: string,
  dashboardId: string,
  operationId: string,
): Promise<UndoDashboardOperationResponse> {
  const resp = await authFetch(
    `/api/workspaces/${workspaceId}/dashboards/${dashboardId}/operations/${operationId}/undo`,
    { method: 'POST' },
  )
  if (!resp.ok) {
    throw new DashboardsApiError(
      resp.status,
      await _detailOr(resp, `undoDashboardOperation: ${resp.status}`),
    )
  }
  return resp.json()
}
