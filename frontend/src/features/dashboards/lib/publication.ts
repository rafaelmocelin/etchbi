/**
 * Render-boundary derivations for report publication (P9 — publish immutable
 * reports and refresh safely).
 *
 * `GET .../publish-readiness` and a publish refusal's `detail` are both typed,
 * machine-shaped payloads. This module is the single place that turns them
 * into copy + a recoverable action, so `PublishDialog`, the report header, and
 * the conversation canvas toolbar never invent their own strings and never
 * disagree about what a code means. Nothing here calls the network or reads
 * the DOM — nothing here can drift from the last `readiness` fetch, because it
 * is only ever handed one.
 */

export type PublishBlockerCode =
  | 'title_required'
  | 'invalid_artifact'
  | 'result_not_current'
  | 'cached_result_too_old'

export interface PublishBlocker {
  code: PublishBlockerCode | string
  tile_id: string | null
  tile_title: string | null
  message: string
}

export interface PublishGap {
  key: string
  title: string | null
  message: string
}

export interface PublishSourceOutage {
  required: boolean
  tile_ids: string[]
  oldest_cached_at: string | null
  max_age_seconds: number
}

export type DraftChangeKind = 'title' | 'layout' | 'controls'

export type RecipeChangeReason = 'recipe_revised' | 'added' | 'removed'

export interface RecipeChange {
  tile_id: string
  tile_title: string | null
  reason: RecipeChangeReason
}

export interface PublishReadiness {
  dashboard_version: number
  can_publish: boolean
  blockers: PublishBlocker[]
  gaps: PublishGap[]
  source_outage: PublishSourceOutage
  published_version: number | null
  has_unpublished_changes: boolean
  draft_changes: DraftChangeKind[]
  recipe_changes: RecipeChange[]
  /** The draft's current (stripped) title — the title-acceptance prompt's
   * starting point (REP-012 / UX 8.1). */
  title: string
  /** Whether an editor has explicitly accepted `title` via the dashboard
   * update endpoint. False for a placeholder/empty title even when the
   * stored `accepted_title` happens to match it. */
  title_accepted: boolean
  /** Structured title-readiness signal — the backend's own classification of
   * `title`/`title_accepted`, so the inline title-acceptance prompt no
   * longer has to infer state by pattern-matching a blocker's message text
   * (that broke the moment the copy changed). Optional only to tolerate a
   * readiness payload from a backend that predates this field; see the tiny
   * fallback in `titleAcceptancePrompt` below. */
  title_status?: TitleStatus
}

export type TitleStatus = 'accepted' | 'needs_confirmation' | 'needs_name'

/** The 422 refusal vocabulary — a superset of `PublishBlockerCode`: the two
 * extra codes (`unacknowledged_gaps`, `source_outage_ack_required`) name a
 * missing acknowledgement rather than a tile problem, so they route to the
 * gap/outage sections of the dialog instead of the blocker list. */
export type PublishRefusalCode =
  | PublishBlockerCode
  | 'unacknowledged_gaps'
  | 'source_outage_ack_required'

export interface PublishRefusalDetail {
  code: string
  message: string
  tile_id?: string | null
}

// ---------------------------------------------------------------------------
// Publication status — shared by the report header and the canvas toolbar.
// ---------------------------------------------------------------------------

export type PublicationStatusTone = 'draft' | 'unpublished-changes' | 'published'

export interface PublicationStatus {
  label: string
  tone: PublicationStatusTone
}

/** `has_unpublished_changes` is `null` for a viewer (the field is editor-only
 * on the hydration payload) — treated the same as `false` here, since a
 * viewer never sees a draft/publish distinction, only "Published vN". */
export function derivePublicationStatus(input: {
  published_version: number | null | undefined
  has_unpublished_changes?: boolean | null
}): PublicationStatus {
  const publishedVersion = input.published_version ?? null
  if (publishedVersion === null) {
    return { label: 'Draft — not published', tone: 'draft' }
  }
  if (input.has_unpublished_changes) {
    return { label: 'Unpublished changes', tone: 'unpublished-changes' }
  }
  return { label: `Published v${publishedVersion}`, tone: 'published' }
}

const DRAFT_CHANGE_LABELS: Record<DraftChangeKind, string> = {
  title: 'Title',
  layout: 'Layout',
  controls: 'Filters and controls',
}

export function draftChangeLabels(kinds: readonly DraftChangeKind[]): string[] {
  return kinds.map((kind) => DRAFT_CHANGE_LABELS[kind] ?? kind)
}

/** The REP draft-adoption signal ("N views use a newer answer version than
 * the published report") plus added/removed counts. Null when nothing to
 * report — callers should render nothing in that case, not an empty header. */
