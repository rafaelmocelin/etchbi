import type { DashboardDateRange, DashboardFilter, TileDataResponse } from '../api'
import type { TileFilterPillState } from '../components/TileFilterPill'
import { formatColumnLabel } from './formatColumnLabel'
import { periodMarker } from './reportPeriod'

/**
 * The quiet Scope marker a tile wears when it diverges from the Control bar
 * (slice #243): the bar is the single source of truth for the active scope, so
 * a tile that honours the filters restates nothing. Only a tile that ignores a
 * filter, or whose filtered view failed, says anything.
 *
 * Two different reasons a filter leaves a column alone, and the reader should be
 * able to tell them apart:
 * - the tile has no such column (`not_affected_columns`): "Not affected by …";
 * - the view's own SQL already sets that column (`constrained_columns`): the
 *   filter did not override the model, and the tile says so.
 */

/** "Not filtered by Squad: this view sets it" — the wording for a view whose own
 * SQL already constrains the filtered column(s). Null when there are none. */
export function constrainedColumnsNote(columns: readonly string[]): string | null {
  const labels = [...new Set(columns)].map(formatColumnLabel).filter((label) => label !== '')
  if (labels.length === 0) return null
  return `Not filtered by ${labels.join(', ')}: ${labels.length === 1 ? 'this view sets it' : 'this view sets them'}`
}

type TileFacts = Parameters<typeof periodMarker>[0]

export interface TileScopeSelection {
  filters: readonly DashboardFilter[]
  dateRange: DashboardDateRange | null
}

/**
 * The marker for one tile, from its latest tile-data response (`undefined` while
 * loading, `null` when the request failed).
 */
export function tileScopeMarker(
  tile: TileFacts,
  response: TileDataResponse | null | undefined,
  selection: TileScopeSelection,
): TileFilterPillState | null {
  // A report view without period slots says so; the filter notes follow it.
  const period = periodMarker(tile, response)
  const filterPart = filterScopeParts(selection, response, period !== null)
  if (period) {
    const parts = filterPart.kind === 'notes' ? filterPart.notes : []
    return { tone: 'not_affected', label: [period.label, ...parts].join(' · ') }
  }
  if (filterPart.kind === 'failed') return { tone: 'failed', label: 'Filter unavailable' }
  if (filterPart.kind === 'notes' && filterPart.notes.length > 0) {
    return { tone: 'not_affected', label: filterPart.notes.join(' · ') }
  }
  return null
}

type FilterScopeParts =
  | { kind: 'none' }
  | { kind: 'failed' }
  | { kind: 'notes'; notes: string[] }

function filterScopeParts(
  selection: TileScopeSelection,
  response: TileDataResponse | null | undefined,
  periodSaid: boolean,
): FilterScopeParts {
  if (selection.filters.length === 0 && selection.dateRange === null) return { kind: 'none' }
  // Applying: the Control bar already shows the pending scope.
  if (response === undefined) return { kind: 'none' }
  if (response === null) return { kind: 'failed' }

  const dateStatus = dateRangeStatus(selection, response)
  if (dateStatus === 'failed') return { kind: 'failed' }

  const constrained = new Set(response.constrained_columns ?? [])
  const missing = response.not_affected_columns.filter((column) => !constrained.has(column))
  const notAffected: string[] = []
  if (dateStatus === 'not_affected' && selection.dateRange && !periodSaid) {
    notAffected.push('Date range')
  }
  notAffected.push(...missing.map(formatColumnLabel))

  const notes: string[] = []
  if (notAffected.length > 0) notes.push(`Not affected by ${notAffected.join(' · ')}`)
  const constrainedNote = constrainedColumnsNote([...constrained])
  if (constrainedNote) notes.push(constrainedNote)
  return { kind: 'notes', notes }
}

function dateRangeStatus(
  selection: TileScopeSelection,
  response: TileDataResponse,
): 'applied' | 'not_affected' | 'failed' | null {
  if (selection.dateRange === null) return null
  if (response.date_range_status) return response.date_range_status
  if (response.reason === 'injection_failed') return 'failed'
  const dimensionColumns = new Set(selection.filters.map((filter) => filter.column))
  return response.applied_columns.some((column) => !dimensionColumns.has(column))
    ? 'applied'
    : 'not_affected'
}
