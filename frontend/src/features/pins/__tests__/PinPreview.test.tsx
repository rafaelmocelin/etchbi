import { render, screen, within } from '@testing-library/react'

import { PinPreview } from '@/features/pins/PinPreview'
import type { Pin } from '@/features/pins/api'

function pin(overrides: Partial<Pin> & { id: string }): Pin {
  const { id, ...rest } = overrides
  return {
    id,
    workspace_id: 'ws-1',
    dataset_id: 'ds-1',
    conversation_id: null,
    turn_id: null,
    title: overrides.title ?? `Pin ${id}`,
    original_question: overrides.original_question ?? 'Period total?',
    sql: 'SELECT 1',
    widget_spec: overrides.widget_spec ?? { widget: 'single_number', version: 1 },
    prose: null,
    widget_catalog_version: 'v1',
    skill_version: 'v1',
    time_reference_mode: 'as_written',
    last_refreshed_at: '2026-08-16T12:00:00Z',
    last_refresh_started_at: '2026-08-16T12:00:00Z',
    last_result_rows: overrides.last_result_rows ?? null,
    last_refresh_error: null,
    refresh_paused: false,
    soft_deleted_at: null,
    created_at: '2026-08-01T00:00:00Z',
    created_by: null,
    dashboard_count: 0,
    ...rest,
  }
}

