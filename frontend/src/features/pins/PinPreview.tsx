import { useCallback } from 'react'

import { Markdown } from '@/components/Markdown'
import { WidgetSpecSchema, type PivotTableColumn, type TabularColumn } from '@/lib/widgetSpecs'
import { degradeWidgetSpec } from '@/widgets/degradeToResultTable'
import { fillMissingFormats } from '@/widgets/fillMissingFormats'
import { formatChange, formatCompact, formatMeasureDisplay, formatMeasureValue, readMeasure } from '@/widgets/formatNumber'
import { formatPivotPreviewCell, formatTabularPreviewCell } from '@/widgets/formatPreviewCell'
import { formatTimestampLikeValue } from '@/widgets/formatTimestampLikeValue'
import { versusLabel } from '@/widgets/comparisonLabel'
import { barLabels, barMode, detailsAreSigned, rowParts, valueText } from '@/widgets/barLayout'
import { widgetCaption, widgetNote } from '@/widgets/widgetCaption'
import { WidgetRenderer } from '@/widgets/WidgetRenderer'
import type { Pin } from './api'

export interface PinPreviewProps {
  pin: Pin
  height?: number
}

type Spec = ReturnType<typeof WidgetSpecSchema.parse>
const MAX_PREVIEW_ITEMS = 12

function resolvedSpec(pin: Pin): Spec | null {
  if (!pin.widget_spec || Object.keys(pin.widget_spec).length === 0) return null
  const parsed = WidgetSpecSchema.safeParse(fillMissingFormats(pin.widget_spec))
  if (parsed.success) return parsed.data
  const fallback = degradeWidgetSpec({
    spec: pin.widget_spec,
    rows: pin.last_result_rows,
    question: pin.original_question ?? pin.title,
  })
  const degraded = WidgetSpecSchema.safeParse(fillMissingFormats(fallback))
  return degraded.success ? degraded.data : null
}

function DataTable({
  columns,
  rows,
  formatCell,
}: {
  columns: Array<{ key: string; label: string }>
  rows: Array<Record<string, string | number | null>>
  formatCell: (value: string | number | null | undefined, key: string) => string
}) {
  return (
    <table>
      <thead><tr>{columns.map((column) => <th key={column.key} scope="col">{column.label}</th>)}</tr></thead>
      <tbody>{rows.map((row, index) => (
        <tr key={index}>{columns.map((column) => <td key={column.key}>{formatCell(row[column.key], column.key)}</td>)}</tr>
      ))}</tbody>
    </table>
  )
}

