import { cellLabel, columnLabel, measureLabel } from '@/portable/viewData'
import { barExtent, barGeometry, barMode, zeroPosition } from '@/widgets/barLayout'
import { formatNumber } from '@/widgets/formatNumber'

type Row = Record<string, unknown>

function isRow(value: unknown): value is Row {
  return !!value && typeof value === 'object' && !Array.isArray(value)
}

function text(value: unknown) {
  return typeof value === 'string' && value.trim() ? value : undefined
}

// Only the top-level link produced by backend.mcp_server.links.report_link.
// An installation can have a path prefix. Never follow links in rows or widgets.
function publishedLink({ link, dataset_id, id }: Row) {
  if (typeof link !== 'string' || !/^https?:\/\/[^/?#@\s\\]+\//i.test(link) || /[\s\\]/.test(link))
    return
  if (![id, dataset_id].every((part) => typeof part === 'string' && /^[\w-]+$/.test(part))) return
  const path = `/datasets/${dataset_id}/reports/${id}`
  try {
    const url = new URL(link)
    if (url.username || url.password || !url.pathname.endsWith(path)) return
    if (url.search === '?view=published' && !url.hash && link.endsWith(path + url.search))
      return link
  } catch {
    // The table is still useful if the installation supplied a bad link.
  }
}

const refreshed = new Intl.DateTimeFormat('en-US', {
  year: 'numeric',
  month: 'short',
  day: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
})

function refreshTime(value: unknown) {
  if (typeof value === 'string' && Number.isFinite(Date.parse(value)))
    return refreshed.format(new Date(value))
}

function notice(view: Row, length: number) {
  const count = typeof view.row_count === 'number' ? view.row_count : null
  switch (view.status) {
    case 'current':
      if (count !== null && count > length)
        return `Only ${length} of ${cellLabel(count)} rows were returned.`
      if (view.rows_truncated) return 'Only part of this result was returned.'
      if (!length) return 'No rows were received for this view.'
      return
    case 'empty':
      return 'No rows matched this view.'
    case 'failed':
      return 'This view failed to refresh.'
    case 'not_refreshed':
      return 'The refresh stopped before it reached this view.'
    case 'superseded':
      return 'A newer publication replaced this view. Its old values are hidden.'
    case 'unavailable':
      return 'This view is no longer available.'
    default:
      return 'This view has no current data.'
  }
}

function column(key: string, rows: Row[], spec: Row, units: Row) {
  const meta = Array.isArray(spec.columns)
    ? spec.columns.find((c): c is Row => isRow(c) && c.key === key)
    : undefined
  const unit = isRow(units[key]) ? units[key] : {}
  const bound = spec.value_key === key
  const currency = text(unit.currency)
  const format = (bound ? (spec.value_format ?? spec.format) : meta?.format) ?? unit.format
  const suffix = currency ?? text(unit.unit)
  const label = text(meta?.label) ?? columnLabel(key)
  return {
    key,
    label: suffix ? `${label} (${suffix})` : label,
    unit: suffix,
    format: currency && currency !== 'USD' ? 'number' : format,
    numeric:
      bound ||
      meta?.type === 'number' ||
      !!unit.format ||
      !!unit.currency ||
      rows.some((row) => typeof row[key] === 'number'),
  }
}

type Column = ReturnType<typeof column>

// PostgreSQL NUMERIC (including SUM(bigint)) crosses MCP as a decimal string.
// A text key such as "0004" must keep its identity. Use only declared measures.
function numericValue(value: unknown, column: Column) {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (
    !column.numeric ||
    typeof value !== 'string' ||
    !/^[+-]?\d+(?:\.\d+)?(?:e[+-]?\d+)?$/i.test(value)
  )
    return null
  const n = Number(value)
  return Number.isFinite(n) && Math.abs(n) <= Number.MAX_SAFE_INTEGER ? n : null
}

function cell(value: unknown, column: Column) {
  const n = numericValue(value, column)
  if (n === null) {
    if (value == null || typeof value === 'string') return cellLabel(value ?? null)
    return JSON.stringify(value)
  }
  if (column.format === 'percent') return measureLabel(n, 'percent')
  if (column.format === 'currency') return measureLabel(n, 'currency')
  if (column.format === 'points') return formatNumber(n, 'points')
  if (column.format === 'number') return measureLabel(n)
  return cellLabel(n)
}

function figureLabel(display: string, column: Column) {
  if (!column.unit || column.format === 'percent' || column.format === 'currency') return display
  return `${display} ${column.unit}`
}

function breakdown(rows: Row[], columns: Column[], spec: Row) {
  if (spec.widget !== 'ranked_breakdown' || !rows.length) return
  const dimension = columns.find((column) => column.key === spec.label_key)
  const measure = columns.find((column) => column.key === spec.value_key)
  if (!dimension || !measure || measure === dimension) return
  const items = []
  for (const row of rows) {
    const value = numericValue(row[measure.key], measure)
    if (value === null || !Object.hasOwn(row, dimension.key)) return
    items.push({
      label: cell(row[dimension.key], dimension),
      value,
      display: figureLabel(cell(row[measure.key], measure), measure),
    })
  }
  const mode = barMode({ items, value_format: measure.format === 'percent' ? 'percent' : 'number' })
  const extent = barExtent(items, mode)
  return {
    zero: mode === 'diverging' ? zeroPosition(extent) : undefined,
    items: items.map((item) => ({ ...item, ...barGeometry(item.value, extent) })),
  }
}

// Hosts can sort JSON object keys. The Report's column list and chart
// bindings still carry the intended order. Only current rows supply keys.
function orderedKeys(rows: Row[], spec: Row) {
  const remaining = new Set(rows.flatMap(Object.keys))
  const bindings = Array.isArray(spec.columns)
    ? spec.columns.filter(isRow).map((column) => column.key)
    : [spec.label_key, spec.value_key]
  const ordered = bindings.filter(
    (key): key is string => typeof key === 'string' && remaining.delete(key),
  )
  return [...ordered, ...remaining]
}

function readView(value: unknown, index: number) {
  const view = isRow(value) ? value : {}
  const spec = view.status === 'current' && isRow(view.widget_spec) ? view.widget_spec : {}
  const units = isRow(view.units) ? view.units : {}
  // A widget can carry an entire old picture, or rows beyond the tool's cut.
  // Consult it only for column bindings and formatting. Never read its values.
  const rows =
    view.status === 'current' && Array.isArray(view.rows) && view.rows.every(isRow) ? view.rows : []
  const columns = orderedKeys(rows, spec).map((key) => column(key, rows, spec, units))
  const message = notice(view, rows.length)
  const cells = rows.map((row) =>
    columns.map((c) => cell(Object.hasOwn(row, c.key) ? row[c.key] : null, c)),
  )
  const figure =
    spec.widget === 'single_number' &&
    !message &&
    rows.length === 1 &&
    columns.length === 1 &&
    spec.value_key === columns[0].key
      ? figureLabel(cells[0][0], columns[0])
      : undefined
  return {
    title: text(view.title) ?? text(spec.title) ?? text(spec.label) ?? `View ${index + 1}`,
    time:
      view.status === 'current' || view.status === 'empty'
        ? refreshTime(view.refreshed_at)
        : undefined,
    count: rows.length === 1 ? '1 row' : `${cellLabel(rows.length)} rows`,
    notice: message ?? (columns.length ? undefined : 'No columns were received for this view.'),
    failed: view.status === 'failed',
    empty: view.status === 'empty',
    columns,
    cells,
    figure,
    bars: breakdown(rows, columns, spec),
  }
}

export type ReportView = ReturnType<typeof readView>

export function readReport(content: unknown) {
  if (!isRow(content) || content.kind !== 'report' || !Array.isArray(content.visuals)) return null
  const views = content.visuals.map(readView)
  // Keep a simple leading KPI in sight while inspecting the other views.
  const headline = views.length > 1 && views[0].figure ? views.shift() : undefined
  const firstChart = views.findIndex((view) => view.bars)
  const firstResult = views.findIndex((view) => view.cells.length)
  return {
    title: text(content.title) ?? 'Published report',
    version: typeof content.version === 'number' ? content.version : undefined,
    link: publishedLink(content),
    // Overlapping refreshes can return "superseded" with current views.
    // A republish marks the individual views themselves "superseded".
    notice:
      content.refresh_status === 'failed'
        ? 'Some views could not refresh.'
        : content.refresh_status === 'superseded'
          ? 'A newer refresh replaced this one.'
          : undefined,
    headline,
    views,
    initial: firstChart < 0 ? Math.max(firstResult, 0) : firstChart,
  }
}

export type Report = NonNullable<ReturnType<typeof readReport>>
