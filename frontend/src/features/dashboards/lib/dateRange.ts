import type { DashboardDateRange } from '../api'

export type DateRangePreset =
  | 'today'
  | 'last_7_days'
  | 'last_30_days'
  | 'last_90_days'
  | 'last_month'
  | 'week_to_date'
  | 'month_to_date'
  | 'quarter_to_date'
  | 'year_to_date'
  | 'custom'

export interface DateRangePresetOption {
  preset: DateRangePreset
  label: string
}

/**
 * Relative presets are held as tokens and resolved server-side at view time
 * against the Dataset's latest data date (`MAX(canonical_timestamp)`) — never
 * the wall clock. Because state holds the token (not resolved dates), the
 * same dashboard re-resolves tomorrow with no edit. Only `custom` carries
 * absolute start/end dates.
 *
 * Selections live in local UI state per the existing dashboard convention.
 * Persisting a dashboard-level Reporting period is deliberately deferred to
 * the phase 15 slice 5 control bar (ADR 0004), which owns saved control
 * declarations.
 */
export const DATE_RANGE_PRESETS: DateRangePresetOption[] = [
  { preset: 'today', label: 'Today' },
  { preset: 'last_7_days', label: 'Last 7 days' },
  { preset: 'last_30_days', label: 'Last 30 days' },
  { preset: 'last_90_days', label: 'Last 90 days' },
  { preset: 'last_month', label: 'Last month' },
  { preset: 'week_to_date', label: 'Week to date' },
  { preset: 'month_to_date', label: 'Month to date' },
  { preset: 'quarter_to_date', label: 'Quarter to date' },
  { preset: 'year_to_date', label: 'Year to date' },
  { preset: 'custom', label: 'Custom' },
]

export function buildPresetDateRange(
  preset: DateRangePreset,
): DashboardDateRange {
  return {
    preset,
    label:
      DATE_RANGE_PRESETS.find((option) => option.preset === preset)?.label ??
      'Custom',
  }
}

export function buildCustomDateRange(
  start: string,
  end: string,
): DashboardDateRange {
  return {
    preset: 'custom',
    start,
    end,
    label: `${start} to ${end}`,
  }
}

/** Format the dataset's latest data date for the "Latest data available"
 * label, e.g. "15 May 2026". Returns null when never yet computed. */
export function formatLatestDataDate(
  value: string | null | undefined,
): string | null {
  if (!value) {
    return null
  }
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) {
    return null
  }
  return parsed.toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  })
}
