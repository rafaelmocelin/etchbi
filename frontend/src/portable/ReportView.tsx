import { useId, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { formatAxisTick } from '@/widgets/formatNumber'
import type { Cell, Format, View } from './report'
import {
  cellLabel,
  comparison,
  chronologicalValue,
  columnLabel,
  measureData,
  measureLabel,
  pointLabel,
} from './viewData'
import type { Point } from './viewData'

const AGGREGATE_LABELS = {
  sum: 'Sum',
  avg: 'Average',
  min: 'Minimum',
  max: 'Maximum',
  count: 'Row count',
  ratio: 'Sum',
}

function Pagination({
  children,
  length,
  size,
  label,
}: {
  children: (start: number, end: number) => ReactNode
  length: number
  size: number
  label: string
}) {
  const [page, setPage] = useState(0)
  const start = page * size
  const end = Math.min(start + size, length)
  const multiPage = length > size

  return (
    <>
      {children(start, end)}
      {multiPage && (
        <nav className="pagination" aria-label={label}>
          <p className="caption figures" role="status">
            {(start + 1).toLocaleString('en-US')}–{end.toLocaleString('en-US')} of{' '}
            {length.toLocaleString('en-US')}
          </p>
          <div className="actions">
            <Button
              type="button"
              size="sm"
              variant="secondary"
              aria-disabled={page === 0}
              onClick={() => setPage((current) => Math.max(0, current - 1))}
            >
              Previous
            </Button>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              aria-disabled={end === length}
              onClick={() =>
                setPage((current) => Math.min(Math.ceil(length / size) - 1, current + 1))
              }
            >
              Next
            </Button>
          </div>
        </nav>
      )}
    </>
  )
}

function DataTable({
  columns,
  rows,
  title,
  format,
}: {
  columns: string[]
  rows: Cell[][]
  title: string
  format?: Format
}) {
  if (rows.length === 0) return <p className="caption">No rows in this selection.</p>
  if (columns.length === 0) return <p className="caption">This snapshot has no columns.</p>

  return (
    <Pagination length={rows.length} size={20} label={`${title} pages`}>
      {(start, end) => (
        // A focusable, named region makes overflow keyboard-scrollable.
        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
        <div className="table-scroll" role="region" tabIndex={0} aria-label={title}>
          <Table>
            <caption className="sr-only">{title}</caption>
            <TableHeader>
              <TableRow>
                {columns.map((column, index) => (
                  <TableHead key={index} scope="col" className="label">
                    {column}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.slice(start, end).map((row, index) => (
                <TableRow key={start + index}>
                  {row.map((value, cellIndex) => (
                    <TableCell
                      className={typeof value === 'number' ? 'figures numeric-cell' : undefined}
                      key={cellIndex}
                    >
                      {format && cellIndex === 1 && typeof value === 'number' ? (
                        <span title={cellLabel(value)}>{measureLabel(value, format)}</span>
                      ) : (
                        cellLabel(value)
                      )}
                    </TableCell>
                  ))}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </Pagination>
  )
}

function extent(points: Point[]) {
  let min = 0
  let max = 0
  for (const { y } of points) {
    if (y === null) continue
    min = Math.min(min, y)
    max = Math.max(max, y)
  }
  const scale = Math.max(Math.abs(min), max) || 1
  return { min: min / scale, max: max / scale, scale }
}

function BarChart({ points, format }: { points: Point[]; format: Format }) {
  const { min, max, scale } = extent(points)
  const span = max - min
  const x = (value: number) => (span ? ((value / scale - min) * 100) / span : 0)
  const zero = x(0)
  return (
    <Pagination length={points.length} size={7} label="Ranked bars">
      {(start, end) => (
        <ol className="bars" start={start + 1} aria-label="Ranked bars">
          {points.slice(start, end).map(({ x: label, y }, index) => (
            <li key={start + index}>
              <div className="bar-label">
                <span title={pointLabel(label)}>{pointLabel(label)}</span>
                <span className="figures" title={y === null ? undefined : cellLabel(y)}>
                  {y === null ? 'Missing' : measureLabel(y, format)}
                </span>
              </div>
              <div className="widget-bar-track bar-track" aria-hidden="true">
                {y !== null && (
                  <span
                    className="bar-fill"
                    style={{ left: `${Math.min(zero, x(y))}%`, width: `${Math.abs(x(y) - zero)}%` }}
                  />
                )}
                {min < 0 && max > 0 && <span className="bar-zero" style={{ left: `${zero}%` }} />}
              </div>
            </li>
          ))}
        </ol>
      )}
    </Pagination>
  )
}

const LINE_WIDTH = 1000
const LINE_HEIGHT = 200

function lineScale(points: Point[]) {
  const { min, max, scale } = extent(points)
  if (min === max) {
    return { ticks: [0, 1], position: (value: number) => 1 - value }
  }
  const rough = (max - min) * (scale / 4)
  const magnitude = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 2.5, 5, 10].map((n) => n * magnitude).find((n) => n >= rough) ?? 0
  const normalizedStep = step / scale
  const bottom = Math.floor(min / normalizedStep)
  const top = Math.ceil(max / normalizedStep)
  const tickCount = top - bottom + 1
  if (
    !Number.isFinite(tickCount) ||
    tickCount < 2 ||
    !Number.isFinite(top * step) ||
    !Number.isFinite(bottom * step)
  ) {
    const span = max - min
    const ticks = [0, 0.25, 0.5, 0.75, 1].map((offset) => (min + offset * span) * scale)
    return { ticks, position: (value: number) => (max - value / scale) / span }
  }
  return {
    ticks: Array.from({ length: tickCount }, (_, index) => (bottom + index) * step),
    position: (value: number) => (top - value / step) / (top - bottom),
  }
}

function linePlot(points: Point[], position: (value: number) => number) {
  const timestamps = points.map(({ x }) => chronologicalValue(x))
  const first = timestamps[0]
  const last = timestamps.at(-1)
  const dateSpan = first !== null && last != null ? last - first : 0
  const time = dateSpan > 0 && timestamps.every((timestamp) => timestamp !== null)
  const markers: { x: number; y: number }[] = []
  const commands: string[] = []
  let previous: { x: number; y: number } | null = null
  let isolated = false
  for (const [index, { y }] of points.entries()) {
    if (y === null) {
      if (previous && isolated) markers.push(previous)
      previous = null
      continue
    }
    const offset = time
      ? (timestamps[index]! - first!) / dateSpan
      : index / Math.max(1, points.length - 1)
    const next = {
      x: points.length === 1 ? LINE_WIDTH / 2 : Math.round(offset * LINE_WIDTH),
      y: Math.round(position(y) * LINE_HEIGHT * 10) / 10,
    }
    commands.push(`${previous ? 'L' : 'M'}${next.x},${next.y}`)
    isolated = previous === null
    previous = next
  }
  if (previous && isolated) markers.push(previous)
  return { path: commands.join(' '), markers }
}

function LineChart({ points, format }: { points: Point[]; format: Format }) {
  const { ticks, position } = lineScale(points)
  const { path, markers } = linePlot(points, position)
  const first = pointLabel(points[0].x)
  const last = pointLabel(points[points.length - 1].x)

  return (
    <figure
      className="line-chart"
      role="img"
      aria-label="Line chart. Open View values for the data points."
    >
      <div className="line-body" aria-hidden="true">
        <svg
          viewBox={`0 0 ${LINE_WIDTH} ${LINE_HEIGHT}`}
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          {ticks.map((tick, index) => {
            const y = position(tick) * LINE_HEIGHT
            return (
              <line
                className={tick === 0 ? 'chart-zero' : 'chart-grid'}
                key={index}
                x1="0"
                x2={LINE_WIDTH}
                y1={y}
                y2={y}
                vectorEffect="non-scaling-stroke"
              />
            )
          })}
          <path className="chart-line" d={path} vectorEffect="non-scaling-stroke" />
          {markers.length > 0 && (
            <path
              className="chart-marker"
              d={markers.map(({ x, y }) => `M${x},${y}h.01`).join(' ')}
              vectorEffect="non-scaling-stroke"
            />
          )}
        </svg>
        <div className="line-values figures">
          {ticks.map((tick, index) => (
            <span key={index} style={{ top: `${position(tick) * 100}%` }}>
              {Math.abs(tick) >= 100_000 && Math.abs(tick) < 1e19 && format !== 'percent'
                ? formatAxisTick(tick, format)
                : measureLabel(tick, format)}
            </span>
          ))}
        </div>
      </div>
      <figcaption className="line-ends figures" aria-hidden="true">
        <span title={first}>
          {pointLabel(points[0].x, points.length > 1 && first.slice(0, 4) === last.slice(0, 4))}
        </span>
        {points.length > 1 && (
          <span title={last}>
            {pointLabel(points[points.length - 1].x, first.slice(0, 4) === last.slice(0, 4))}
          </span>
        )}
      </figcaption>
    </figure>
  )
}

function ChartValues({ points, view, format }: { points: Point[]; view: View; format: Format }) {
  const data = useMemo(() => points.map(({ x, y }) => [x, y]), [points])
  return (
    <DataTable
      title={`${view.title} values`}
      columns={[
        columnLabel(view.x ?? ''),
        view.aggregate === 'count'
          ? 'Rows'
          : view.aggregate === 'ratio'
            ? view.title
            : columnLabel(view.y ?? ''),
      ]}
      rows={data}
      format={format}
    />
  )
}

export function ReportView({
  view,
  rows,
  columns,
  prior,
  filtered,
  revision,
}: {
  view: View
  rows: Cell[][]
  columns: string[]
  prior: Cell[][]
  filtered: boolean
  revision: number
}) {
  const heading = useId()
  const data = useMemo(
    () => (view.type === 'table' ? null : measureData(rows, columns, view)),
    [rows, columns, view],
  )
  const aggregate = view.aggregate ?? 'sum'
  const format = view.format ?? 'number'
  const points = data?.points ?? []
  const delta = useMemo(
    () => comparison(data?.points?.[0]?.y ?? null, prior, columns, view),
    [data, prior, columns, view],
  )
  const hasMeasure = points.some(({ y }) => y !== null)

  return (
    <section
      className={`report-view report-view--${view.type} widget-frame widget-frame--chart`}
      aria-labelledby={heading}
    >
      <h2 id={heading}>{view.title}</h2>
      {view.type !== 'table' && (
        <p className="caption method">
          {AGGREGATE_LABELS[aggregate]}
          {aggregate !== 'count' && ` of ${columnLabel(view.y ?? '').toLowerCase()}`}
          {view.denominator && ` divided by sum of ${columnLabel(view.denominator).toLowerCase()}`}
          {view.x && view.type !== 'number' && ` by ${columnLabel(view.x).toLowerCase()}`}
        </p>
      )}
      <div className="view-data">
        {view.type === 'table' ? (
          <DataTable
            key={revision}
            title={view.title}
            columns={columns.map(columnLabel)}
            rows={rows}
          />
        ) : data?.error ? (
          <p className="view-error">{data.error}</p>
        ) : view.type === 'number' && hasMeasure ? (
          <p className="widget-figure headline-figure figures" title={cellLabel(points[0].y)}>
            {measureLabel(points[0].y!, format)}
          </p>
        ) : !hasMeasure ? (
          <p className="caption">
            {rows.length === 0
              ? 'No rows in this selection.'
              : aggregate === 'ratio'
                ? 'A rate needs numeric totals and a nonzero denominator.'
                : 'No numeric values in this selection.'}
          </p>
        ) : view.type === 'line' ? (
          <LineChart points={points} format={format} />
        ) : (
          <BarChart key={revision} points={points} format={format} />
        )}
      </div>
      {delta && (
        <p className="caption comparison">
          <span className="figures" data-direction={Math.sign(delta.difference)}>
            {delta.change}
          </span>{' '}
          vs prior period <span className="figures">{delta.baseline}</span>
        </p>
      )}
      {hasMeasure && (view.type === 'bar' || view.type === 'line') && (
        <details className="chart-details">
          <summary>View values</summary>
          <ChartValues key={revision} points={points} view={view} format={format} />
        </details>
      )}
      {view.type !== 'table' && format === 'percent' && aggregate !== 'ratio' && (
        <p className="caption rate-note">
          Percentages use ratios from the file. For weighted rates, calculate from totals at the
          intended grain before exporting.
        </p>
      )}
      {view.reading !== undefined && (
        <div className="reading">
          <p className={filtered ? 'reading-scope' : 'label'}>
            {filtered ? 'Reading for the unfiltered snapshot' : 'Snapshot reading'}
          </p>
          <p className="verbatim">{view.reading}</p>
        </div>
      )}
    </section>
  )
}
