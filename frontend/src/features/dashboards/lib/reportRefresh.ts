import { categoryLabel } from '@/lib/categoryLabel'
import type {
  DashboardDateRange,
  DashboardFilter,
  DashboardTileDataQuery,
  HydratedLayoutItem,
  ReportPeriodSpec,
  TileDataResponse,
} from '../api'
import { formatColumnLabel } from './formatColumnLabel'
import { periodChip, periodTileQuery } from './reportPeriod'

export const PERIOD_READ_FAILED = 'Could not load this view for the selected period. Try refreshing the Report.'

/** A replacement clears its old result before the worker reads the new file. */
export function awaitingFirstResult(
  tile: Pick<HydratedLayoutItem, 'widget_spec' | 'refresh_status' | 'pin_unavailable'>,
): boolean {
  return !tile.pin_unavailable && !tile.widget_spec && tile.refresh_status === 'refreshing'
}

export interface ReportSelection {
  filters: DashboardFilter[]
  dateRange: DashboardDateRange | null
}

export interface ReportRefreshFailure {
  selection: ReportSelection
  reason: string | null
}

export function tileDataRefreshFailed(data: TileDataResponse | null | undefined): boolean {
  return (
    data === null ||
    data === undefined ||
    data.reason === 'query_failed' ||
    data.reason === 'injection_failed' ||
    data.date_range_status === 'failed'
  )
}

export function reportSelectionKey(selection: ReportSelection): string {
  return JSON.stringify({
    filters: [...selection.filters]
      .map((filter) => ({
        column: filter.column,
        kind: filter.kind,
        values: [...filter.values].sort(),
      }))
      .sort((left, right) => left.column.localeCompare(right.column)),
    dateRange: selection.dateRange,
  })
}

/** Keep a successful view refresh local to its grouping and selection in
 * this editor session. A new selection or a reopened draft starts afresh. */
export function currentViewQuery(
  selection: ReportSelection,
  breakdown: string | undefined,
  last: { selection: ReportSelection; breakdown?: string; forceRefresh?: boolean } | undefined,
): DashboardTileDataQuery {
  const query = periodTileQuery(selection.dateRange, selection.filters)
  if (last?.forceRefresh && last.breakdown === breakdown &&
      reportSelectionKey(last.selection) === reportSelectionKey(selection)) {
    query.forceRefresh = true
  }
  return query
}

export function reportRefreshFailureNote(input: {
  datasetName: string | null
  tile: HydratedLayoutItem
  failedSelection: ReportSelection
  lastGoodSelection: ReportSelection | null
  lastGoodData: TileDataResponse | null
  lastGoodIsSaved: boolean
  controlPeriod: ReportPeriodSpec | null
  compares: boolean
}): string {
  const dataset = input.datasetName ?? 'Dataset'
  const failedScope = selectionLabel(
    input.tile,
    input.failedSelection,
    null,
    input.controlPeriod,
    input.compares,
  )
  const lastGoodScope = selectionLabel(
    input.tile,
    input.lastGoodSelection ?? { filters: [], dateRange: null },
    input.lastGoodData,
    input.lastGoodData ? input.controlPeriod : input.tile.period_default ?? input.controlPeriod,
    input.compares,
  )
  const cachedAt =
    input.lastGoodIsSaved &&
    input.tile.last_refreshed_at &&
    !Number.isNaN(Date.parse(input.tile.last_refreshed_at))
      ? `, last refreshed ${new Date(input.tile.last_refreshed_at).toLocaleDateString()}`
      : ''

  return `Could not refresh ${dataset} for ${failedScope}. Showing the last successful result for ${lastGoodScope}${cachedAt}.`
}

export function reportRefreshFailureMarker(reason: string | null): { tone: 'failed'; label: string } {
  return {
    tone: 'failed',
    label:
      reason === 'injection_failed'
        ? 'Filter unavailable'
        : reason === 'anchor_unavailable'
          ? 'Period unavailable'
          : 'Query unavailable',
  }
}

function selectionLabel(
  tile: HydratedLayoutItem,
  selection: ReportSelection,
  data: TileDataResponse | null,
  controlPeriod: ReportPeriodSpec | null,
  compares: boolean,
): string {
  const filters = selection.filters
    .map((filter) => `${formatColumnLabel(filter.column)}: ${filter.values.map(categoryLabel).join(', ')}`)
    .join(' · ')
  const periodApplies = tile.period_applies !== false && (tile.period_default != null || controlPeriod != null)
  const period = periodApplies
    ? periodChip({
        window: data?.window ?? null,
        selection: selection.dateRange,
        controlPeriod: controlPeriod ?? tile.period_default ?? null,
        compares,
      }).label
    : null
  const scope = [period, filters || 'no population filters'].filter(Boolean).join(' · ')
  return scope || 'the saved selection'
}
