import { describe, expect, it } from 'vitest'
import example from '../../../../shared/portable-report/example.etchbi.json'
import gaps from '../../../../shared/portable-report/gaps.etchbi.json'
import precision from '../../../../shared/portable-report/precision.etchbi.json'
import rates from '../../../../shared/portable-report/rates.etchbi.json'
import { checkReport, parseReport, readReport, REPORT_LIMITS } from '../report'
import type { View } from '../report'
import { cellLabel, filterRows, measureData, measureLabel, snapshotLabel } from '../viewData'

const small = {
  version: 1,
  title: 'Snapshot',
  as_of: '2024-02-29',
  columns: ['day', 'site', 'clicks'],
  rows: [],
  views: [{ title: 'Details', type: 'table' }],
}

describe('Portable Report file', () => {
  it('recalculates rates from totals for each category and selection', () => {
    const { value } = checkReport(rates)
    expect(value).toBeDefined()
    const { columns, rows, views } = value!
    const rate = (selected: typeof rows) => measureData(selected, columns, views[0]).points?.[0].y
    expect(rate(rows)).toBe(0.1)
    expect(rate(filterRows(rows, columns, { kind: 'value', column: 'site', value: 'Small' }))).toBe(0.5)
    expect(rate([])).toBeNull()
    expect(rate([['A', 0, 5]])).toBe(0)
    expect(rate([['A', 1, null], ['B', null, 2]])).toBe(0.5)
    expect(rate([['A', 1, 0.1], ['A', 2, 0.2], ['B', 0, -0.3]])).toBeNull()
    expect(rate([['A', 1e-112, 1e-110]])).toBe(0.01)
    expect(measureData(rows, columns, views[1]).points).toEqual([
      { x: 'Small', y: 0.5 }, { x: 'Large', y: 9 / 98 },
      { x: 'Closed', y: null }, { x: 'Unknown', y: null },
    ])
  })

  it.each([
    { denominator: undefined }, { denominator: 'missing' }, { denominator: 'site' }, { y: 'site' },
    { aggregate: 'sum' }, { type: 'table' },
  ])('rejects invalid rate bindings %o', change => {
    expect(checkReport({ ...rates, views: [{ ...rates.views[0], ...change }] }).error).toBeDefined()
  })

  it('distinguishes zero, a missing group and a missing measure in the shared example', () => {
    const { value } = checkReport(gaps)
    expect(value).toBeDefined()
    const { columns, rows, views } = value!
    expect(measureData(rows, columns, views[1]).points).toEqual([
      { x: null, y: 4 }, { x: 'South', y: 0 }, { x: 'North', y: null },
    ])
    expect(measureData(rows, columns, views[2]).points?.map(({ y }) => y)).toEqual([0, null, 4])
  })

  it('labels and selects padded, missing and blank categories separately', () => {
    const sites = [null, '', 'A ', 'A', 'Missing', 'Empty text', '"quoted"']
    expect(sites.map(cellLabel)).toEqual([
      'Missing', 'Empty text', '"A "', 'A', '"Missing"', '"Empty text"', JSON.stringify('"quoted"'),
    ])
    const rows = sites.map((site, i) => [site, i])
    for (const [index, value] of sites.entries()) {
      expect(filterRows(rows, ['site', 'n'], { kind: 'value', column: 'site', value })).toEqual([rows[index]])
    }
  })

  it('loads the bundled example and preserves supplied readings and source text', () => {
    const reading = 'Line one  \n<script>alert("test")</script>'
    const input = {
      ...example,
      source: 'https://example.invalid',
      views: [{ ...example.views[0], reading }],
      definitions: JSON.parse('{"__proto__":"A plain definition"}'),
    }
    expect(parseReport(JSON.stringify(input))).toEqual({ value: input })
    expect(checkReport(example).value?.rows).toHaveLength(56)
  })

  it('explains copied chat punctuation and keeps valid curly quotes in the data', () => {
    const data = { ...example, title: 'Shop “West”' }
    const raw = JSON.stringify(data)
    expect(parseReport(raw)).toEqual({ value: data })
    const broken = parseReport(raw.replace('"title"', '“title”'))
    expect(broken.error).toMatch(/straight quotes/)
    expect(broken.error).not.toContain(data.title)
  })

  it('accepts a single copied JSON block only in the paste field', () => {
    const data = { ...example, summary: 'Keep ``` and “quoted” words exactly' }
    const raw = JSON.stringify(data)
    const block = ['```json', raw, '```'].join('\r\n')
    expect(parseReport(block).error).toMatch(/invalid JSON/)
    for (const text of [raw, block, '  ' + block.replace('json', '') + '\n']) {
      expect(parseReport(text, { pasted: true })).toEqual({ value: data })
    }
    for (const text of ['Note ' + block, block + block, block + ' extra', block.replace('json', 'ts')]) {
      expect(parseReport(text, { pasted: true }).error).toMatch(/invalid JSON/)
    }
  })

  it('returns contained errors without reporting JSON text or filenames', async () => {
    const secret = 'file-content-that-must-stay-private'
    const invalid = parseReport(`{ "${secret}`)
    expect(invalid.error).toMatch(/invalid JSON/)
    expect(invalid.error).not.toContain(secret)
    const file = new File([''], `${secret}.etchbi.json`)
    Object.defineProperty(file, 'size', { value: REPORT_LIMITS.bytes + 1 })
    expect(await readReport(file)).toEqual({
      error: 'The file exceeds 10 MiB. Export a smaller snapshot and try again.',
    })
  })

  it.each([
    { version: 2 },
    { title: '   ' },
    { summary: '\u0000' },
    { rows: [['day', 'site', Number.MAX_SAFE_INTEGER + 1]] },
    { rows: [['day', 'site', 'x'.repeat(32769)]] },
    { columns: [] },
    { sql: 'unrecognized' },
    { as_of: '2025-02-29' },
    { as_of: '2026-04-31' },
    { columns: ['day', 'A'] },
    { columns: ['day', 'day'] },
    { columns: ['a'.repeat(56)] },
    { columns: Array.from({ length: 129 }, (_, index) => `col_${index}`) },
    { rows: [[1, 2, 3, 4]] },
    { rows: [[1, 2, Infinity]] },
    { rows: [[1, 2, {}]] },
    { definitions: { day: 4 } },
    { views: [] },
    { views: Array(13).fill(small.views[0]) },
    { views: [{ title: 'No x', type: 'line', y: 'clicks' }] },
    { views: [{ title: 'No y', type: 'bar', x: 'site' }] },
    { views: [{ title: 'Unknown column', type: 'number', y: 'visits' }] },
    { views: [{ title: 'Unknown aggregate', type: 'number', y: 'clicks', aggregate: 'median' }] },
  ])('rejects invalid format variations %#', (change) => {
    expect(checkReport({ ...small, ...change }).error).toBeTruthy()
  })

  it('accepts exact row and cell limits and rejects the next row or cell budget', () => {
    const columns = Array.from({ length: 10 }, (_, index) => `c${index}`)
    const rows = Array(REPORT_LIMITS.rows).fill(columns.map(() => null))
    expect(checkReport({ ...small, columns, rows }).error).toBeUndefined()
    expect(checkReport({ ...small, columns, rows: [...rows, rows[0]] }).error).toMatch(/50,000/)
    expect(checkReport({ ...small, columns: [...columns, 'extra'], rows }).error).toMatch(/500,000/)
  })
})

