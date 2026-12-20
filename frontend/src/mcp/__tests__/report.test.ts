import { describe, expect, it } from 'vitest'
import { readReport } from '../report'

const id = '257ac7bf-e26e-46e1-a306-542e3d0d2f9c'
const dataset_id = '702a77ce-1386-4898-a05e-d828466022b3'
const path = `/datasets/${dataset_id}/reports/${id}?view=published`
const report = { kind: 'report', id, dataset_id, visuals: [] }
const chart = {
  title: 'Units by depot',
  status: 'current',
  rows: [
    { depot: '0001', units: '1800' },
    { depot: '0002', units: '900' },
  ],
  row_count: 2,
  rows_truncated: false,
  widget_spec: {
    widget: 'ranked_breakdown',
    value_format: 'number',
    label_key: 'depot',
    value_key: 'units',
    items: [{ label: 'Outside the cut', value: 9999 }],
  },
}
const view = (fields: object) => {
  const result = readReport({ ...report, visuals: [{ ...chart, ...fields }] })!
  return result.views[0] ?? result.headlines[0]
}

describe('published Report data from fetch_report', () => {
  it('leaves unrelated and absent results out of the Report', () => {
    for (const input of [null, { ...report, kind: 'pin' }, { ...report, visuals: undefined }])
      expect(readReport(input)).toBeNull()
    expect(readReport(report)?.views).toHaveLength(0)
  })

  it('draws only the delivered rows, in order, using numeric bindings without coercing categories', () => {
    const cut = view({ row_count: 238, rows_truncated: true })
    expect(cut.notice).toContain('2 of 238')
    expect(cut.cells).toEqual([
      ['0001', '1,800'],
      ['0002', '900'],
    ])
    expect(cut.bars?.items).toMatchObject([
      { label: '0001', width: 100, display: '1,800' },
      { label: '0002', width: 50, display: '900' },
    ])
    expect(JSON.stringify(cut)).not.toContain('Outside the cut')
    expect(view({ rows: [], row_count: 1, rows_truncated: true }).notice).toContain('0 of 1')
  })

  it('retains the Report column order when a client sorts the row keys', () => {
    const detail = view({
      widget_spec: {
        widget: 'tabular',
        columns: [
          { key: 'date' },
          { key: 'station' },
          { key: 'retired' },
          { key: 'parcels' },
          { key: 'late' },
          { key: 'station' },
        ],
      },
      rows: [
        { date: '2026-08-01', late: 7, parcels: 112, station: 'Cedar' },
        { date: '2026-08-02', late: 5, note: 'revised', parcels: 110, station: 'Cedar' },
      ],
    })
    expect(detail.columns.map((column) => column.key)).toEqual([
      'date',
      'station',
      'parcels',
      'late',
      'note',
    ])
    expect(detail.cells[0]).toEqual(['2026-08-01', 'Cedar', '112', '7', 'Missing'])
    expect(detail.cells[1]).toEqual(['2026-08-02', 'Cedar', '110', '5', 'revised'])
    const ranked = view({ rows: [{ units: 292, depot: 'River' }], row_count: 1 })
    expect(ranked.cells).toEqual([['River', '292']])
    expect(view({ widget_spec: { columns: [null, {}, { key: 'gone' }] } }).cells).toEqual([
      ['0001', '1800'],
      ['0002', '900'],
    ])
  })

  it('retains sign, percentage units and zero in the bars', () => {
    const signed = view({
      rows: [
        { depot: 'Oak', units: -6 },
        { depot: 'Fir', units: 2 },
      ],
    })
    expect(signed.bars?.zero).toBe(75)
    expect(signed.bars?.items).toMatchObject([
      { left: 0, width: 75 },
      { left: 75, width: 25 },
    ])
    const rates = view({
      widget_spec: { ...chart.widget_spec, value_format: 'percent' },
      rows: [
        { depot: 'Oak', units: '0.0529' },
        { depot: 'Fir', units: 0 },
      ],
    })
    expect(rates.cells).toEqual([
      ['Oak', '5.29%'],
      ['Fir', '0%'],
    ])
    expect(rates.bars?.items[0].width).toBeCloseTo(5.29)
    expect(rates.bars?.items[1].width).toBe(0)
  })

  it('carries the declared units into figures as well as table headers', () => {
    const units = { units: { currency: 'EUR' } }
    const result = view({ units })
    expect(result.bars?.items[0].display).toBe('1,800 EUR')
    expect(result.columns[1].label).toBe('Units (EUR)')
    const number = view({
      units,
      row_count: 1,
      rows: [{ units: '42' }],
      widget_spec: { widget: 'single_number', format: 'currency', value_key: 'units' },
    })
    expect(number.figure).toBe('42 EUR')
  })

  it('keeps unplottable rows and all their columns available in a table', () => {
    const mixed = view({
      rows: [
        { depot: 'A', units: null },
        { depot: 'B', units: '9007199254740993', note: false },
      ],
    })
    expect(mixed.bars).toBeUndefined()
    expect(mixed.cells).toEqual([
      ['A', 'Missing', 'Missing'],
      ['B', '9007199254740993', 'false'],
    ])
    const detail = view({
      widget_spec: {
        widget: 'tabular',
        columns: [{ key: 'amount', label: 'Revenue', type: 'number', format: 'currency' }],
      },
      units: { amount: { currency: 'EUR' }, share: { format: 'percent' } },
      rows: [{ amount: '3000', share: '0.075', note: { days: 2 } }],
    })
    expect(detail.columns[0].label).toBe('Revenue (EUR)')
    expect(detail.cells[0]).toEqual(['3,000', '7.5%', '{"days":2}'])
    expect(view({ widget_spec: null }).cells).toHaveLength(2)
  })

  it.each([
    ['empty', 'No rows'],
    ['failed', 'failed'],
    ['not_refreshed', 'stopped'],
    ['superseded', 'newer publication'],
    ['unavailable', 'no longer available'],
    ['stale', 'no current data'],
  ])('never exposes previous data for a %s visual', (status, explanation) => {
    const result = view({ status })
    expect(result.notice).toContain(explanation)
    expect(result.cells).toHaveLength(0)
    expect(result.bars).toBeUndefined()
    expect(result.figure).toBeUndefined()
  })

  it('preserves successful views when the overall refresh failed or lost a cache race', () => {
    for (const refresh_status of ['failed', 'superseded']) {
      const result = readReport({ ...report, refresh_status, visuals: [chart] })!
      expect(result.notice).toBeTruthy()
      expect(result.views[0].cells[0]).toEqual(['0001', '1,800'])
    }
  })

  it('takes the headline from one current bound row and never sums a partial result', () => {
    const number = {
      status: 'current',
      title: 'Total units',
      rows: [{ units: '2900' }],
      widget_spec: { widget: 'single_number', value: 'fake', value_key: 'units' },
    }
    const data = readReport({ ...report, visuals: [number, chart] })!
    expect(data.headlines[0]?.figure).toBe('2,900')
    expect(data.views[0].title).toBe(chart.title)
    expect(
      readReport({ ...report, visuals: [{ ...number, rows_truncated: true }, chart] })!
        .headlines[0],
    ).toBeUndefined()
    expect(readReport({ ...report, visuals: [chart] })!.headlines[0]).toBeUndefined()
  })
})

