import { expect, it } from 'vitest'
import { comparison, dateColumns, measureData, periodFor, selectRows } from '../viewData'
import type { Filter } from '../viewData'
import type { View } from '../report'

const report = {
  columns: ['day', 'site', 'region', 'n', 'd'],
  rows: [
    ['2024-02-15', 'A', 'North', 100, 100],
    ['2024-02-16', 'A', 'North', 1, 2],
    ['2024-02-22', 'A', 'North', 1, 8],
    ['2024-02-22', 'A', 'South', 200, 100],
    ['2024-02-23', 'A', 'North', 1, 1],
    ['2024-02-28', 'A', 'North', 2, 9],
    ['2024-02-29', 'B', 'North', 200, 100],
    [null, 'A', 'North', 50, 100],
  ],
}
const filters: Filter[] = [
  { column: 'site', kind: 'value', value: 'A' },
  { column: 'region', kind: 'search', query: 'nor' },
]
const date = dateColumns(report)[0]
const ratio: View = {
  type: 'number',
  title: 'Rate',
  aggregate: 'ratio',
  format: 'percent',
  y: 'n',
  denominator: 'd',
}

it('detects real dates and anchors presets before filtering', () => {
  expect(dateColumns(report)).toEqual([{ column: 'day', latest: '2024-02-29' }])
  expect(dateColumns({ columns: ['a', 'b'], rows: [[null, '2023-02-29']] })).toEqual([])
  expect(['7', '14', '30'].map((days) => periodFor(date, days).start)).toEqual([
    '2024-02-23',
    '2024-02-16',
    '2024-01-31',
  ])
  expect(selectRows(report, [], periodFor(date, 'all')).rows).toEqual(report.rows)
})

it('intersects both filters on both inclusive windows and recomputes weighted rates', () => {
  const { rows, prior } = selectRows(report, filters, periodFor(date, '7'))
  expect(rows).toEqual(report.rows.slice(4, 6))
  expect(prior).toEqual(report.rows.slice(1, 3))
  const rate = measureData(rows, report.columns, ratio).points![0].y
  expect(rate).toBe(0.3)
  expect(comparison(rate, prior, report.columns, ratio)).toMatchObject({
    change: '+10 pp',
    baseline: '20%',
  })
  expect(comparison(rate, [], report.columns, ratio)).toBeNull()
  expect(comparison(rate, [['a', 'A', 'North', 2, 0]], report.columns, ratio)).toBeNull()
  expect(comparison(null, prior, report.columns, ratio)).toBeNull()
})

it('supports custom periods across month boundaries and signed changes', () => {
  const period = { column: 'day', preset: 'custom', start: '2024-02-28', end: '2024-03-03' }
  const { rows, prior } = selectRows(report, filters, period)
  expect(rows).toEqual([report.rows[5]])
  expect(prior).toEqual([report.rows[4]])
  const view: View = { type: 'number', title: 'Total', y: 'n' }
  expect(comparison(2, prior, report.columns, view)?.change).toBe('+1 (+100.0%)')
  expect(comparison(0.75, prior, report.columns, { ...view, format: 'currency' })?.change).toBe(
    '−$0.25 (−25.0%)',
  )
  expect(comparison(2, [[null, null, null, 0]], report.columns, view)?.change).toBe('+2')
})
