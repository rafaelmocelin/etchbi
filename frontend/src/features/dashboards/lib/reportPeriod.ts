import { categoryLabel } from '@/lib/categoryLabel'
import type {
  DashboardControls,
  DashboardDateRange,
  DashboardTileDataQuery,
  HydratedLayoutItem,
  PeriodWindow,
  ReadingLabel,
  ReportPeriodSpec,
  TileDataResponse,
} from '../api'
import type { TileFilterPillState } from '../components/TileFilterPill'
import { breakdownColumnLabel, getBreakdown } from './breakdown'
import {
  DATE_RANGE_PRESETS,
  buildCustomDateRange,
  buildPresetDateRange,
  type DateRangePreset,
} from './dateRange'

/**
 * The report Period control and the Reading label (ADR 0024).
 *
 * A report view's SQL carries period slots, so the Period control does not
 * re-window it: it picks the window the server fills the slots with. Every rule
 * the page needs — how a period reads, what the control sends, when a tile says
 * it is not filtered by period, what a Reading says it was written for — lives
 * here, so the components hold no logic and nothing reads the clock.
 */

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

export const NOT_FILTERED_BY_PERIOD = 'Not filtered by period'

interface IsoDate {
  year: number
  month: number // 1-12
  day: number
}

function parseIsoDate(value: string): IsoDate | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(value)
  if (!match) return null
  const year = Number(match[1])
  const month = Number(match[2])
  const day = Number(match[3])
  if (month < 1 || month > 12 || day < 1 || day > 31) return null
  return { year, month, day }
}

function toIsoDate(date: IsoDate): string {
  const mm = String(date.month).padStart(2, '0')
  const dd = String(date.day).padStart(2, '0')
  return `${String(date.year).padStart(4, '0')}-${mm}-${dd}`
}

/** `value` shifted by whole days, in UTC so no timezone can move it. */
function addDays(value: IsoDate, days: number): IsoDate {
  const shifted = new Date(Date.UTC(value.year, value.month - 1, value.day + days))
  return {
    year: shifted.getUTCFullYear(),
    month: shifted.getUTCMonth() + 1,
    day: shifted.getUTCDate(),
  }
}

function monthsBetween(start: IsoDate, end: IsoDate): number {
  return (end.year - start.year) * 12 + (end.month - start.month)
}

function dayLabel(date: IsoDate, withYear: boolean): string {
  const base = `${date.day} ${MONTHS[date.month - 1]}`
  return withYear ? `${base} ${date.year}` : base
}

function monthLabel(date: IsoDate): string {
  return `${MONTHS[date.month - 1]} ${date.year}`
}

/**
 * How a period reads, from its start and its **exclusive** end.
 *
 * Whole calendar months read as months ("Aug 2026", "Jun – Aug 2026", "Q3
 * 2026", "2026"); anything else reads as days ("1–15 Aug 2026"). A date that
 * cannot be parsed is shown as given, so a malformed window still says
 * something rather than nothing.
 */
export function formatPeriod(start: string, endExclusive: string): string {
  const first = parseIsoDate(start)
  const after = parseIsoDate(endExclusive)
  if (!first || !after) return `${start} – ${endExclusive}`

  if (first.day === 1 && after.day === 1) {
    const months = monthsBetween(first, after)
    if (months === 1) return monthLabel(first)
    if (months === 12 && first.month === 1) return String(first.year)
    if (months === 3 && (first.month - 1) % 3 === 0) {
      return `Q${(first.month - 1) / 3 + 1} ${first.year}`
    }
    if (months > 1) {
      const last = addDays(after, -1)
      return first.year === last.year
        ? `${MONTHS[first.month - 1]} – ${monthLabel(last)}`
        : `${monthLabel(first)} – ${monthLabel(last)}`
    }
  }

  const last = addDays(after, -1)
  const sameDay =
    first.year === last.year && first.month === last.month && first.day === last.day
  // An end at or before the start is a one-day period, not a negative range.
  if (sameDay || toIsoDate(last) < toIsoDate(first)) return dayLabel(first, true)
  if (first.year === last.year && first.month === last.month) {
    return `${first.day}–${last.day} ${MONTHS[last.month - 1]} ${last.year}`
  }
  if (first.year === last.year) {
    return `${dayLabel(first, false)} – ${dayLabel(last, true)}`
  }
  return `${dayLabel(first, true)} – ${dayLabel(last, true)}`
}

