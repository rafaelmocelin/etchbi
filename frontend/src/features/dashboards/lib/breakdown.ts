import type { BreakdownDeclaration, BreakdownOption, HydratedLayoutItem, TileDataResponse } from '../api'
import { formatColumnLabel } from './formatColumnLabel'

/**
 * A report view's breakdown: the columns it can be grouped by, switched from
 * the tile header. The selection is session state, never saved, and a
 * non-default selection is the only one that reaches the server.
 */

/**
 * The tile's breakdown declaration, parsed tolerantly. Null unless there are at
 * least two options with string columns and the default names one of them, so
 * a malformed declaration shows no control rather than a broken one.
 */
export function getBreakdown(tile: { breakdown?: unknown }): BreakdownDeclaration | null {
  const raw = tile.breakdown
  if (!raw || typeof raw !== 'object') return null
  const rawOptions: unknown = (raw as { options?: unknown }).options
  if (!Array.isArray(rawOptions)) return null

  const options: BreakdownOption[] = []
  const seen = new Set<string>()
  for (const entry of rawOptions) {
    if (!entry || typeof entry !== 'object') continue
    const { column, label } = entry as { column?: unknown; label?: unknown }
    if (typeof column !== 'string' || column.length === 0 || seen.has(column)) continue
    seen.add(column)
    options.push({ column, label: typeof label === 'string' ? label : null })
  }
  if (options.length < 2) return null

  const defaultColumn = (raw as { default?: unknown }).default
  if (typeof defaultColumn !== 'string' || !seen.has(defaultColumn)) return null
  return { options, default: defaultColumn }
}

/** The option's label, else its column formatted for display. */
export function breakdownOptionLabel(option: BreakdownOption): string {
  const label = option.label?.trim()
  return label ? label : formatColumnLabel(option.column)
}

/** The display label for a column of a declaration, else the formatted column. */
export function breakdownColumnLabel(
  declaration: BreakdownDeclaration | null | undefined,
  column: string,
): string {
  const option = declaration?.options.find((item) => item.column === column)
  return option ? breakdownOptionLabel(option) : formatColumnLabel(column)
}

/** The selected column when it is one of the options, else the default. */
export function resolveBreakdownSelection(
  declaration: BreakdownDeclaration,
  selected: string | null | undefined,
): string {
  return selected && declaration.options.some((option) => option.column === selected)
    ? selected
    : declaration.default
}

/**
 * The `breakdown` the tile-data request carries. Undefined when the tile has no
 * declaration or the selection is the default, so those requests are unchanged.
 */
export function breakdownRequestParam(
  declaration: BreakdownDeclaration | null | undefined,
  selected: string | null | undefined,
): string | undefined {
  if (!declaration) return undefined
  const column = resolveBreakdownSelection(declaration, selected)
  return column === declaration.default ? undefined : column
}

export interface TileRead {
  breakdown?: string
  data: TileDataResponse | null
}

/** An absent read means the saved widget is valid only at the original scope.
 * A failed read is explicit (null) so the reader can label the fallback. */
export function visibleTileReads(
  tiles: Pick<HydratedLayoutItem, 'i' | 'item_type' | 'pin_unavailable' | 'breakdown'>[],
  reads: Record<string, TileRead>,
  selections: Record<string, string>,
  hasControls: boolean,
  periodReads?: ReadonlySet<string>,
) {
  const data: Record<string, TileDataResponse | null> = {}
  const loading = new Set<string>()
  for (const tile of tiles) {
    if (tile.item_type === 'decoration' || tile.pin_unavailable) continue
    const read = reads[tile.i]
    const required = hasControls || periodReads?.has(tile.i)
    const declaration = getBreakdown(tile)
    const breakdown = breakdownRequestParam(declaration, selections[tile.i])
    // A new version may have removed a grouping. Its saved default can
    // render immediately when no control requires another query.
    if (!required && read?.breakdown && !breakdownRequestParam(declaration, read.breakdown)) continue
    if (read?.breakdown !== breakdown || (!read && required)) {
      loading.add(tile.i)
    } else if (read) {
      data[tile.i] = read.data
    }
  }
  return { data, loading }
}
