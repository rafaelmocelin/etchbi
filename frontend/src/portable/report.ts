export const REPORT_LIMITS = {
  bytes: 10 * 1024 * 1024,
  rows: 50_000,
  columns: 128,
  cells: 500_000,
  views: 12,
} as const

export type Cell = string | number | null | boolean
export type Aggregate = 'sum' | 'avg' | 'min' | 'max' | 'count' | 'ratio'
export type Format = 'number' | 'percent' | 'currency'

export interface View {
  title: string
  type: 'number' | 'line' | 'bar' | 'table'
  x?: string
  y?: string
  denominator?: string
  aggregate?: Aggregate
  format?: Format
  reading?: string
}

export interface PortableReport {
  version: 1
  title: string
  as_of: string
  source?: string
  summary?: string
  grain?: string
  definitions?: Record<string, string>
  columns: string[]
  rows: Cell[][]
  views: View[]
}

type Check<T> = { value: T; error?: never } | { value?: never; error: string }

const encoder = new TextEncoder()
const validText = (value: string) =>
  !value.includes('\0') &&
  !/[\ud800-\udfff]/u.test(value) &&
  (value.length <= 8192 || encoder.encode(value).length <= 32768)
const FILE_TYPE = /\.json$/i
const COLUMN_NAME = /^[a-z][a-z0-9_]{0,54}$/
const DAY = /^\d{4}-\d{2}-\d{2}$/
const REPORT_KEYS = new Set([
  'version',
  'title',
  'as_of',
  'source',
  'summary',
  'grain',
  'definitions',
  'columns',
  'rows',
  'views',
])
const VIEW_KEYS = new Set(['title', 'type', 'x', 'y', 'denominator', 'aggregate', 'format', 'reading'])
const VIEW_TYPES = new Set(['number', 'line', 'bar', 'table'])
const AGGREGATES = new Set(['sum', 'avg', 'min', 'max', 'count', 'ratio'])
const FORMATS = new Set(['number', 'percent', 'currency'])

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export function validDate(value: unknown): value is string {
  if (typeof value !== 'string' || !DAY.test(value) || value.startsWith('0000-')) return false
  const date = new Date(value + 'T00:00:00Z')
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value
}

function optionalText(value: unknown): boolean {
  return value === undefined || (typeof value === 'string' && validText(value))
}

function validCell(value: unknown): value is Cell {
  return (
    value === null ||
    (typeof value === 'string' && validText(value)) ||
    typeof value === 'boolean' ||
    (typeof value === 'number' &&
      Number.isFinite(value) &&
      (!Number.isInteger(value) || Number.isSafeInteger(value)))
  )
}

function validView(view: unknown, columns: ReadonlySet<string>): view is View {
  if (!record(view) || Object.keys(view).some((key) => !VIEW_KEYS.has(key))) return false
  const { type, title, x, y, denominator, aggregate, format, reading } = view
  const column = (value: unknown) => typeof value === 'string' && columns.has(value)
  return (
    typeof title === 'string' &&
    title.trim().length > 0 &&
    title.length <= 240 &&
    validText(title) &&
    typeof type === 'string' &&
    VIEW_TYPES.has(type) &&
    (type === 'line' || type === 'bar' || x !== undefined ? column(x) : true) &&
    ((type !== 'table' && aggregate !== 'count') || y !== undefined ? column(y) : true) &&
    (aggregate === 'ratio' ? type !== 'table' && column(denominator) : denominator === undefined) &&
    (aggregate === undefined || (typeof aggregate === 'string' && AGGREGATES.has(aggregate))) &&
    (format === undefined || (typeof format === 'string' && FORMATS.has(format))) &&
    optionalText(reading)
  )
}