export interface WindowSummary {
  /** The selected period, e.g. "Aug 2026". */
  period: string
  /** The period before it, e.g. "Jul 2026". */
  previous: string
  /** The two together, e.g. "Aug 2026 vs Jul 2026". */
  comparison: string
}

export function summarizeWindow(window: PeriodWindow): WindowSummary {
  const period = formatPeriod(window.period_start, window.period_end)
  const previous = formatPeriod(window.previous_start, window.previous_end)
  return { period, previous, comparison: `${period} vs ${previous}` }
}

// --- The Period control --------------------------------------------------

function presetLabel(preset: string): string {
  return DATE_RANGE_PRESETS.find((option) => option.preset === preset)?.label ?? preset
}

/**
 * The control's selection for a stored period. A preset stays a preset; a fixed
 * period becomes a custom range ending on its last day (the stored end is
 * exclusive, the control's is inclusive).
 */
export function periodSpecToDateRange(
  spec: ReportPeriodSpec | null | undefined,
): DashboardDateRange | null {
  if (!spec) return null
  if (spec.kind === 'preset') return buildPresetDateRange(spec.preset as DateRangePreset)
  const after = parseIsoDate(spec.end)
  if (!after || !parseIsoDate(spec.start)) return null
  const range = buildCustomDateRange(spec.start, toIsoDate(addDays(after, -1)))
  return { ...range, label: formatPeriod(spec.start, spec.end) }
}

/** The report's saved period, tolerating a shape this reader does not know. */
export function getControlPeriod(
  controls: Pick<DashboardControls, 'period'> | null | undefined,
): ReportPeriodSpec | null {
  const period = controls?.period
  if (!period || typeof period !== 'object') return null
  if (period.kind === 'preset' && typeof period.preset === 'string' && period.preset) {
    return period
  }
  if (period.kind === 'fixed' && typeof period.start === 'string' && typeof period.end === 'string') {
    return period
  }
  return null
}

/**
 * What the control sends with every tile-data request for a report.
 *
 * No date at all until the viewer picks a period: the server then uses the
 * report's own Period control. A preset goes as `date_preset`; a custom range
 * as `date_range` (inclusive dates; the server makes the end exclusive). The
 * previous period is already in each view's SQL, so nothing is compared here.
 */
export function periodTileQuery(
  selection: DashboardDateRange | null,
  filters: DashboardTileDataQuery['filters'],
): DashboardTileDataQuery {
  return { filters, dateRange: selection }
}

export interface PeriodChip {
  /** The period on screen, e.g. "Aug 2026". */
  label: string
  /** The previous period, when known, e.g. "Jul 2026". */
  previous: string | null
  /** True when the viewer chose a period other than the report's own. */
  overridden: boolean
}

/**
 * The Period control's chip. The window the server last answered with is the
 * truth; before any answer the chip falls back to what was selected, then to
 * the report's saved period, so it never reads blank.
 *
 * The previous period is named only when `compares` is true (some view makes a
 * comparison): a report built with no comparison reads "Period: Aug 2026".
 */
export function periodChip(input: {
  window: PeriodWindow | null
  selection: DashboardDateRange | null
  controlPeriod: ReportPeriodSpec | null
  compares: boolean
}): PeriodChip {
  const { window, selection, controlPeriod, compares } = input
  const overridden = selection !== null
  if (window) {
    const summary = summarizeWindow(window)
    return {
      label: summary.period,
      previous: compares ? summary.previous : null,
      overridden,
    }
  }
  if (selection) {
    const after = selection.end ? parseIsoDate(selection.end) : null
    const label =
      selection.preset === 'custom' && selection.start && after
        ? formatPeriod(selection.start, toIsoDate(addDays(after, 1)))
        : selection.preset === 'custom'
          ? selection.label
          : presetLabel(selection.preset)
    return { label, previous: null, overridden }
  }
  if (controlPeriod?.kind === 'fixed') {
    return {
      label: formatPeriod(controlPeriod.start, controlPeriod.end),
      previous: null,
      overridden,
    }
  }
  if (controlPeriod?.kind === 'preset') {
    return { label: presetLabel(controlPeriod.preset), previous: null, overridden }
  }
  return { label: 'Report period', previous: null, overridden }
}

/** A report view is a pin carrying a default period (ADR 0024). */
export function isReportView(tile: Pick<HydratedLayoutItem, 'period_default'>): boolean {
  return tile.period_default != null
}

