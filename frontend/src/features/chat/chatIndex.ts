/**
 * Pure derivations for the Dataset Chat surface (rail grouping/search, dataset
 * stats for the empty state, streaming-clock formatting). `now` is always
 * injected so these stay unit-testable without faking the system clock.
 */

export interface SidebarConversation {
  id: string
  title: string | null
  created_at: string
  soft_deleted_at: string | null
  archived_at?: string | null
}

export type ConversationBucket = 'Today' | 'Yesterday' | 'Earlier'

export interface ConversationGroup {
  label: ConversationBucket
  items: SidebarConversation[]
}

const longDateFormatter = new Intl.DateTimeFormat('en-US', {
  dateStyle: 'long',
  timeZone: 'UTC',
})
const shortDateFormatter = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: 'numeric',
  timeZone: 'UTC',
})
const localTimeFormatter = new Intl.DateTimeFormat('en-US', {
  hour: 'numeric',
  minute: '2-digit',
})
const monthDayFormatter = shortDateFormatter
const monthDayYearFormatter = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: 'numeric',
  year: 'numeric',
  timeZone: 'UTC',
})
const countFormatter = new Intl.NumberFormat('en-US')

function formatLongDate(dateString: string): string {
  const date = new Date(dateString)
  return Number.isNaN(date.getTime()) ? '' : longDateFormatter.format(date)
}

/** Shared local clock formatting for message and conversation timestamps. */
export function formatLocalTime(value: string | number | Date): string {
  const date = value instanceof Date ? value : new Date(value)
  return Number.isNaN(date.getTime()) ? '' : localTimeFormatter.format(date)
}

/** Falls back to a date-derived title for conversations the server hasn't
 * derived a title for yet (still streaming its first turn). */
export function conversationTitle(conversation: SidebarConversation): string {
  return conversation.title ?? `Conversation from ${formatLongDate(conversation.created_at)}`
}

function utcDateKey(date: Date): string {
  return date.toISOString().slice(0, 10)
}

/** Short meta line for a rail row: time-of-day for Today, short date otherwise,
 * "Deleted" when the conversation is in the trash (never both). */
export function conversationMeta(
  conversation: SidebarConversation,
  bucket: ConversationBucket,
): string {
  if (conversation.soft_deleted_at) return 'Deleted'
  if (conversation.archived_at) return 'Archived'
  const date = new Date(conversation.created_at)
  if (Number.isNaN(date.getTime())) return ''
  return bucket === 'Today' ? formatLocalTime(date) : shortDateFormatter.format(date)
}

/**
 * Filters by a case-insensitive title substring, then buckets into
 * Today / Yesterday / Earlier by UTC calendar day. Empty buckets are
 * dropped so the rail never renders a group header with nothing under it.
 */
export function groupConversationsByDate(
  conversations: SidebarConversation[],
  now: Date,
  query: string,
): ConversationGroup[] {
  const trimmedQuery = query.trim().toLowerCase()
  const filtered = trimmedQuery
    ? conversations.filter((conversation) =>
        conversationTitle(conversation).toLowerCase().includes(trimmedQuery),
      )
    : conversations

  const todayKey = utcDateKey(now)
  const yesterdayKey = utcDateKey(new Date(now.getTime() - 24 * 60 * 60 * 1000))

  const buckets: Record<ConversationBucket, SidebarConversation[]> = {
    Today: [],
    Yesterday: [],
    Earlier: [],
  }

  for (const conversation of filtered) {
    const created = new Date(conversation.created_at)
    const key = Number.isNaN(created.getTime()) ? null : utcDateKey(created)
    if (key === todayKey) {
      buckets.Today.push(conversation)
    } else if (key === yesterdayKey) {
      buckets.Yesterday.push(conversation)
    } else {
      buckets.Earlier.push(conversation)
    }
  }

  return (['Today', 'Yesterday', 'Earlier'] as const)
    .map((label) => ({ label, items: buckets[label] }))
    .filter((group) => group.items.length > 0)
}

/** Count of conversations currently loaded that are soft-deleted. Only
 * meaningful once the caller has loaded the list with deleted rows included —
 * it is not a live server-side trash count. */
export function deletedCount(conversations: SidebarConversation[]): number {
  return conversations.filter((conversation) => conversation.soft_deleted_at !== null).length
}

export interface DatasetStats {
  rows: string | null
  columns: string | null
  coverage: string | null
}

interface ProfilingColumn {
  name?: unknown
  min_value?: unknown
  max_value?: unknown
}

function numberOrNull(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function parseDate(value: unknown): Date | null {
  if (typeof value !== 'string' || !value) return null
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

function formatDateRange(min: Date, max: Date): string {
  if (min.getTime() === max.getTime()) {
    return monthDayYearFormatter.format(min)
  }
  const sameYear = min.getUTCFullYear() === max.getUTCFullYear()
  const start = sameYear ? monthDayFormatter.format(min) : monthDayYearFormatter.format(min)
  return `${start} – ${monthDayYearFormatter.format(max)}`
}

/**
 * Best-effort date coverage from the profiler's per-column min/max
 * (histogram-bound estimates, see backend/semantic/profiler.py) keyed off the
 * semantic layer's declared canonical timestamp column. Returns null — never
 * a fabricated range — when no canonical timestamp is declared or the
 * profiler hasn't recorded bounds for it.
 */
function deriveCoverage(
  profiling: Record<string, unknown> | null | undefined,
  semanticLayer: Record<string, unknown> | null | undefined,
): string | null {
  const table = semanticLayer?.table
  const canonicalColumn =
    table && typeof table === 'object' && !Array.isArray(table)
      ? (table as Record<string, unknown>).canonical_timestamp
      : null
  if (typeof canonicalColumn !== 'string' || !canonicalColumn) return null

  const columns = profiling?.columns
  if (!Array.isArray(columns)) return null

  const match = columns.find(
    (column): column is ProfilingColumn =>
      typeof column === 'object' && column !== null && (column as ProfilingColumn).name === canonicalColumn,
  )
  if (!match) return null

  const min = parseDate(match.min_value)
  const max = parseDate(match.max_value)
  if (!min || !max) return null

  return formatDateRange(min, max)
}

/** Rows / Columns / Coverage for the empty-state stats strip, derived from the
 * dataset's own profiling + semantic_layer (already returned by
 * GET /datasets/{id}). Any field the source data doesn't support comes back
 * null so the caller can drop that tile rather than show a fake value. */
export function datasetStats(
  profiling: Record<string, unknown> | null | undefined,
  semanticLayer: Record<string, unknown> | null | undefined,
): DatasetStats {
  const rowCount = numberOrNull(profiling?.row_count)
  const columnCount = numberOrNull(profiling?.column_count)

  return {
    rows: rowCount === null ? null : countFormatter.format(rowCount),
    columns: columnCount === null ? null : countFormatter.format(columnCount),
    coverage: deriveCoverage(profiling, semanticLayer),
  }
}

/** "0.4s"-style elapsed-time label for the streaming working header. */
export function elapsedLabel(ms: number): string {
  const seconds = Math.max(0, ms) / 1000
  return `${seconds.toFixed(1)}s`
}
