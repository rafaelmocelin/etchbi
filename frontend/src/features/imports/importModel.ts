import type { ModelSetup } from '@/components/ModelSetupHint'
import { categoryLabel } from '@/lib/categoryLabel'
import { routePath } from '@/lib/routePolicy'

export const FILE_ACCEPT = '.csv,.tsv,.xlsx,.pdf,.etchbi.json'
export const MAX_FILE_BYTES = 10 * 1024 * 1024

export type ImportMode = 'ready' | 'configure'
export type ImportFormat = 'csv' | 'tsv' | 'xlsx' | 'pdf' | 'etchbi'
export type ImportCell = string | boolean | number | null

export interface FileSource {
  parser_version?: number | null
  format: string
  name: string
  imported_at: string
  as_of: string | null
  row_count: number
  selection_label: string | null
  digest: string
}

export interface PortableReport {
  title: string
  as_of: string
  source?: string | null
  grain?: string | null
  summary?: string | null
  definitions: Record<string, string>
  views: { title: string; type: string }[]
}

export interface ImportColumn {
  name: string
  source_name?: string | null
  data_type: string
}

export interface ImportPreview {
  model_setup?: ModelSetup
  digest: string
  format: ImportFormat
  options: string[]
  selection: number
  columns: ImportColumn[]
  rows: ImportCell[][]
  row_count: number
  warnings: string[]
  report: PortableReport | null
}

export interface ImportResult {
  dataset_id: string
  report_id: string | null
  configurator_state: 'ready' | 'pending'
  refresh_queued: number
}

export const REPORT_AGGREGATES = [
  { value: '', label: 'Dataset only' },
  { value: 'count', label: 'Report · Count rows' },
  { value: 'sum', label: 'Report · Sum' },
  { value: 'avg', label: 'Report · Average' },
  { value: 'ratio', label: 'Report · Rate' },
  { value: 'min', label: 'Report · Minimum' },
  { value: 'max', label: 'Report · Maximum' },
] as const

type Aggregate = Exclude<(typeof REPORT_AGGREGATES)[number]['value'], ''>

export interface QuickReport {
  aggregate: Aggregate
  x?: string
  y?: string
  denominator?: string
}

export function quickReportChoice(aggregate: string, x: string, y: string, denominator = ''): QuickReport | null {
  const option = REPORT_AGGREGATES.find((entry) => entry.value === aggregate)
  if (!option || option.value === '' || (option.value !== 'count' && !y)) return null

  const report: QuickReport = { aggregate: option.value }
  if (x) report.x = x
  if (option.value !== 'count') report.y = y
  if (option.value === 'ratio') {
    if (!denominator || y === denominator || x === denominator || x === y) return null
    report.denominator = denominator
  }
  return report
}

export function numericColumns(columns: ImportColumn[]): ImportColumn[] {
  return columns.filter(({ data_type }) =>
    /^(?:smallint|integer|bigint|int[248]?|numeric|decimal|real|double(?: precision)?|float[48]?)(?:\(|$)/i
      .test(data_type),
  )
}

export function importRouteSelection(search: string): { replaceId: string | null } | null {
  const params = new URLSearchParams(search)
  return params.get('source') === 'file' ? { replaceId: params.get('replace') || null } : null
}

export function fileImportPath(replaceId?: string): string {
  const params = new URLSearchParams({ source: 'file' })
  if (replaceId) params.set('replace', replaceId)
  return `${routePath('datasetNew')}?${params}`
}

export function importDestination(result: ImportResult): string {
  const datasetId = result.dataset_id
  if (result.report_id) {
    return routePath('dashboardDetail', { datasetId, dashboardId: result.report_id }) + '?view=draft'
  }
  return routePath(result.configurator_state === 'pending' ? 'datasetConfigure' : 'datasetSettings', {
    datasetId,
  })
}

export function validateImportFile(file: Pick<File, 'name' | 'size'>): string | null {
  if (!FILE_ACCEPT.split(',').some((extension) => file.name.toLowerCase().endsWith(extension))) {
    return 'Choose a CSV, TSV, XLSX, PDF or .etchbi.json file.'
  }
  if (file.size > MAX_FILE_BYTES) return 'Choose a file of 10 MiB or less.'
  if (file.size === 0) return 'This file is empty. Choose a file with data.'
  return null
}

export function defaultDatasetName(fileName: string, report: PortableReport | null): string {
  return report?.title.trim() || fileName.replace(/\.(?:etchbi\.json|csv|tsv|xlsx|pdf)$/i, '').trim()
}

export function selectionLabel(fileName: string): string {
  return fileName.toLowerCase().endsWith('.xlsx') ? 'Worksheet' : 'Table'
}

export function formatImportName(format: string): string {
  return format === 'etchbi' ? '.etchbi.json' : format.toUpperCase()
}

export function snapshotRowCount(count: number): string {
  return `${count.toLocaleString()} ${count === 1 ? 'row' : 'rows'}`
}

export function formatImportedAt(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(date)
}

export function previewCellText(value: ImportCell): string {
  return categoryLabel(value === null ? null : String(value))
}

export interface SourceSelection {
  file: File
  selection: number | string
}

export function previewSelection(fileName: string, previous?: FileSource, explicit?: number): number | string {
  if (explicit !== undefined) return explicit
  if (!previous) return 0
  const { format } = previous
  if ((format === 'xlsx' || format === 'pdf') && fileName.toLowerCase().endsWith(`.${format}`)) {
    return previous.selection_label ?? 0
  }
  return 0
}

export function reportChoices(columns: ImportColumn[], aggregate: string, measure: string, denominator = '') {
  const measures = numericColumns(columns)
  const needsMeasure = aggregate !== '' && aggregate !== 'count'
  const rate = aggregate === 'ratio'
  const option = ({ source_name, name }: ImportColumn) => ({
    label: source_name ? `${source_name} (${name})` : name, value: name,
  })
  return {
    aggregateOptions: REPORT_AGGREGATES.filter(({ value }) =>
      value === '' || value === 'count' || measures.length >= (value === 'ratio' ? 2 : 1),
    ),
    needsMeasure,
    rate,
    measureOptions: measures.map(option),
    denominatorOptions: measures.filter(column => column.name !== measure).map(option),
    groupOptions: [
      { value: '', label: 'No grouping' },
      ...columns.filter(({ name }) =>
        (!needsMeasure || name !== measure) && (!rate || name !== denominator),
      ).map(option),
    ],
  }
}

export function fileOverview(file: FileSource): string {
  return [
    formatImportName(file.format),
    file.selection_label,
    snapshotRowCount(file.row_count),
    file.as_of ? `As of ${file.as_of}` : null,
    `Imported ${formatImportedAt(file.imported_at)}`,
  ].filter(Boolean).join(' · ')
}

export function previewSummary(preview: ImportPreview): string {
  const count = preview.columns.length
  return [
    snapshotRowCount(preview.row_count),
    `${count} ${count === 1 ? 'column' : 'columns'}`,
    preview.row_count > preview.rows.length ? `First ${preview.rows.length} rows shown` : null,
  ].filter(Boolean).join(' · ')
}

export function importError(error: unknown): string {
  return error instanceof Error && error.message && !(error instanceof TypeError)
    ? error.message
    : 'EtchBI could not reach the server. Check the connection and try again.'
}
