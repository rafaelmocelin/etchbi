import { categoryLabel } from '@/lib/categoryLabel'
import { formatNumber } from '@/widgets/formatNumber'
import { validDate } from './report'
import type { Aggregate, Cell, Format, View, PortableReport } from './report'

const DATE_VALUE = /^\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2}))?$/
const decimal = new Intl.NumberFormat('en-US', { maximumSignificantDigits: 21 })
const scientific = new Intl.NumberFormat('en-US', {
  notation: 'scientific',
  maximumSignificantDigits: 4,
})
const shortDay = new Intl.DateTimeFormat('en-US', {
  day: 'numeric',
  month: 'short',
  timeZone: 'UTC',
})
const fullDay = new Intl.DateTimeFormat('en-US', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  timeZone: 'UTC',
})
const FILTER_OPTION_LIMIT = 48

interface ColumnFilter {
  column: string
}

export type Filter =
  | (ColumnFilter & { kind: 'value'; value: Cell })
  | (ColumnFilter & { kind: 'search'; query: string })

interface Bucket {
  count: number
  exponent: number
  sum: bigint
  min: number
  max: number
  denominator?: Bucket
}

export interface Point {
  x: Cell
  y: number | null
}

export type MeasureData = { points: Point[]; error?: never } | { points?: never; error: string }

const columnRank = { number: 0, string: 1, boolean: 2 } as const

export function chronologicalValue(value: Cell): number | null {
  if (typeof value !== 'string' || !DATE_VALUE.test(value)) return null
  const timestamp = Date.parse(value)
  return Number.isFinite(timestamp) ? timestamp : null
}

export function compareCells(a: Cell, b: Cell): number {
  if (a === b) return 0
  if (a === null) return 1
  if (b === null) return -1
  if (typeof a !== typeof b) {
    return (
      columnRank[typeof a as keyof typeof columnRank] -
      columnRank[typeof b as keyof typeof columnRank]
    )
  }
  if (typeof a === 'string' && typeof b === 'string') {
    const aTime = chronologicalValue(a)
    const bTime = chronologicalValue(b)
    // A column with dates and labels keeps a total order as well.
    if (aTime !== null && bTime !== null && aTime !== bTime) return aTime - bTime
    if ((aTime === null) !== (bTime === null)) return aTime === null ? 1 : -1
  }
  return a < b ? -1 : 1
}

function add(bucket: Bucket, value: number) {
  bucket.count++
  bucket.min = Math.min(bucket.min, value)
  bucket.max = Math.max(bucket.max, value)
  // Align decimal coefficients before adding. Converting a large intermediate
  // sum to Number would lose low digits, even when the final total is small.
  let coefficient: bigint
  let exponent = 0
  if (Number.isSafeInteger(value)) {
    coefficient = BigInt(value)
  } else {
    const [mantissa, power = '0'] = String(value).split('e')
    const [whole, fraction = ''] = mantissa.split('.')
    coefficient = BigInt(whole + fraction)
    exponent = Number(power) - fraction.length
  }
  if (exponent < bucket.exponent) {
    bucket.sum *= 10n ** BigInt(bucket.exponent - exponent)
    bucket.exponent = exponent
  }
  bucket.sum += coefficient * 10n ** BigInt(exponent - bucket.exponent)
}

function result(bucket: Bucket, aggregate: Aggregate): number | null {
  if (aggregate === 'count') return bucket.count
  if (bucket.count === 0) return null
  if (aggregate === 'min') return bucket.min
  if (aggregate === 'max') return bucket.max
  if (aggregate === 'avg' || aggregate === 'ratio') {
    const divisor = bucket.denominator?.sum ?? BigInt(bucket.count)
    if (divisor === 0n) return null
    // Keep enough significant digits even when the denominator is much larger.
    // Divide the aligned totals before either is rounded to a floating-point value.
    const places = Math.max(0, 22 + String(divisor).length - String(bucket.sum).length)
    const quotient = (bucket.sum * 10n ** BigInt(places)) / divisor
    const exponent = bucket.exponent - (bucket.denominator?.exponent ?? 0) - places
    return Number(`${quotient}e${exponent}`)
  }
  return Number(`${bucket.sum}e${bucket.exponent}`)
}

export function measureData(rows: Cell[][], columns: string[], view: View): MeasureData {
  const aggregate = view.aggregate ?? 'sum'
  const xIndex = view.type === 'number' ? -1 : columns.indexOf(view.x ?? '')
  const yIndex = columns.indexOf(view.y ?? '')
  const denominatorIndex = columns.indexOf(view.denominator ?? '')
  const groups = new Map<Cell, Bucket>()
  const newBucket = () => ({ count: 0, exponent: 0, sum: 0n, min: Infinity, max: -Infinity })
  if (view.type === 'number') groups.set(null, newBucket())

  for (const row of rows) {
    const x = row[xIndex] ?? null
    let bucket = groups.get(x)
    if (!bucket) {
      bucket = newBucket()
      groups.set(x, bucket)
    }
    if (aggregate === 'count') {
      bucket.count++
    } else {
      if (aggregate === 'ratio') {
        // SUM ignores nulls independently in each column, as in the saved SQL.
        const denominator = row[denominatorIndex]
        bucket.denominator ??= newBucket()
        if (denominator !== null) {
          if (typeof denominator !== 'number') return { error: 'Use a numeric denominator.' }
          add(bucket.denominator, denominator)
        }
      }
      const value = row[yIndex]
      if (value === null) continue
      if (typeof value !== 'number')
        return {
          error:
            'This measure needs numeric cells. Open a snapshot with numbers in the measure column or use a count view.',
        }
      add(bucket, value)
    }
  }

  const points = []
  for (const [x, bucket] of groups) {
    const y = result(bucket, aggregate)
    if (y !== null && !Number.isFinite(y)) {
      return { error: 'The aggregate exceeds the numeric range of this viewer.' }
    }
    points.push({ x, y })
  }
  if (view.type === 'bar') {
    points.sort((a, b) => {
      if (a.y === b.y) return compareCells(a.x, b.x)
      if (a.y === null) return 1
      if (b.y === null) return -1
      return a.y > b.y ? -1 : 1
    })
  } else if (view.type === 'line') {
    points.sort((a, b) => compareCells(a.x, b.x))
  }
  return { points }
}

