import { categoryLabel } from '@/lib/categoryLabel'
export interface DashboardFilter {
  column: string
  values: Array<string | null>
}

interface TileColumnsLike {
  pin_result_columns: string[]
}

export type FilterTone = 'applied' | 'unaffected'

export interface TileFilterScope {
  tone: FilterTone
  label: string
}

/**
 * Preview-only estimate used by FilterPopover before tile responses arrive.
 *
 * The authoritative per-tile chip state comes from the backend tile-data response.
 */
export function tileFilterScope(
  pinResultColumns: string[],
  filters: DashboardFilter[],
  semanticColumns?: ReadonlySet<string>,
): TileFilterScope | null {
  if (filters.length === 0) {
    return null
  }

  const resultSet = new Set(pinResultColumns)

  // A column is "truly missing" only when it's absent from both the result set
  // AND the underlying table schema.
  const trulyMissingColumns = filters
    .map((filter) => filter.column)
    .filter(
      (column) => !resultSet.has(column) && !(semanticColumns?.has(column) ?? false),
    )

  if (trulyMissingColumns.length > 0) {
    return {
      tone: 'unaffected',
      label: `Not affected by ${trulyMissingColumns.map(formatColumnLabel).join(' · ')}`,
    }
  }

  return {
    tone: 'applied',
    label: filters.map((filter) => filter.values.map(categoryLabel).join(', ')).join(' · '),
  }
}

export function affectedTileCount(
  tiles: TileColumnsLike[],
  filters: DashboardFilter[],
  semanticColumns?: ReadonlySet<string>,
): { affected: number; total: number } {
  if (filters.length === 0) {
    return { affected: tiles.length, total: tiles.length }
  }

  const affected = tiles.filter(
    (tile) =>
      tileFilterScope(tile.pin_result_columns, filters, semanticColumns)?.tone === 'applied',
  ).length
  return { affected, total: tiles.length }
}

function formatColumnLabel(column: string): string {
  return column
    .split('_')
    .filter((part) => part.length > 0)
    .map((part) => part[0].toUpperCase() + part.slice(1))
    .join(' ')
}
