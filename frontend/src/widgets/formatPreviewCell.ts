import { categoryLabel } from '@/lib/categoryLabel'
import type { PivotTableColumn, TabularColumn } from '@/lib/widgetSpecs'
import { formatMeasureValue, formatNumber } from '@/widgets/formatNumber'
import { formatTimestampLikeValue } from '@/widgets/formatTimestampLikeValue'

type CellValue = string | number | null | undefined

/** Text equivalent of the cell labels used by the visible table widgets. */
export function formatTabularPreviewCell(
  value: CellValue, column: TabularColumn, sourceValues?: boolean | null,
): string {
  if (value == null) return sourceValues ? categoryLabel(null) : '—'
  if (sourceValues && column.type === 'string') return categoryLabel(String(value))
  const kind = column.kind ?? (column.type === 'number' ? 'number' : 'text')
  if (kind === 'date') return typeof value === 'string' ? formatTimestampLikeValue(value, { includeYear: true }) : String(value)
  if (kind === 'category') return String(value)
  if (kind === 'text' && typeof value === 'string') {
    const date = formatTimestampLikeValue(value, { includeYear: true })
    if (date !== value) return date
  }
  if (kind === 'delta') {
    if (typeof value !== 'number') return String(value)
    const sign = value >= 0 ? '+' : '−'
    return `${sign}${formatNumber(Math.abs(value), 'number')}%`
  }
  // A share column draws a bar scaled against share_max; that scale does not
  // change the underlying measure or its declared display format.
  if (kind === 'share') return typeof value === 'number' ? formatMeasureValue(value, column.format ?? 'number') : '—'
  const format = column.format ?? (kind === 'currency' || kind === 'percent' || kind === 'compact' || kind === 'number' ? kind : undefined)
  return typeof value === 'string' || typeof value === 'number'
    ? formatMeasureValue(value, format)
    : String(value)
}

/** Text equivalent of the values in the visible pivot table. */
export function formatPivotPreviewCell(value: CellValue, column: PivotTableColumn): string {
  if (value == null) return '—'
  if (column.format === 'string') {
    if (typeof value === 'string') {
      const date = formatTimestampLikeValue(value, { includeYear: true })
      if (date !== value) return date
    }
    return formatMeasureValue(value)
  }
  return formatMeasureValue(value, column.format)
}
