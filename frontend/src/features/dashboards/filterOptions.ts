/** Which columns the ad-hoc filter picker may offer.
 *
 * Extracted from `DashboardPage` so the conversation canvas can build the same
 * list. It previously lived as a private function there, and `ReportCanvas`
 * passed `options={[]}` — so "Add filter" rendered, opened a picker with no
 * columns, and looked broken rather than absent.
 *
 * Pure: `datasetSummary` supplies the semantic columns. A Filter narrows the
 * population, so only the columns that describe it are offered: those the
 * semantic layer marks as a dimension or a status (a column with no role is
 * offered too). Ids, timestamps, measures and audit metadata are not.
 *
 * A value is shown as itself, followed by what the semantic layer says it means
 * when that differs: `enum_values` maps a code to its meaning ("NA" -> "North
 * America"), but for readable values the meaning is a description ("North Hub"
 * -> "Internal team"), so the value alone or the meaning alone would mislead.
 */
import type { DashboardFilterOption } from './components/FilterPopover'
import type { DashboardDatasetSummary, HydratedLayoutItem } from './api'

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** Semantic-layer roles whose columns can be a population Filter. */
const FILTER_ROLES: ReadonlySet<string> = new Set(['dimension', 'status'])

export type FilterTile = Partial<Pick<HydratedLayoutItem, 'item_type' | 'widget_spec' | 'period_default'>>

/** Imported views with no period slots include undated rows. Preserve the
 * normal Report controls on mixed layouts and on unknown older tiles. */
export function filePeriod(tiles: readonly FilterTile[]): 'dated' | 'undated' | null {
  const views = tiles.filter(tile => tile.item_type !== 'decoration')
  if (!views.length || views.some(tile => tile.widget_spec?.source_values !== true)) return null
  if (views.every(tile => tile.period_default)) return 'dated'
  return views.some(tile => tile.period_default) ? null : 'undated'
}

export function buildFilterOptions(
  datasetSummary: DashboardDatasetSummary | null,
  tiles: readonly FilterTile[] = [],
): DashboardFilterOption[] {
  const layer = datasetSummary?.semantic_layer
  if (!isRecord(layer) || !Array.isArray(layer.columns)) {
    return []
  }

  const usesFilePeriod = filePeriod(tiles) === 'dated'
  return layer.columns.filter(isRecord).flatMap((column) => {
    if (usesFilePeriod && (column.type === 'date' || column.type === 'timestamp')) return []
    const name = typeof column.name === 'string' ? column.name : null
    if (!name) {
      return []
    }
    const role = typeof column.role === 'string' ? column.role : null
    if (role !== null && !FILTER_ROLES.has(role)) {
      return []
    }
    const enumValues = isRecord(column.enum_values) ? column.enum_values : {}
    return [
      {
        column: name,
        values: Object.entries(enumValues).map(([value, meaning]) => ({
          value,
          label:
            typeof meaning === 'string' && meaning.trim() && meaning.trim() !== value
              ? `${value} \u2014 ${meaning.trim()}`
              : value,
        })),
      },
    ]
  })
}
