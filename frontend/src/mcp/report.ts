import { cellLabel, columnLabel, measureLabel, pointLabel } from '@/portable/viewData'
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

// The catalog binds a single measure inside series. Never plot just the
// first column of a multi-series or pivoted result.
function trendSpec(spec: Row, rows: Row[]): Row {
  const binding = spec.series ?? spec.y
  if (
    (Array.isArray(binding) && binding.length !== 1) ||
    spec.comparison ||
    spec.pivot ||
    spec.series_key
  )
    return { ...spec, value_key: undefined }
  const series = Array.isArray(binding) ? binding[0] : binding
  const keys = [...new Set(rows.flatMap(Object.keys))].filter((key) => key !== spec.x_key)
  const key =
    text(spec.value_key) ??
    text(spec.y_key) ??
    (isRow(series)
      ? (text(series.value_key) ?? text(series.key) ?? text(series.column))
      : text(series)) ??
    (keys.length === 1 ? keys[0] : undefined)
  return {
    ...spec,
    value_key: key,
    value_format: spec.y_format ?? spec.value_format ?? (isRow(series) ? series.format : undefined),
    y_label: text(spec.y_label) ?? (isRow(series) ? text(series.name) : undefined),
  }
}

const axisNumber = new Intl.NumberFormat('en-US', {
  notation: 'compact',
  maximumSignificantDigits: 4,
})

function trend(rows: Row[], columns: Column[], spec: Row) {
  if (spec.widget !== 'time_trend') return
  const dimension = columns.find((c) => c.key === spec.x_key)
  const measure = columns.find((c) => c.key === spec.value_key)
  if (!dimension || !measure || dimension === measure) return
  const samples = rows.flatMap((row, rowIndex) => {
    const value = numericValue(row[measure.key], measure)
    if (value === null || row[dimension.key] == null || !Object.hasOwn(row, dimension.key))
      return []
    return [
      {
        rowIndex,
        value,
        label: cell(row[dimension.key], dimension),
        display: figureLabel(cell(value, measure), measure),
      },
    ]
  })
  if (samples.length < 2) return
  const values = samples.map((p) => p.value)
  const yMin = Math.min(...values)
  const yMax = Math.max(...values)
  const range = yMax - yMin
  if (!Number.isFinite(range)) return
  const y = (value: number) => (range ? 180 - 160 * ((value - yMin) / range) : 100)
  const first = samples[0].rowIndex
  const span = samples[samples.length - 1].rowIndex - first
  const points = samples.map((sample) => ({
    ...sample,
    x: 20 + (380 * (sample.rowIndex - first)) / span,
    targetWidth: Math.min(40, 380 / span),
    y: y(sample.value),
  }))
  const crossesZero = yMin < 0 && yMax > 0
  const ticks = range ? [yMax, crossesZero ? 0 : yMin + range / 2, yMin] : [yMin]
  const yTicks = ticks.map((value, index) => ({
    y: y(value),
    label:
      index === 1 && crossesZero && Math.min(yMax, -yMin) / range < 0.12
        ? ''
        : Math.abs(value) >= 100000 && measure.format !== 'percent'
          ? axisNumber.format(value)
          : cell(value, measure),
    zero: value === 0,
  }))
  const xLabels = points.flatMap(({ x, label }, i) => {
    const anchor: 'start' | 'middle' | 'end' =
      i === 0 ? 'start' : i === points.length - 1 ? 'end' : 'middle'
    if (anchor === 'middle' && (i !== Math.floor(points.length / 2) || x < 135 || x > 285))
      return []
    const short = pointLabel(label, true)
    return [{ x, label: short.length > 12 ? short.slice(0, 11) + '…' : short, anchor }]
  })
  return { points, yMin, yMax, yTicks, xLabels, seriesLabel: text(spec.y_label) ?? measure.label }
}

function computedDelta(value: number, baseline: number, measure: Column) {
  const diff = value - baseline
  const sign = diff < 0 ? '-' : '+'
  if (measure.format === 'percent') return `${sign}${Math.abs(diff * 100).toFixed(1)} pts`
  if (baseline === 0)
    return `${sign}${measureLabel(Math.abs(diff), measure.format === 'currency' ? 'currency' : undefined)}`
  return `${sign}${measureLabel(Math.abs(diff / baseline), 'percent')}`
}