export function samePeriod(a: ReportPeriodSpec | null, b: ReportPeriodSpec | null): boolean {
  if (!a || !b) return a === b
  if (a.kind === 'preset') return b.kind === 'preset' && a.preset === b.preset
  return b.kind === 'fixed' && a.start === b.start && a.end === b.end
}

/** A period edit can leave a saved widget on its original dates. Relative
 * dates also need the Dataset's latest date, which only the server knows. */
export function needsPeriodRead(
  tile: Pick<HydratedLayoutItem, 'period_default' | 'period_applies'>,
  period: ReportPeriodSpec | null,
): boolean {
  const saved = tile.period_default
  if (!saved || tile.period_applies === false) return false
  return saved.kind === 'preset' || (period !== null && !samePeriod(saved, period))
}

/**
 * True when any report view compares with the previous period. A view whose
 * `period_compares` is unknown (a publication made before the field existed)
 * counts as comparing when its SQL follows the period, as it always has.
 */
export function reportCompares(
  tiles: ReadonlyArray<
    Pick<HydratedLayoutItem, 'period_default' | 'period_compares' | 'period_applies'>
  >,
): boolean {
  return tiles.some(
    (tile) =>
      isReportView(tile) &&
      (tile.period_compares === true ||
        (tile.period_compares == null && tile.period_applies === true)),
  )
}

/**
 * The window the report is showing: the first one a period-slotted view
 * answered with. Every such view is filled with the same window.
 */
export function reportWindow(
  tiles: ReadonlyArray<Pick<HydratedLayoutItem, 'i' | 'period_default'>>,
  tileData: Readonly<Record<string, TileDataResponse | null | undefined>>,
): PeriodWindow | null {
  for (const tile of tiles) {
    if (!isReportView(tile)) continue
    const window = tileData[tile.i]?.window
    if (window) return window
  }
  return null
}

// --- Per-tile markers ----------------------------------------------------

type TileFacts = Pick<
  HydratedLayoutItem,
  | 'period_applies'
  | 'period_compares'
  | 'period_default'
  | 'reading_label'
  | 'population'
  | 'population_differs'
  | 'breakdown'
>

function periodApplies(
  tile: TileFacts,
  data: TileDataResponse | null | undefined,
): boolean | null {
  if (!isReportView(tile)) return null
  if (typeof data?.period_applies === 'boolean') return data.period_applies
  return typeof tile.period_applies === 'boolean' ? tile.period_applies : null
}

/**
 * The quiet scope marker for a view the Period control does not move. Null for
 * every tile that is not a report view, and for views that follow the period.
 */
export function periodMarker(
  tile: TileFacts,
  data: TileDataResponse | null | undefined,
): TileFilterPillState | null {
  return periodApplies(tile, data) === false
    ? { tone: 'not_affected', label: NOT_FILTERED_BY_PERIOD }
    : null
}

/** A sentence for a view that could not be filled for the selected period. */
export function periodNote(
  tile: TileFacts,
  data: TileDataResponse | null | undefined,
  selectionActive: boolean,
): string | null {
  if (!isReportView(tile)) return null
  if (data === null && selectionActive) {
    return 'Showing this view’s saved result — the selected period could not be loaded.'
  }
  if (periodApplies(tile, data) && data?.date_range_status === 'failed') {
    return 'This view could not be run for the selected period.'
  }
  return null
}

export interface ReadingView {
  /** The model's Reading of the view, when it has been read. */
  text: string | null
  /** What the Reading was written for. Null for a view that does not follow the period. */
  label: string | null
  /** True for an earlier selection or an earlier result. */
  mismatched: boolean
  resultStatus?: ReadingLabel['result_status']
  /** A view-menu refresh leaves the draft's retained figures unchanged. */
  viewRefresh?: boolean
  /** "Rows: is_manual = false": the rows the view counts (RB-11). Absent when the
   * view sets no condition and counts the same rows as the other views. */
  rows?: string
  /** True when the view counts different rows from the report's other views. */
  rowsDiffer?: boolean
}

export const COUNTS_DIFFERENT_ROWS = 'Counts different rows from the other views'

/** What a report view counts, said under its Reading; see `ReadingView.rows`. */
function viewRows(tile: TileFacts): Pick<ReadingView, 'rows' | 'rowsDiffer'> | null {
  const conditions = tile.population ?? []
  const differs = tile.population_differs === true
  if (conditions.length === 0 && !differs) return null
  const rows = conditions.length > 0 ? conditions.join(' · ') : 'all rows'
  return differs
    ? { rows: `${COUNTS_DIFFERENT_ROWS} · Rows: ${rows}`, rowsDiffer: true }
    : { rows: `Rows: ${rows}` }
}