export function checkReport(data: unknown): Check<PortableReport> {
  if (!record(data)) return { error: 'The file must contain one JSON object.' }
  if (data.version !== 1) return { error: 'This viewer supports EtchBI Report version 1.' }
  if (Object.keys(data).some((key) => !REPORT_KEYS.has(key))) {
    return { error: 'The file contains fields outside the EtchBI Report format.' }
  }
  const { title, as_of, source, summary, grain, definitions, columns, rows, views } = data
  if (
    typeof title !== 'string' ||
    !title.trim() ||
    title.length > 240 ||
    !validText(title) ||
    !validDate(as_of) ||
    ![source, summary, grain].every(optionalText)
  ) {
    return {
      error:
        'Provide a title, a real snapshot date in YYYY-MM-DD, and plain text for any source, summary, or grain.',
    }
  }
  if (
    definitions !== undefined &&
    (!record(definitions) ||
      Object.keys(definitions).length > 256 ||
      Object.entries(definitions).some(
        ([key, value]) =>
          !key.trim() ||
          key.length > 128 ||
          !validText(key) ||
          typeof value !== 'string' ||
          !validText(value),
      ))
  ) {
    return { error: 'Use up to 256 definitions with short names and plain text values.' }
  }
  if (!Array.isArray(columns) || !columns.length || columns.length > REPORT_LIMITS.columns) {
    return { error: 'Provide between 1 and 128 columns.' }
  }
  const columnNames = new Set(columns)
  if (
    columns.some((name) => typeof name !== 'string' || !COLUMN_NAME.test(name)) ||
    columnNames.size !== columns.length
  ) {
    return {
      error:
        'Column names must be distinct, start with a lowercase letter, and use lowercase letters, digits, or underscores. Use at most 55 characters.',
    }
  }
  if (
    !Array.isArray(rows) ||
    rows.length > REPORT_LIMITS.rows ||
    rows.length * columns.length > REPORT_LIMITS.cells
  ) {
    return { error: 'Provide a rows array with at most 50,000 rows and 500,000 cells.' }
  }
  if (
    rows.some(
      (row) => !Array.isArray(row) || row.length !== columns.length || !row.every(validCell),
    )
  ) {
    return {
      error:
        'Match every row to the columns. Use text up to 32 KiB, safe numbers, booleans or null. Quote long IDs as text.',
    }
  }
  if (!Array.isArray(views) || views.length === 0 || views.length > REPORT_LIMITS.views) {
    return { error: 'Provide between 1 and 12 views.' }
  }
  for (let i = 0; i < views.length; i++) {
    const view = views[i]
    if (!validView(view, columnNames)) {
      return {
        error: `View ${i + 1} needs a supported type, title, format, aggregation, and any required column references.`,
      }
    }
    if (view.aggregate === 'ratio') {
      const measures = [columns.indexOf(view.y), columns.indexOf(view.denominator)]
      if (rows.some(row => measures.some(j => row[j] !== null && typeof row[j] !== 'number'))) {
        return { error: `View ${i + 1} needs numeric columns for both parts of the ratio.` }
      }
    }
  }
  return { value: data as unknown as PortableReport }
}

export function parseReport(
  text: string,
  { pasted = false }: { pasted?: boolean } = {},
): Check<PortableReport> {
  if (
    text.length > REPORT_LIMITS.bytes ||
    new TextEncoder().encode(text).length > REPORT_LIMITS.bytes
  ) {
    return { error: 'The report exceeds 10 MiB. Export a smaller snapshot and try again.' }
  }
  let data: unknown
  try {
    // A chat may copy its entire code block. Never strip a file or edit a cell.
    const block = pasted && /^```(?:json)?[ \t]*\r?\n([\s\S]*)\n```$/i.exec(text.trim())
    data = JSON.parse(block ? block[1] : text)
  } catch {
    return {
      error: 'This report contains invalid JSON. Ask for a complete .etchbi.json download or use Copy code in the chat to keep straight quotes around keys and strings.',
    }
  }
  return checkReport(data)
}

export async function readReport(file: File): Promise<Check<PortableReport>> {
  if (file.size > REPORT_LIMITS.bytes)
    return { error: 'The file exceeds 10 MiB. Export a smaller snapshot and try again.' }
  if (!FILE_TYPE.test(file.name)) return { error: 'Choose a JSON report, CSV, TSV or XLSX file.' }
  try {
    const text = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer())
    return parseReport(text)
  } catch {
    return {
      error: 'The viewer could not read the file. Choose a UTF-8 .etchbi.json file and try again.',
    }
  }
}