describe('Portable Report view data', () => {
  const columns = ['day', 'site', 'clicks']
  const rows = [
    ['2026-03-02', 'B', 9],
    ['2026-03-01', 'A', 7],
    ['2026-03-02', 'A', 2],
    ['2026-03-01', 'C', null],
  ]
  const number: View = { title: 'Clicks', type: 'number', y: 'clicks' }

  it.each([
    ['sum', 18],
    ['avg', 6],
    ['min', 2],
    ['max', 9],
    ['count', 4],
  ] as const)('computes %s of matching rows', (aggregate, expected) => {
    expect(measureData(rows, columns, { ...number, aggregate }).points).toEqual([
      { x: null, y: expected },
    ])
  })

  it('retains missing groups, groups and sorts chronological data, and breaks rank ties by x', () => {
    expect(measureData(rows, columns, { ...number, type: 'bar', x: 'site' }).points).toEqual([
      { x: 'A', y: 9 },
      { x: 'B', y: 9 },
      { x: 'C', y: null },
    ])
    expect(measureData(rows, columns, { ...number, type: 'line', x: 'day' }).points).toEqual([
      { x: '2026-03-01', y: 7 },
      { x: '2026-03-02', y: 11 },
    ])
    const times = [
      ['2026-03-01T11:00:00+02:00', null, 6],
      ['2026-03-01T10:00:00Z', null, 3],
    ]
    expect(
      measureData(times, columns, { ...number, type: 'line', x: 'day' }).points?.map(({ y }) => y),
    ).toEqual([6, 3])
  })

  it('preserves row order, distinguishes types and counts rows even when a measure is missing', () => {
    expect(filterRows(rows, columns, { kind: 'search', query: 'a', column: 'site' })).toEqual([
      rows[1],
      rows[2],
    ])
    const mixed = [[1], ['1'], [null], [true]]
    const result = filterRows(mixed, ['value'], { kind: 'value', value: '1', column: 'value' })
    expect(result).toEqual([['1']])
    expect(
      measureData(mixed, ['value'], { title: 'Count', type: 'number', aggregate: 'count' }).points,
    ).toEqual([{ x: null, y: 4 }])
    expect(measureData(mixed, ['value'], { ...number, y: 'value' }).error).toMatch(/numeric cells/)
  })

  it('matches exact SQL sums after large and fractional offsets', () => {
    const report = checkReport(precision).value!
    const values = report.views.map(view =>
      measureData(report.rows, report.columns, view).points?.[0].y,
    )
    expect(values).toEqual([2, 0])
    const average: View = { ...report.views[0], aggregate: 'avg' }
    expect(measureData(report.rows, report.columns, average).points?.[0].y).toBe(2 / 3)
  })

  it('handles extreme finite values and empty aggregations', () => {
    expect(measureData([], columns, number).points).toEqual([{ x: null, y: null }])
    const values = [[1e308], [1e308], [-1e308]]
    expect(measureData(values, ['clicks'], number).points).toEqual([{ x: null, y: 1e308 }])
    expect(
      measureData(values, ['clicks'], { ...number, aggregate: 'avg' }).points?.[0].y,
    ).toBeCloseTo(1e308 / 3)
    expect(measureData(values.slice(0, 2), ['clicks'], number).error).toMatch(/numeric range/)
    expect([
      measureLabel(23_488),
      measureLabel(25.01, 'currency'),
      measureLabel(0.023, 'percent'),
    ]).toEqual(['23,488', '$25.01', '2.3%'])
    expect(measureLabel(1e-200)).toBe('1E-200')
  })

  it('describes the age of a fixed snapshot using local calendar days', () => {
    const now = new Date(2026, 11, 2, 23)
    expect(snapshotLabel('2026-12-01', now)).toBe('1 day old')
    expect(snapshotLabel('2026-12-02', now)).toBe('Dated today')
    expect(snapshotLabel('2026-12-03', now)).toBe('Future-dated snapshot')
  })
})