/**
 * What the Reading was written for. A view that does not read the previous
 * period was written for the period alone; "vs" is said only when it compares,
 * or when that is unknown (a publication made before `period_compares` existed).
 */
function readingLabelFor(
  label: ReadingLabel | null | undefined,
  matches: boolean,
  compares: boolean | null | undefined,
  followsPeriod: boolean,
  breakdownText: string | null,
): string | null {
  if (!label) return null
  const rawFilters: unknown[] = Array.isArray(label.filters) ? label.filters : []
  const filters = rawFilters.flatMap((raw) => {
    if (!raw || typeof raw !== 'object') return []
    const filter = raw as { column?: unknown; values?: unknown }
    if (
      typeof filter.column !== 'string' ||
      !filter.column ||
      !Array.isArray(filter.values)
    ) {
      return []
    }
    const values = [
      ...new Set(
        filter.values.filter(
          (value): value is string | null => typeof value === 'string' || value === null,
        ).map(categoryLabel),
      ),
    ].sort()
    return values.length > 0 ? [`${filter.column}: ${values.join(', ')}`] : []
  }).sort()
  const scope = filters.length > 0 ? filters.join(' · ') : 'no population filters'
  const { period_start, period_end, previous_start, previous_end } = label
  const summary = followsPeriod && period_start && period_end && previous_start && previous_end
    ? summarizeWindow({ period_start, period_end, previous_start, previous_end })
    : null
  const period = compares === false ? summary?.period : summary?.comparison
  const writtenFor = [period, breakdownText, scope].filter(Boolean).join(' · ')
  return matches
    ? `Written for ${writtenFor}`
    : `Written for a different selection: ${writtenFor}`
}

/**
 * Before any tile data arrives the view shows its saved result, which was run
 * for the view's own default period. A fixed default can be compared with the
 * window the Reading was written for; a preset needs the Dataset's latest date,
 * which only the server knows, so it is taken to match.
 */
function savedResultMatches(tile: TileFacts): boolean {
  const spec = tile.period_default
  const label = tile.reading_label
  if (!label || spec?.kind !== 'fixed') return true
  return label.period_start === spec.start && label.period_end === spec.end
}

/**
 * The Reading under a view's chart. The label names the window the Reading was
 * written for; when the period on screen is a different one the label says so
 * and the Reading is de-emphasised. A view without period slots still carries
 * its population scope and can become stale when that scope changes.
 */
export function readingView(
  tile: TileFacts,
  data: TileDataResponse | null | undefined,
  text: string | null,
  viewRefresh = false,
): ReadingView | null {
  if (data?.reading_obsolete) return null
  if (!isReportView(tile) && !tile.reading_label?.file_snapshot) return null
  const trimmed = text?.trim() ? text.trim() : null
  const follows = periodApplies(tile, data) !== false
  const matches =
    typeof data?.reading_matches === 'boolean' ? data.reading_matches : savedResultMatches(tile)
  const compares = data?.period_compares ?? tile.period_compares
  const readingLabel = data?.reading_label ?? tile.reading_label
  // "By Region" when the Reading was written for a breakdown, named by its option.
  const breakdownText = readingLabel?.breakdown
    ? `By ${breakdownColumnLabel(getBreakdown(tile), readingLabel.breakdown)}`
    : null
  const label = readingLabelFor(readingLabel, matches, compares, follows, breakdownText)
  const rows = viewRows(tile)
  if (!trimmed && !label && !rows) return null
  // A different selection already explains why the rows may differ.
  const resultStatus = matches && trimmed ? readingLabel?.result_status : undefined
  return {
    text: trimmed,
    label,
    mismatched: !matches || Boolean(resultStatus),
    ...(viewRefresh && data ? { viewRefresh: true } : {}),
    ...(resultStatus ? { resultStatus } : {}),
    ...rows,
  }
}

/**
 * Whether a view's Reading offers "Update reading": it was written for a
 * different selection or an earlier result, and the viewer can edit the
 * report. A Reading that matches needs no rewrite; a viewer who cannot edit
 * cannot change it.
 */
export function canUpdateReading(
  view: ReadingView | null | undefined,
  canEdit: boolean,
  tile?: Pick<HydratedLayoutItem, 'reading_label' | 'period_default'>,
): boolean {
  if (tile?.reading_label?.file_snapshot && !isReportView(tile)) return false
  return canEdit && view?.mismatched === true
}
