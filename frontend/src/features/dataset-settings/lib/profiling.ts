import type { ProfilingColumn, ProfilingData } from '@/features/dataset-settings/api'

/** Coarse pg data_type bucket used to pick the schema tab's type badge tone. */
export type ColumnKind = 'num' | 'date' | 'text'

const NUMERIC_TYPE_PATTERN = /int|numeric|decimal|real|double|float|serial|money/i
const DATE_TYPE_PATTERN = /date|time/i

export function columnKind(dataType: string): ColumnKind {
  if (NUMERIC_TYPE_PATTERN.test(dataType)) return 'num'
  if (DATE_TYPE_PATTERN.test(dataType)) return 'date'
  return 'text'
}

export interface CompletenessSummary {
  /** 0–100, rounded for display. */
  pct: number
  /** Sub-label shown next to the percentage (e.g. "no nulls"). */
  label: string
}

/**
 * Honest stand-in for the removed quality score: the mean null fraction
 * across profiled columns, inverted into a completeness percentage. Mean
 * (not worst-column) so one sparse optional column doesn't crater the
 * whole-dataset reading the way a max/worst derivation would. Once there's
 * any measurable nullness we cap display at 99% — rounding shouldn't be
 * allowed to claim a dataset is fully complete when it isn't.
 */
export function computeCompleteness(columns: ProfilingColumn[]): CompletenessSummary {
  if (columns.length === 0) {
    return { pct: 100, label: 'no columns profiled' }
  }

  const meanNullFraction =
    columns.reduce((sum, c) => sum + clampFraction(c.nullable_fraction), 0) / columns.length

  if (meanNullFraction <= 0) {
    return { pct: 100, label: 'no nulls' }
  }

  const pct = Math.min(99, Math.round((1 - meanNullFraction) * 100))
  return { pct, label: `avg ${formatNullPct(meanNullFraction)} across columns` }
}

function clampFraction(value: number): number {
  if (!Number.isFinite(value)) return 0
  if (value < 0) return 0
  if (value > 1) return 1
  return value
}

export function formatNDistinct(value: number): string {
  if (!Number.isFinite(value) || value === 0) return '—'
  if (value > 0) return `~${Math.round(value).toLocaleString()} distinct`
  // pg_stats: negative = fraction of total rows
  const pct = Math.round(Math.abs(value) * 100)
  return `~${pct}% distinct`
}

export function formatNullPct(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return '0% null'
  const pct = value < 0.01 ? '<1' : Math.round(value * 100).toString()
  return `${pct}% null`
}

export function formatRelativeTime(iso: string, now: Date = new Date()): string {
  const then = new Date(iso)
  if (Number.isNaN(then.getTime())) return ''
  const diffMs = now.getTime() - then.getTime()
  const min = Math.round(diffMs / 60_000)
  if (min < 1) return 'just now'
  if (min < 60) return `${min} min ago`
  const hr = Math.round(min / 60)
  if (hr < 24) return `${hr} hr ago`
  const day = Math.round(hr / 24)
  if (day < 30) return `${day} day${day === 1 ? '' : 's'} ago`
  return then.toLocaleDateString()
}

export function lookupProfilingColumn(
  profiling: ProfilingData | Record<string, never>,
  name: string,
): ProfilingColumn | null {
  if (!('columns' in profiling)) return null
  return profiling.columns.find((c) => c.name === name) ?? null
}