describe('Open in EtchBI', () => {
  it.each(['https://etchbi.example', 'http://localhost:5173', 'https://example.org/apps/etchbi'])(
    'preserves the published Report link under %s',
    (base) => {
      const link = base + path
      expect(readReport({ ...report, link })!.link).toBe(link)
    },
  )

  it('never uses a different route, embedded credentials or another result field as a link', () => {
    const valid = 'https://etchbi.example' + path
    for (const link of [
      undefined,
      null,
      path,
      '//' + valid,
      'javascript:alert(1)',
      'data:text/html,' + valid,
      'https://user:pass@etchbi.example' + path,
      'https://@etchbi.example' + path,
      'https://name%40domain@etchbi.example' + path,
      'file://' + path,
      valid.replace(id, dataset_id),
      valid.replace(dataset_id, id),
      valid.replace('published', 'draft'),
      valid + '&tile=other',
      valid + '#other',
      valid + '&token=x',
    ]) {
      const result = readReport({ ...report, link, visuals: [{ ...chart, link: valid }] })!
      expect(result.link).toBeUndefined()
      expect(result.views[0].cells).toHaveLength(2)
    }
  })
})

describe('published trends', () => {
  const spec = {
    widget: 'time_trend',
    x_key: 'day',
    series: { value_key: 'amount', name: 'Sales', points: [{ x: 'old', y: 999 }] },
  }
  const line = (values: unknown[], widget_spec: object = spec) =>
    view({
      widget_spec,
      row_count: values.length,
      rows: values.map((amount, i) => ({ amount, day: 'Day ' + i })),
    })
  it('keeps sparse points aligned to the delivered table and ignores embedded points', () => {
    const result = line(['-10', null, '5', Number.POSITIVE_INFINITY, 10])
    expect(result.line).toMatchObject({
      seriesLabel: 'Sales',
      yMin: -10,
      yMax: 10,
      points: [
        { rowIndex: 0, value: -10 },
        { rowIndex: 2, value: 5 },
        { rowIndex: 4, value: 10 },
      ],
    })
    expect(result.line!.points[0].y).toBeGreaterThan(result.line!.points[2].y)
    expect(result.line!.xLabels.map((t) => t.anchor)).toEqual(['start', 'middle', 'end'])
    expect(result.cells).toHaveLength(5)
  })
  it.each([{ value_key: 'amount' }, { y: ['amount'] }, { series: [{ value_key: 'amount' }] }])(
    'centers flat lines with %j',
    (binding) => {
      const result = line(['0.25', '0.25'], {
        widget: 'time_trend',
        x_key: 'day',
        y_format: 'percent',
        ...binding,
      })
      expect(result.line?.points.map((p) => [p.y, p.display])).toEqual([
        [100, '25%'],
        [100, '25%'],
      ])
      expect(result.line?.yTicks).toHaveLength(1)
    },
  )
  it('retains the table for unplottable and multi-series trends', () => {
    expect(line([null, 'bad', 1]).line).toBeUndefined()
    expect(
      line([1, 2], { ...spec, series: [spec.series, { value_key: 'other' }] }).line,
    ).toBeUndefined()
  })
})