export function recipeChangeSummary(changes: readonly RecipeChange[]): string | null {
  if (changes.length === 0) return null
  const revised = changes.filter((change) => change.reason === 'recipe_revised').length
  const added = changes.filter((change) => change.reason === 'added').length
  const removed = changes.filter((change) => change.reason === 'removed').length
  const parts: string[] = []
  if (revised > 0) {
    parts.push(
      `${revised} view${revised === 1 ? '' : 's'} use${revised === 1 ? 's' : ''} a newer answer version than the published report`,
    )
  }
  if (added > 0) parts.push(`${added} new view${added === 1 ? '' : 's'}`)
  if (removed > 0) parts.push(`${removed} view${removed === 1 ? '' : 's'} removed`)
  return parts.join('; ')
}

// ---------------------------------------------------------------------------
// Title acceptance (REP-012 / UX 8.1) — publishing requires a nonempty title
// the editor has explicitly accepted, not merely the system default
// ("Untitled report") or an agent-authored suggestion nobody looked at.
// ---------------------------------------------------------------------------

/** The backend's exact `title_required` blocker copy for an empty or
 * placeholder title (see `backend.storage.report_versions`). The blocker
 * carries no separate reason code, so its message text is the only signal
 * this module has for which of the two title problems is in play. */
const TITLE_EMPTY_OR_PLACEHOLDER_MESSAGE = 'Name this report before publishing.'

const GENERIC_TITLE_PLACEHOLDER = 'Name this report…'

export interface TitleAcceptancePrompt {
  /** Prefilled input value. Blank when the current title is empty or a
   * placeholder — the editor must type a real one, not just resubmit it. */
  value: string
  /** Placeholder attribute shown when `value` is blank. */
  placeholder: string
}

/** Derives the inline title-acceptance field's initial state, or null when
 * the dialog should render no title field at all. Driven by the backend's
 * structured `title_status` when present — `needs_name` blanks the field
 * (a real title must be typed, not just resubmitted), `needs_confirmation`
 * prefills the existing title so "Use this title" can accept it unchanged,
 * and `accepted` renders nothing. */
export function titleAcceptancePrompt(readiness: PublishReadiness): TitleAcceptancePrompt | null {
  if (readiness.title_status) {
    if (readiness.title_status === 'accepted') return null
    if (readiness.title_status === 'needs_name') {
      return {
        value: '',
        placeholder: readiness.title.trim() ? readiness.title : GENERIC_TITLE_PLACEHOLDER,
      }
    }
    return { value: readiness.title, placeholder: GENERIC_TITLE_PLACEHOLDER }
  }
  // Tiny fallback for a readiness payload from before `title_status`
  // shipped — infer state from the title_required blocker's message text,
  // exactly as this function used to work unconditionally.
  return legacyTitleAcceptancePromptFromBlocker(readiness)
}

function legacyTitleAcceptancePromptFromBlocker(
  readiness: PublishReadiness,
): TitleAcceptancePrompt | null {
  const blocker = readiness.blockers.find((item) => item.code === 'title_required')
  if (!blocker) return null
  if (blocker.message === TITLE_EMPTY_OR_PLACEHOLDER_MESSAGE) {
    return {
      value: '',
      placeholder: readiness.title.trim() ? readiness.title : GENERIC_TITLE_PLACEHOLDER,
    }
  }
  return { value: readiness.title, placeholder: GENERIC_TITLE_PLACEHOLDER }
}

/** Description text shown above the inline title field. Prefers the
 * backend's own blocker copy (kept in sync with `title_required`'s
 * gating message); falls back to a status-specific default so the prompt
 * still reads sensibly if a matching blocker is ever absent. */
export function titleAcceptanceDescription(readiness: PublishReadiness): string {
  const blockerMessage = readiness.blockers.find((item) => item.code === 'title_required')?.message
  if (blockerMessage) return blockerMessage
  return readiness.title_status === 'needs_confirmation'
    ? 'Confirm the report title before publishing.'
    : 'Name this report before publishing.'
}

// ---------------------------------------------------------------------------
// Blocker → recoverable action
// ---------------------------------------------------------------------------

export type PublishBlockerActionKind =
  | 'focus-title'
  | 'refresh-view'
  | 'open-or-remove-artifact'
  | 'explain-cache-age'

export interface PublishBlockerGuidance {
  actionKind: PublishBlockerActionKind | null
  actionLabel: string | null
}

const BLOCKER_GUIDANCE: Record<PublishBlockerCode, PublishBlockerGuidance> = {
  title_required: { actionKind: 'focus-title', actionLabel: 'Add a title' },
  result_not_current: { actionKind: 'refresh-view', actionLabel: 'Refresh view' },
  invalid_artifact: { actionKind: 'open-or-remove-artifact', actionLabel: 'Open this view' },
  cached_result_too_old: { actionKind: 'explain-cache-age', actionLabel: null },
}