describe('PinPreview', () => {
  it('exposes the number and its comparison as labelled accessible data', () => {
    render(
      <PinPreview pin={pin({
        id: 'pilot',
        title: 'Revenue',
        last_result_rows: [{ revenue: 4_780_000, prior_revenue: 3_656_800 }],
        widget_spec: {
          widget: 'single_number', version: 1, eyebrow: 'Revenue', label: 'Revenue',
          value: '$4.78M', value_key: 'revenue', format: 'currency',
          comparison: { direction: 'up', delta: '+$1.12M (+30.7%)', label: 'July', baseline_key: 'prior_revenue', baseline: 3_656_800 },
        },
      })} />,
    )

    const data = screen.getByRole('group', { name: 'Revenue result preview' })
    expect(data).toHaveTextContent('$4.78M')
    expect(data).toHaveTextContent('+$1.12M (+30.7%)')
    expect(data).toHaveTextContent('July')
    expect(data).toHaveTextContent('$3.66M')
  })

  it('exposes the unavailable state when no widget preview exists', () => {
    render(<PinPreview pin={pin({ id: 'no-preview', widget_spec: {}, last_result_rows: [{ value: 5 }] })} />)
    expect(screen.getByRole('group', { name: 'Pin no-preview result preview' })).toHaveTextContent('No preview available')
    expect(screen.getByText('No preview available')).toBeInTheDocument()
  })

  it('keeps legacy preview Markdown links readable without adding hidden tab stops', () => {
    render(<PinPreview pin={pin({
      id: 'legacy-prose',
      widget_spec: { widget: 'prose', version: 1, markdown: 'See [the source](https://example.com).' },
    })} />)
    const data = screen.getByRole('group', { name: 'Pin legacy-prose result preview' })
    expect(data).toHaveTextContent('the source')
    expect(data.querySelector('a')).not.toBeInTheDocument()
  })

  it('reads the same percentage as the generated bar and table', () => {
    render(<PinPreview pin={pin({
      id: 'late', title: 'Late by station',
      widget_spec: {
        widget: 'ranked_breakdown', version: 1, eyebrow: 'Weekend', title: 'Late by station',
        x_label: 'Station', value_format: 'percent', value_key: 'late_rate', label_key: 'station',
        source_values: true,
        items: [{ label: 'Cedar', value: 12 / 222 }, { label: 'River', value: 10 / 292 }],
      },
    })} />)
    const data = screen.getByRole('group', { name: 'Late by station result preview' })
    expect(data).toHaveTextContent('Cedar: 5.41%')
    expect(data).toHaveTextContent('River: 3.42%')
  })

  it('exposes ordered breakdown measures, comparison values, and widget notes', () => {
    render(<PinPreview pin={pin({
      id: 'breakdown', title: 'Revenue by region',
      widget_spec: {
        widget: 'ranked_breakdown', version: 1, eyebrow: 'Revenue', title: 'Revenue by region',
        x_label: 'Region', value_format: 'currency', value_key: 'revenue', label_key: 'region',
        note: 'Current revenue by region.', comparison: { name: 'July', baseline_key: 'prior' },
        items: [
          { label: 'North', value: 1200, baseline: 1000 },
          { label: 'South', value: 900, baseline: 800 },
        ],
      },
    })} />)

    const data = screen.getByRole('group', { name: 'Revenue by region result preview' })
    expect(data).toHaveTextContent('Current revenue by region.')
    expect(data).toHaveTextContent('North: $1.2K; July $1K')
    expect(data).toHaveTextContent('South: $900; July $800')
    expect(data.querySelector('ul')?.textContent?.indexOf('North')).toBeLessThan(data.querySelector('ul')?.textContent?.indexOf('South') ?? -1)
  })

  it('labels per-series trend samples, comparison periods, and missing points', () => {
    const current = Array.from({ length: 13 }, (_, index) => ({
      x: `2026-07-${String(index + 1).padStart(2, '0')}`,
      y: index === 2 ? null : index * 100,
    }))
    render(<PinPreview pin={pin({
      id: 'trend', title: 'Daily revenue',
      widget_spec: {
        widget: 'time_trend', version: 1, eyebrow: 'Revenue', title: 'Daily revenue',
        x_label: 'Date', y_label: 'Revenue', y_format: 'currency', x_key: 'date',
        series: [
          { name: 'Current', value_key: 'revenue', points: current },
          { name: 'Previous', value_key: 'prior', points: current.map((point) => ({ ...point, y: point.y == null ? null : point.y + 50 })) },
        ],
      },
    })} />)

    const data = screen.getByRole('group', { name: 'Daily revenue result preview' })
    expect(data).toHaveTextContent('Current')
    expect(data).toHaveTextContent('Previous')
    expect(data).toHaveTextContent('Showing 12 of 13 points.')
    expect(data).toHaveTextContent('No value')
    expect(data.querySelectorAll('ul')).toHaveLength(2)
    expect(data).not.toHaveTextContent('Jul 13, 2026: $1,200')
  })

  it('exposes comparison trend points as their own labelled series', () => {
    render(<PinPreview pin={pin({
      id: 'trend-comparison',
      widget_spec: {
        widget: 'time_trend', version: 1, eyebrow: 'Revenue', title: 'Daily revenue',
        x_label: 'Date', y_label: 'Revenue', y_format: 'currency', x_key: 'date',
        series: { name: 'Current', value_key: 'revenue', points: [{ x: '2026-07-01', y: 1200 }] },
        comparison: { name: 'July last year', baseline_key: 'prior', points: [{ x: '2025-07-01', y: 1000 }] },
      },
    })} />)

    const data = screen.getByRole('group', { name: 'Pin trend-comparison result preview' })
    expect(data).toHaveTextContent('Current')
    expect(data).toHaveTextContent('July last year')
    expect(data).toHaveTextContent('Jul 1, 2026: $1,200')
    expect(data).toHaveTextContent('Jul 1, 2025: $1,000')
  })

  it('includes the headline and every strip measure with its own comparison', () => {
    render(<PinPreview pin={pin({
      id: 'strip', title: 'Revenue and orders',
      widget_spec: {
        widget: 'single_number', version: 1, eyebrow: 'Summary', label: 'Revenue', value: '$4.78M',
        value_key: 'revenue', format: 'currency',
        comparison: { direction: 'up', delta: '+$1.12M', label: 'July', baseline_key: 'prior', baseline: 3_656_800 },
        cards: [{
          label: 'Orders', value: '12,004', value_key: 'orders', format: 'number',
          comparison: { direction: 'up', delta: '+1,000', label: 'vs July', baseline_key: 'prior_orders', baseline: 11_004 },
        }],
      },
    })} />)
    const data = screen.getByRole('group', { name: 'Revenue and orders result preview' })
    expect(data).toHaveTextContent('Revenue: $4.78M')
    expect(data).toHaveTextContent('Orders: 12K')
    expect(data).toHaveTextContent('vs July $3.66M')
    expect(data).toHaveTextContent('vs July 11K')
    expect(data).not.toHaveTextContent('vs vs July')
  })

  it('does not present stale widget values after an empty refresh, while null rows keep the initial preview', () => {
    const stale = pin({
      id: 'empty-refresh', last_result_rows: [],
      widget_spec: { widget: 'single_number', version: 1, eyebrow: 'Revenue', label: 'Revenue', value: '$4.78M', value_key: 'revenue', format: 'currency' },
    })
    const { rerender } = render(<PinPreview pin={stale} />)
    const data = screen.getByRole('group', { name: 'Pin empty-refresh result preview' })
    expect(data).toHaveTextContent('No rows in this window.')
    expect(data).not.toHaveTextContent('$4.78M')
    expect(screen.getByText('No rows in this window')).toBeInTheDocument()

    rerender(<PinPreview pin={{ ...stale, last_result_rows: null }} />)
    expect(screen.getByRole('group', { name: 'Pin empty-refresh result preview' })).toHaveTextContent('$4.78M')
  })

  it('formats refresh-stringified measure cells on a 1-row table pin', () => {
    // Period-total TABLE · 1 row: agent typed the measure columns as
    // string, and refresh writes str(value). PinPreview renders the real
    // widget, so those cells must not reach the reader as 128303.
    render(
      <PinPreview
        pin={pin({
          id: 'period-total',
          title: 'Period-total',
          last_result_rows: [{ clicks: '128303', ftds: '1327' }],
          widget_spec: {
            widget: 'tabular',
            version: 1,
            eyebrow: 'Period total',
            title: 'Period-total',
            columns: [
              { key: 'clicks', label: 'Clicks', type: 'string' },
              { key: 'ftds', label: 'FTDs', type: 'string' },
            ],
            rows: [{ clicks: '128303', ftds: '1327' }],
          },
        })}
      />,
    )

    // Preview is aria-hidden; getByText reads the DOM, so the painted cells
    // are still assertable.
    expect(screen.getAllByText('128,303')).toHaveLength(2)
    expect(screen.getAllByText('1,327')).toHaveLength(2)
    expect(screen.queryByText('128303')).not.toBeInTheDocument()
    expect(screen.queryByText('1327')).not.toBeInTheDocument()
    const accessibleTable = screen.getByRole('table')
    expect(within(accessibleTable).getByRole('columnheader', { name: 'Clicks' })).toBeInTheDocument()
    expect(within(accessibleTable).getByRole('cell', { name: '128,303' })).toBeInTheDocument()
  })

  it('preserves a share column declared currency format while its bar uses share_max', () => {
    render(<PinPreview pin={pin({
      id: 'share-currency',
      last_result_rows: [{ revenue: 1200 }],
      widget_spec: {
        widget: 'tabular', version: 1, eyebrow: 'Revenue', title: 'Revenue share',
        columns: [{ key: 'revenue', label: 'Revenue', type: 'number', kind: 'share', format: 'currency', share_max: 2000 }],
        rows: [{ revenue: 1200 }],
      },
    })} />)

    const data = screen.getByRole('group', { name: 'Pin share-currency result preview' })
    expect(within(within(data).getByRole('table')).getByRole('cell', { name: '$1,200' })).toBeInTheDocument()
    expect(data).not.toHaveTextContent('120,000%')
  })

  it('uses the visible ranked-breakdown signed detail formatting rules', () => {
    render(<PinPreview pin={pin({
      id: 'ranked-detail-format',
      widget_spec: {
        widget: 'ranked_breakdown', version: 1, eyebrow: 'Change', title: 'Change by group',
        x_label: 'Group', value_format: 'number', value_key: 'value', label_key: 'group', detail_key: 'change',
        detail_format: 'points', detail_signed: true,
        items: [{ label: 'A', value: 10, detail: 0.078 }],
      },
    })} />)

    const data = screen.getByRole('group', { name: 'Pin ranked-detail-format result preview' })
    expect(data).toHaveTextContent('A: 10; detail +7.8 pts')
    expect(data).not.toHaveTextContent('++7.8 pts')

    const inferredSigns = pin({
      id: 'ranked-inferred-signs',
      widget_spec: {
        widget: 'ranked_breakdown', version: 1, eyebrow: 'Change', title: 'Change by group',
        x_label: 'Group', value_format: 'number', value_key: 'value', label_key: 'group', detail_key: 'change',
        detail_format: 'percent',
        items: [
          { label: 'Positive', value: 10, detail: 0.229 },
          { label: 'Negative', value: 8, detail: -0.08 },
        ],
      },
    })
    const { unmount } = render(<PinPreview pin={inferredSigns} />)
    const inferredData = screen.getByRole('group', { name: 'Pin ranked-inferred-signs result preview' })
    expect(inferredData).toHaveTextContent('Positive: 10; detail +22.9%')
    expect(inferredData).toHaveTextContent('Negative: 8; detail -8.0%')
    unmount()
  })

  it('exposes pivot column units and semantic subtotal and total rows', () => {
    render(<PinPreview pin={pin({
      id: 'pivot-preview',
      widget_spec: {
        widget: 'pivot_table', version: 1, eyebrow: 'Revenue', title: 'Revenue by region',
        group_label: 'Region', group_key: 'region',
        columns: [{ key: 'revenue', label: 'Revenue', format: 'currency' }],
        rows: [
          { row_role: 'detail', group: 'North', cells: { revenue: 1200 } },
          { row_role: 'subtotal', group: 'All regions', cells: { revenue: 1200 } },
          { row_role: 'total', cells: { revenue: 1200 } },
        ],
      },
    })} />)

    const table = within(screen.getByRole('group', { name: 'Pin pivot-preview result preview' })).getByRole('table')
    expect(within(table).getByRole('row', { name: 'North $1,200' })).toBeInTheDocument()
    expect(within(table).getByRole('row', { name: 'All regions subtotal $1,200' })).toBeInTheDocument()
    expect(within(table).getByRole('row', { name: 'Grand total $1,200' })).toBeInTheDocument()
  })

  it('degrades an invalid widget to accessible result data without hidden bookkeeping fields', () => {
    render(<PinPreview pin={pin({
      id: 'invalid-fallback',
      widget_spec: {
        widget: 'tabular', version: 1, eyebrow: 'Report', title: 'Fallback report',
        columns: [
          { key: 'revenue', label: 'Revenue', type: 'number', format: 'currency' },
          { key: 'internal_id', label: 'Internal id', type: 'string', hidden: true },
        ],
        rows: [{ revenue: 1200, internal_id: 'secret-42', row_role: 'detail' }],
        invalid_legacy_field: true,
      },
    })} />)

    const data = screen.getByRole('group', { name: 'Pin invalid-fallback result preview' })
    const table = within(data).getByRole('table')
    expect(within(table).getByRole('columnheader', { name: 'Revenue' })).toBeInTheDocument()
    expect(within(table).getByRole('cell', { name: '$1,200' })).toBeInTheDocument()
    expect(within(table).queryByRole('columnheader', { name: 'Internal id' })).not.toBeInTheDocument()
    expect(data).not.toHaveTextContent('secret-42')
  })
})
