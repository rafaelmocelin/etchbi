import { describe, expect, it } from 'vitest'

import { viewFigures } from '../viewFigures'

const card = {
  widget: 'single_number',
  version: 1,
  eyebrow: 'Metric',
  label: 'Clicks',
  value: '84,698',
  format: 'number',
}

const bars = {
  widget: 'ranked_breakdown',
  version: 1,
  eyebrow: 'Breakdown',
  title: 'Team',
  x_label: 'Clicks',
  value_format: 'number',
}

describe('figures behind a shortened Report value', () => {
  it('keeps the displayed units and the comparison beside its own card', () => {
    expect(viewFigures({
      ...card,
      value_key: 'clicks',
      comparison: { direction: 'down', delta: '-11%', label: 'July', baseline: 95171, baseline_key: 'july' },
      cards: [
        { label: 'Revenue', value: '14562.16', value_key: 'revenue', format: 'currency' },
        { label: 'Rate', value: '3.13%', value_key: 'rate', format: 'percent' },
      ],
    })).toEqual([
      { label: 'Clicks', value: '84,698' },
      { label: 'Clicks · July', value: '95,171' },
      { label: 'Revenue', value: '$14,562.16' },
      { label: 'Rate', value: '3.13%' },
    ])
  })

  it('never infers an exact count from a suffix or prose', () => {
    for (const value of ['84.7K', 'About 85K', '—', 'No data', '20']) {
      expect(viewFigures({ ...card, value })).toEqual([])
    }
    expect(viewFigures({ ...card, source_values: true, value: '3.13%', format: 'percent' })).toEqual([])
    expect(viewFigures({ ...card, value: null })).toEqual([])
    expect(viewFigures({ widget: 'tabular', rows: [{ private: 'unrelated' }] })).toEqual([])
  })

  it('keeps the two counts behind a rounded rate as one authored label', () => {
    const detail = '3,053 signups · 2,113 FTDs'
    expect(viewFigures({
      ...bars,
      label_key: 'squad', value_key: 's2d', detail_key: 'counts', value_format: 'percent',
      items: [{ label: 'Core Growth', value: 0.6921, detail_text: detail }],
    })).toEqual([{ label: 'Core Growth', value: '69.21%', detail }])
  })

  it('expands a shortened signed numeric detail even when the value fits', () => {
    expect(viewFigures({
      ...bars,
      label_key: 'squad', value_key: 'orders', detail_key: 'change',
      detail_format: 'number', detail_signed: true,
      items: [{ label: 'South', value: 10, detail: 12945 }, { label: 'North', value: 0 }],
    })).toEqual([
      { label: 'South', value: '10', detail: '+12,945' }, { label: 'North', value: '0' },
    ])
  })

  it('keeps ordered bars with missing, zero and compared values', () => {
    expect(viewFigures({
      ...bars,
      source_values: true,
      comparison: { name: 'Prior' },
      items: [
        { label: 'Central', value: 0, baseline: 12345 },
        { label: 'South', value: null },
        { label: 'North', value: 15879 },
      ],
    })).toEqual([
      { label: 'Central', value: '0' },
      { label: 'Central · Prior', value: '12,345' },
      { label: 'South', value: '—' },
      { label: 'North', value: '15,879' },
    ])
  })

  it('names every track in a grouped comparison, including a second small value', () => {
    expect(viewFigures({
      ...bars,
      items: [{ label: 'A', series: [{ name: 'Arrivals', value: 20 }, { name: 'Returns', value: 3 }] }],
    })).toEqual([
      { label: 'A · Arrivals', value: '20' },
      { label: 'A · Returns', value: '3' },
    ])
  })
})