export function blockerGuidance(code: string): PublishBlockerGuidance {
  return (
    BLOCKER_GUIDANCE[code as PublishBlockerCode] ?? {
      actionKind: null,
      actionLabel: null,
    }
  )
}

// ---------------------------------------------------------------------------
// Publish refusal (422/409) → dialog state
// ---------------------------------------------------------------------------

export type PublishRefusalKind = 'blocker' | 'gaps' | 'source_outage' | 'version_conflict' | 'unknown'

export interface PublishRefusalGuidance {
  kind: PublishRefusalKind
  message: string
  tileId: string | null
}

/** Maps a publish refusal (422 `detail.code`, or the 409 conflict) onto one of
 * the dialog's existing sections, so a late refusal — the draft changed under
 * the reader between readiness and publish — reuses the same UI as the
 * upfront readiness check instead of falling back to a generic error. */
export function publishRefusalGuidance(
  status: number,
  detail: PublishRefusalDetail | null,
): PublishRefusalGuidance {
  if (status === 409) {
    return {
      kind: 'version_conflict',
      message: 'The draft changed — review again.',
      tileId: null,
    }
  }
  const code = detail?.code ?? null
  const message = detail?.message ?? 'Could not publish this report.'
  const tileId = detail?.tile_id ?? null
  if (code === 'unacknowledged_gaps') return { kind: 'gaps', message, tileId }
  if (code === 'source_outage_ack_required') return { kind: 'source_outage', message, tileId }
  if (
    code === 'title_required' ||
    code === 'invalid_artifact' ||
    code === 'result_not_current' ||
    code === 'cached_result_too_old'
  ) {
    return { kind: 'blocker', message, tileId }
  }
  return { kind: 'unknown', message, tileId }
}

// ---------------------------------------------------------------------------
// Gap acknowledgement + source outage + publish gating
// ---------------------------------------------------------------------------

export function unacknowledgedGaps(
  gaps: readonly PublishGap[],
  acknowledgedKeys: ReadonlySet<string>,
): PublishGap[] {
  return gaps.filter((gap) => !acknowledgedKeys.has(gap.key))
}

/** Whether the Publish button should be disabled: any blocker present, any
 * gap not acknowledged, or a required source outage not acknowledged. */
export function isPublishDisabled(
  readiness: PublishReadiness | null,
  acknowledgedGapKeys: ReadonlySet<string>,
  acknowledgeSourceOutage: boolean,
): boolean {
  if (!readiness) return true
  if (readiness.blockers.length > 0) return true
  if (unacknowledgedGaps(readiness.gaps, acknowledgedGapKeys).length > 0) return true
  if (readiness.source_outage.required && !acknowledgeSourceOutage) return true
  return false
}

function formatCachedAt(oldestCachedAt: string | null): string {
  if (!oldestCachedAt) return 'an earlier run'
  const parsed = new Date(oldestCachedAt)
  if (Number.isNaN(parsed.getTime())) return 'an earlier run'
  return parsed.toLocaleString()
}

/** Copy for the source-outage acknowledgement checkbox. Null when no outage
 * is in play (the checkbox should not render at all). */
export function sourceOutageAckCopy(outage: PublishSourceOutage): string | null {
  if (!outage.required) return null
  const when = formatCachedAt(outage.oldest_cached_at)
  const count = outage.tile_ids.length
  const scope = count > 0 ? `${count} view${count === 1 ? '' : 's'}` : 'some views'
  return `The data source is unreachable right now. ${scope} will publish using cached results from ${when} instead of a fresh run.`
}

// ---------------------------------------------------------------------------
// Restore
// ---------------------------------------------------------------------------

/** Confirmation copy shown before a restore overwrites the current draft.
 * Null when there is nothing to lose — the caller should restore without
 * asking. */
export function restoreConfirmationCopy(draftIsDirty: boolean): string | null {
  if (!draftIsDirty) return null
  return 'This replaces your current draft with the restored version. You can undo this afterward.'
}

// ---------------------------------------------------------------------------
// CSV export source
// ---------------------------------------------------------------------------

export type CsvExportSource = 'draft' | 'published'

/** Editors default to exporting what they are looking at (the draft);
 * viewers never have a draft to export. */
export function defaultCsvExportSource(canEdit: boolean): CsvExportSource {
  return canEdit ? 'draft' : 'published'
}

// ---------------------------------------------------------------------------
// Autosave failure copy
// ---------------------------------------------------------------------------

/** A visible, recoverable message for a failed autosave that was not a
 * version conflict (409s get their own toast + reload prompt elsewhere). */
export function autosaveFailureMessage(status: number | null): string {
  if (status !== null) {
    return `Could not save automatically (${status}). Your edit is still here — try again.`
  }
  return 'Could not save automatically. Your edit is still here — try again.'
}