export function distinctFilterValues(rows: Cell[][], index: number): Cell[] | null {
  const values = new Set<Cell>()
  for (const row of rows) {
    values.add(row[index])
    if (values.size > FILTER_OPTION_LIMIT) return null
  }
  return [...values].sort(compareCells)
}

export function filterRows(rows: Cell[][], columns: string[], filter: Filter | null): Cell[][] {
  if (filter === null) return rows
  const index = columns.indexOf(filter.column)
  if (filter.kind === 'value') return rows.filter((row) => row[index] === filter.value)
  const query = filter.query.toLowerCase()
  return rows.filter(
    (row) => row[index] !== null && String(row[index]).toLowerCase().includes(query),
  )
}

export function columnLabel(name: string): string {
  const words = name.replaceAll('_', ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

export function cellLabel(cell: Cell): string {
  if (cell === null || typeof cell === 'string') return categoryLabel(cell)
  if (typeof cell === 'number') {
    const size = Math.abs(cell)
    return size >= 1e21 || (size > 0 && size < 1e-8) ? cell.toString() : decimal.format(cell)
  }
  return String(cell)
}

export function measureLabel(value: number, format: Format = 'number'): string {
  const size = Math.abs(value)
  if (size >= 1e19 || (size > 0 && size < 1e-9 && format !== 'currency')) {
    if (format === 'percent')
      return `${scientific.format(value).replace(/E(-?\d+)$/, (_, exponent) => `E${Number(exponent) + 2}`)}%`
    if (format === 'currency') return `${value < 0 ? '-' : ''}$${scientific.format(size)}`
    return scientific.format(value)
  }
  return formatNumber(value, format)
}

export function pointLabel(value: Cell, compact = false): string {
  return compact &&
    typeof value === 'string' &&
    value.length === 10 &&
    chronologicalValue(value) !== null
    ? shortDay.format(new Date(value))
    : cellLabel(value)
}

export function snapshotLabel(date: string, now: Date): string {
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())
  const days = Math.round((today - Date.parse(date)) / 86_400_000)
  if (days < 0) return 'Future-dated snapshot'
  if (days === 0) return 'Dated today'
  return `${decimal.format(days)} ${days === 1 ? 'day' : 'days'} old`
}

export function snapshotDate(date: string): string {
  return fullDay.format(new Date(date))
}

export interface DateColumn {
  column: string
  latest: string
}

export function dateColumns({
  columns,
  rows,
}: Pick<PortableReport, 'columns' | 'rows'>): DateColumn[] {
  return columns.flatMap((column, index) => {
    let latest = ''
    for (const row of rows) {
      const value = row[index]
      if (value === null) continue
      if (!validDate(value)) return []
      if (value > latest) latest = value
    }
    return latest ? [{ column, latest }] : []
  })
}

export interface Period {
  column: string
  preset: string
  start: string
  end: string
}

const dayMs = 86_400_000
function dayString(time: number) {
  return new Date(Math.max(time, Date.parse('0001-01-01'))).toISOString().slice(0, 10)
}

export function periodFor(date: DateColumn, preset: string): Period {
  const days = Number(preset)
  return {
    column: date.column,
    preset,
    start: days ? dayString(Date.parse(date.latest) - (days - 1) * dayMs) : '',
    end: days ? date.latest : '',
  }
}

export function activePeriod(period: Period | null): period is Period {
  return !!period && validDate(period.start) && validDate(period.end) && period.start <= period.end
}

export function selectRows(
  report: Pick<PortableReport, 'rows' | 'columns'>,
  filters: Filter[],
  period: Period | null,
) {
  const selected = filters.reduce(
    (rows, filter) => filterRows(rows, report.columns, filter),
    report.rows,
  )
  if (!activePeriod(period)) return { rows: selected, prior: [] }
  const { column, start, end } = period
  const index = report.columns.indexOf(column)
  const priorStart = dayString(Date.parse(start) - (Date.parse(end) - Date.parse(start) + dayMs))
  const rows: Cell[][] = []
  const prior: Cell[][] = []
  for (const row of selected) {
    const day = row[index]
    if (typeof day !== 'string' || day < priorStart || day > end) continue
    if (day < start) prior.push(row)
    else rows.push(row)
  }
  return { rows, prior }
}

export function comparison(current: number | null, prior: Cell[][], columns: string[], view: View) {
  if (current === null || !prior.length || view.type !== 'number') return null
  const baseline = measureData(prior, columns, view).points?.[0].y
  if (baseline == null || !Number.isFinite(current - baseline)) return null
  const difference = current - baseline
  const sign = difference > 0 ? '+' : difference < 0 ? '−' : ''
  const size = Math.abs(difference)
  const relative = (size / Math.abs(baseline)) * 100
  const change =
    view.format === 'percent'
      ? sign + measureLabel(size, 'percent').replace(/%/g, ' pp')
      : sign +
        measureLabel(size, view.format) +
        (Number.isFinite(relative) ? ` (${sign}${relative.toFixed(1)}%)` : '')
  return { change, baseline: measureLabel(baseline, view.format), difference }
}