function PreviewData({ pin, spec }: { pin: Pin; spec: Spec | null }) {
  if (!pin.widget_spec || Object.keys(pin.widget_spec).length === 0) return <p>No preview available.</p>
  if (Array.isArray(pin.last_result_rows) && pin.last_result_rows.length === 0) return <p>No rows in this window.</p>
  if (!spec) return <p>Preview data is unavailable.</p>

  let data
  switch (spec.widget) {
    case 'prose':
      data = <Markdown content={spec.markdown} variant="widget" disableLinks />
      break
    case 'section_heading':
      data = <p>{spec.eyebrow ? `${spec.eyebrow}: ` : ''}{spec.text}</p>
      break
    case 'single_number': {
      const cards = [
        { label: spec.label, value: spec.value, format: spec.format, comparison: spec.comparison },
        ...(spec.cards ?? []),
      ]
      data = <ul>{cards.map((card, index) => {
        const measure = readMeasure(card.value, card.format ?? undefined)
        const value = measure ? formatCompact(measure.number, measure.format, spec.source_values) : formatMeasureDisplay(card.value, card.format ?? undefined)
        const comparison = card.comparison
        const baseline = comparison?.baseline ?? null
        const change = comparison && measure && baseline != null
          ? formatChange(measure.number, baseline, measure.format)
          : null
        const baselineLabel = change && measure && baseline != null
          ? `${versusLabel(comparison!.label)} ${formatCompact(baseline, measure.format)}`
          : comparison && 'baseline_value' in comparison && comparison.baseline_value
            ? `vs ${comparison.baseline_value}; ${comparison.label}`
            : comparison?.label
        return <li key={`${card.label}-${index}`}>
          <strong>{card.label}: </strong>{value}
          {comparison ? <span>{change
            ? `; ${change.absolute}${change.relative ? ` (${change.relative})` : ''}; ${baselineLabel}`
            : `; ${comparison.delta}; ${baselineLabel}`}</span> : null}
        </li>
      })}</ul>
      break
    }
    case 'ranked_breakdown': {
      const items = spec.items.slice(0, MAX_PREVIEW_ITEMS)
      const labels = barLabels(spec.items.map((item) => item.label))
      const mode = barMode(spec)
      const signDetail = spec.detail_signed ?? detailsAreSigned(spec.items)
      data = <>
        <p>{spec.title}: {spec.x_label}. Showing {items.length} of {spec.items.length} categories.</p>
        {spec.total != null ? <p>Total: {spec.total}{spec.total_items != null ? ` across ${spec.total_items} categories` : ''}.</p> : null}
        <ul>{items.map((item, index) => <li key={`${item.label}-${index}`}>
          <strong>{labels[index] ?? item.label}: </strong>
          {item.series
            ? item.series.map((series) => `${series.name} ${formatMeasureValue(series.value, spec.value_format ?? undefined)}`).join('; ')
            : rowParts(item, spec, mode, signDetail).value}
          {item.baseline != null && spec.comparison ? `; ${spec.comparison.name} ${valueText(item.baseline, spec.value_format ?? undefined, mode)}` : null}
          {item.detail != null ? `; detail ${rowParts(item, spec, mode, signDetail).detail}` : null}
          {item.detail_text != null ? ` · ${item.detail_text}` : null}
          {item.delta ? `; ${item.delta.text}` : null}
        </li>)}</ul>
      </>
      break
    }
    case 'time_trend': {
      const series = Array.isArray(spec.series) ? spec.series : [spec.series]
      const formatPoints = (points: Array<{ x: string; y: number | null }>) => points.slice(0, MAX_PREVIEW_ITEMS)
      const firstLinePoints = series[0].points
      const dates = firstLinePoints.map((point) => formatTimestampLikeValue(point.x, { includeYear: true }))
      const range = dates.length ? `${dates[0]} to ${dates[dates.length - 1]}` : 'no dates'
      data = <>
        <p>{spec.title}; {range}.</p>
        {series.map((line) => <section key={line.name}>
          <h3>{line.name}</h3>
          <p>Showing {Math.min(line.points.length, MAX_PREVIEW_ITEMS)} of {line.points.length} points.</p>
          <ul>{formatPoints(line.points).map((point, index) => <li key={`${point.x}-${index}`}>
            {formatTimestampLikeValue(point.x, { includeYear: true })}: {point.y == null ? 'No value' : formatMeasureValue(point.y, spec.y_format ?? undefined)}
          </li>)}</ul>
        </section>)}
        {spec.comparison ? <section><h3>{spec.comparison.name}</h3>
          <p>Showing {Math.min(spec.comparison.points.length, MAX_PREVIEW_ITEMS)} of {spec.comparison.points.length} comparison points.</p>
          <ul>{formatPoints(spec.comparison.points).map((point, index) => <li key={`${point.x}-${index}`}>
            {formatTimestampLikeValue(point.x, { includeYear: true })}: {point.y == null ? 'No value' : formatMeasureValue(point.y, spec.y_format ?? undefined)}
          </li>)}</ul>
        </section> : null}
      </>
      break
    }
    case 'tabular': {
      const columns = spec.columns as TabularColumn[]
      const rows = spec.rows.slice(0, MAX_PREVIEW_ITEMS)
      data = <>
        <p>{spec.title}; showing {rows.length} of {spec.total_rows ?? spec.rows.length} result rows.</p>
        <DataTable
          columns={columns}
          rows={rows}
          formatCell={(value, key) => {
            const column = columns.find((item) => item.key === key)!
            return formatTabularPreviewCell(value, column, spec.source_values)
          }}
        />
      </>
      break
    }
    case 'pivot_table': {
      const columns = [{ key: '__group', label: spec.group_label }, ...spec.columns] as Array<PivotTableColumn | { key: string; label: string }>
      const rows = spec.rows.slice(0, MAX_PREVIEW_ITEMS).map((row) => ({
        __group: row.row_role === 'total' ? 'Grand total' : row.row_role === 'subtotal' ? `${row.group} subtotal` : row.group,
        ...row.cells,
      }))
      data = <>
        <p>{spec.title}; showing {rows.length} of {spec.rows.length} grouped result rows.</p>
        <DataTable
          columns={columns}
          rows={rows}
          formatCell={(value, key) => {
            if (key === '__group') return value == null ? '—' : String(value)
            const column = spec.columns.find((item) => item.key === key)!
            return formatPivotPreviewCell(value, column)
          }}
        />
      </>
      break
    }
  }

  return <>
    {data}
    {widgetNote(spec) ? <p>{widgetNote(spec)}</p> : null}
    {widgetCaption(spec) ? <p>{widgetCaption(spec)}</p> : null}
  </>
}

/** Capped visual thumbnail plus a semantic representation of its widget data. */
export function PinPreview({ pin, height = 122 }: PinPreviewProps) {
  const spec = resolvedSpec(pin)
  const hasSpec = Boolean(pin.widget_spec) && Object.keys(pin.widget_spec).length > 0
  const disableThumbnailFocus = useCallback((node: HTMLDivElement | null) => {
    if (node) node.inert = true
  }, [])

  return (
    <>
      <div ref={disableThumbnailFocus} className="pl-preview" aria-hidden="true" style={{ height }}>
        {!hasSpec ? (
          <div className="pl-preview-empty" style={{ height }}>No preview available</div>
        ) : Array.isArray(pin.last_result_rows) && pin.last_result_rows.length === 0 ? (
          <div className="pl-preview-empty" style={{ height }}>No rows in this window</div>
        ) : spec ? <WidgetRenderer spec={pin.widget_spec} rows={pin.last_result_rows} question={pin.original_question ?? pin.title} suppressTitle /> : (
          <div className="pl-preview-empty" style={{ height }}>Preview data unavailable</div>
        )}
      </div>
      <div className="sr-only" role="group" aria-label={`${pin.title} result preview`}>
        <PreviewData pin={pin} spec={spec} />
      </div>
    </>
  )
}