it('promotes up to three KPIs in report order and only colors explicit directions', () => {
  const metric = {
    status: 'current',
    rows: [{ amount: '8', prior: '10' }],
    widget_spec: {
      widget: 'single_number',
      value_key: 'amount',
      comparison: { baseline_key: 'prior', delta: '-2', label: 'vs yesterday' },
    },
  }
  const good = { ...metric, widget_spec: { ...metric.widget_spec, good_direction: 'down' } }
  const result = readReport({ ...report, visuals: [metric, chart, good, metric, metric] })!
  expect(result.headlines).toHaveLength(3)
  expect(result.headlines[0].comparison).toEqual({
    description: '-2 vs yesterday',
    tone: undefined,
  })
  expect(result.headlines[1].comparison?.tone).toBe('positive')
  expect(result.views.map((v) => v.title)).toEqual([chart.title, 'View 5'])
})

it('keeps KPI headlines when previous baseline is zero or missing and suppresses undefined %', () => {
  const zero = view({
    row_count: 1,
    rows: [{ row_count: 3, previous: 0 }],
    widget_spec: {
      widget: 'single_number',
      value_key: 'row_count',
      comparison: { baseline_key: 'previous', delta: '+0.0%', label: 'Previous period' },
    },
  })
  expect(zero.figure).toBe('3')
  expect(zero.comparison?.description).toBe('+3 Previous period')
  expect(zero.comparison?.description).not.toContain('%')

  const missingWithSpec = view({
    row_count: 1,
    rows: [{ row_count: 3, previous: null }],
    widget_spec: {
      widget: 'single_number',
      value_key: 'row_count',
      comparison: { baseline_key: 'previous', delta: '', label: 'Previous period' },
    },
  })
  expect(missingWithSpec.figure).toBe('3')
  expect(missingWithSpec.comparison).toBeUndefined()

  const missingNoSpec = view({
    row_count: 1,
    rows: [{ row_count: 3, previous: null }],
    widget_spec: { widget: 'single_number', value_key: 'row_count' },
  })
  expect(missingNoSpec.figure).toBe('3')
  expect(missingNoSpec.comparison).toBeUndefined()
})
