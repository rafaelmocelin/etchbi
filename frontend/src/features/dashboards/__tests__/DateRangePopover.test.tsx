import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { authFetch } from '@/lib/auth'

import { fetchTileData } from '@/features/dashboards/api'
import { DateRangePopover } from '@/features/dashboards/components/DateRangePopover'
import { buildPresetDateRange } from '@/features/dashboards/lib/dateRange'
import {
  periodSpecToDateRange,
  periodTileQuery,
} from '@/features/dashboards/lib/reportPeriod'

vi.mock('@/lib/auth', () => ({
  authFetch: vi.fn(),
}))

const PRESET_LABELS = [
  'Today',
  'Last 7 days',
  'Last 30 days',
  'Last 90 days',
  'Last month',
  'Week to date',
  'Month to date',
  'Quarter to date',
  'Year to date',
  'Custom',
]

function renderPopover(latestDataDate: string | null = null) {
  const onApply = vi.fn()
  const onCancel = vi.fn()
  render(
    <DateRangePopover
      value={null}
      latestDataDate={latestDataDate}
      onApply={onApply}
      onCancel={onCancel}
    />,
  )
  return { onApply, onCancel }
}

describe('DateRangePopover presets', () => {
  it('lists every reporting-period preset plus Custom', () => {
    renderPopover()

    for (const label of PRESET_LABELS.filter((name) => name !== 'Custom')) {
      expect(screen.getByRole('button', { name: label })).toBeInTheDocument()
    }
    expect(screen.getAllByRole('button', { name: 'Custom' })).toHaveLength(1)
    expect(screen.queryByText('Compare to')).not.toBeInTheDocument()
  })

  it('applies a relative preset as a token without resolved dates', async () => {
    const { onApply } = renderPopover()

    await userEvent.click(screen.getByRole('button', { name: 'Month to date' }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(onApply).toHaveBeenCalledWith({ preset: 'month_to_date', label: 'Month to date' })
  })

  it('defaults to last 30 days', async () => {
    const { onApply } = renderPopover()

    expect(
      screen.getByRole('button', { name: 'Last 30 days' }),
    ).toHaveAttribute('aria-pressed', 'true')

    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(onApply).toHaveBeenCalledWith({ preset: 'last_30_days', label: 'Last 30 days' })
  })

  it('shows the latest-data-available label when the anchor is known', () => {
    renderPopover('2026-05-15T09:30:00+00:00')

    expect(
      screen.getByText('Latest data available: 15 May 2026'),
    ).toBeInTheDocument()
  })

  it('omits the latest-data-available label when never computed', () => {
    renderPopover(null)

    expect(screen.queryByText(/latest data available/i)).not.toBeInTheDocument()
  })

  it('keeps the custom absolute-range path working', async () => {
    const { onApply } = renderPopover()

    await userEvent.click(screen.getByRole('button', { name: 'Custom' }))

    // Empty custom dates block apply.
    expect(screen.getByRole('button', { name: /^apply$/i })).toBeDisabled()

    await userEvent.type(screen.getByLabelText('Start date'), '2026-05-01')
    await userEvent.type(screen.getByLabelText('End date'), '2026-05-31')
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(onApply).toHaveBeenCalledWith({
      preset: 'custom',
      start: '2026-05-01',
      end: '2026-05-31',
      label: '2026-05-01 to 2026-05-31',
    })
  })
})

describe('fetchTileData date params', () => {
  beforeEach(() => {
    vi.mocked(authFetch).mockReset()
    vi.mocked(authFetch).mockResolvedValue(
      new Response(
        JSON.stringify({ applied_columns: [], not_affected_columns: [] }),
        { status: 200 },
      ),
    )
  })

  it('sends relative presets as a date_preset token', async () => {
    await fetchTileData('ws-1', 'dash-1', 'pin-1', {
      filters: [],
      dateRange: buildPresetDateRange('month_to_date'),
    })

    const url = vi.mocked(authFetch).mock.calls[0][0] as string
    expect(url).toContain('date_preset=month_to_date')
    expect(url).not.toContain('date_range=')
  })

  it('sends custom ranges as absolute date_range bounds', async () => {
    await fetchTileData('ws-1', 'dash-1', 'pin-1', {
      filters: [],
      dateRange: {
        preset: 'custom',
        start: '2026-05-01',
        end: '2026-05-31',
        label: '2026-05-01 to 2026-05-31',
      },
    })

    const url = vi.mocked(authFetch).mock.calls[0][0] as string
    expect(url).toContain(
      `date_range=${encodeURIComponent('2026-05-01:2026-05-31')}`,
    )
    expect(url).not.toContain('date_preset=')
  })

  it('sends a report’s chosen preset as date_preset and no compare_to', async () => {
    await fetchTileData(
      'ws-1',
      'dash-1',
      'pin-1',
      periodTileQuery(periodSpecToDateRange({ kind: 'preset', preset: 'last_month' }), []),
    )

    const url = vi.mocked(authFetch).mock.calls[0][0] as string
    expect(url).toContain('date_preset=last_month')
    expect(url).not.toContain('compare_to')
  })

  it('sends a report’s custom period as inclusive dates', async () => {
    await fetchTileData(
      'ws-1',
      'dash-1',
      'pin-1',
      periodTileQuery(
        periodSpecToDateRange({ kind: 'fixed', start: '2026-08-01', end: '2026-09-01' }),
        [],
      ),
    )

    const url = vi.mocked(authFetch).mock.calls[0][0] as string
    expect(decodeURIComponent(url)).toContain('date_range=2026-08-01:2026-08-31')
    expect(url).not.toContain('date_preset')
    expect(url).not.toContain('compare_to')
  })

  it('sends no date at all when the report’s own period applies', async () => {
    await fetchTileData('ws-1', 'dash-1', 'pin-1', periodTileQuery(null, []))

    const url = vi.mocked(authFetch).mock.calls[0][0] as string
    expect(url).not.toContain('date_')
    expect(url).not.toContain('compare_to')
  })
})