function comparison(row: Row, spec: Row, measure: Column) {
  const info = isRow(spec.comparison) ? spec.comparison : {}
  const key = text(info.baseline_key)
  const baseline = key && key !== measure.key ? numericValue(row[key], measure) : null
  const value = numericValue(row[measure.key], measure)
  if (key && baseline === null) return undefined
  let delta =
    text(row.delta) ??
    text(info.delta) ??
    text(spec.delta) ??
    (typeof row.delta === 'number' ? cellLabel(row.delta) : undefined)
  if (baseline !== null && value !== null) {
    if (baseline === 0 && measure.format !== 'percent' && delta?.includes('%')) {
      delta = computedDelta(value, baseline, measure)
    } else if (!delta) {
      delta = computedDelta(value, baseline, measure)
    }
  }
  const label = text(row.comparison) ?? text(info.label) ?? text(spec.comparison)
  const direction =
    baseline !== null && value !== null
      ? value > baseline
        ? 'up'
        : value < baseline
          ? 'down'
          : undefined
      : info.direction
  const good = spec.good_direction
  const tone =
    (good === 'up' || good === 'down') && (direction === 'up' || direction === 'down')
      ? direction === good
        ? 'positive'
        : 'failure'
      : undefined
  const description = [
    delta,
    label,
    baseline !== null && !delta ? 'vs. ' + cell(baseline, measure) : undefined,
  ]
    .filter(Boolean)
    .join(' ')
  return description ? { description, tone } : undefined
}

// Hosts can sort JSON object keys. The Report's column list and chart
// bindings still carry the intended order. Only current rows supply keys.
function orderedKeys(rows: Row[], spec: Row) {
  const remaining = new Set(rows.flatMap(Object.keys))
  const bindings = Array.isArray(spec.columns)
    ? spec.columns.filter(isRow).map((column) => column.key)
    : [spec.x_key ?? spec.label_key, spec.value_key]
  const ordered = bindings.filter(
    (key): key is string => typeof key === 'string' && remaining.delete(key),
  )
  return [...ordered, ...remaining]
}

function readView(value: unknown, index: number) {
  const view = isRow(value) ? value : {}
  const raw = view.status === 'current' && isRow(view.widget_spec) ? view.widget_spec : {}
  const units = isRow(view.units) ? view.units : {}
  // A widget can carry an entire old picture, or rows beyond the tool's cut.
  // Read figures and points from current rows, never from embedded snapshots.
  const rows =
    view.status === 'current' && Array.isArray(view.rows) && view.rows.every(isRow) ? view.rows : []
  const spec = raw.widget === 'time_trend' ? trendSpec(raw, rows) : raw
  const columns = orderedKeys(rows, spec).map((key) => column(key, rows, spec, units))
  const message = notice(view, rows.length)
  const cells = rows.map((row) =>
    columns.map((c) => cell(Object.hasOwn(row, c.key) ? row[c.key] : null, c)),
  )
  const figure =
    spec.widget === 'single_number' &&
    !message &&
    rows.length === 1 &&
    columns.length > 0 &&
    columns
      .slice(1)
      .every(
        (c) =>
          c.key === 'delta' ||
          c.key === 'comparison' ||
          c.key === 'previous' ||
          (isRow(spec.comparison) && c.key === spec.comparison.baseline_key),
      ) &&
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
    comparison: figure ? comparison(rows[0], spec, columns[0]) : undefined,
    line: trend(rows, columns, spec),
    bars: breakdown(rows, columns, spec),
  }
}

export type ReportView = ReturnType<typeof readView>

export function readReport(content: unknown) {
  if (!isRow(content) || content.kind !== 'report' || !Array.isArray(content.visuals)) return null
  const all = content.visuals.map(readView)
  const headlines = all.filter((view) => view.figure).slice(0, 3)
  const views = all.filter((view) => !headlines.includes(view))
  const firstChart = views.findIndex((view) => view.bars || view.line)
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
    headlines,
    views,
    initial: firstChart < 0 ? Math.max(firstResult, 0) : firstChart,
  }
}

export type Report = NonNullable<ReturnType<typeof readReport>>
