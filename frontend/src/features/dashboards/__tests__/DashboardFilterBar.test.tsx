import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import type { DashboardFilter } from '@/features/dashboards/api'
import { DashboardFilterBar } from '@/features/dashboards/components/DashboardFilterBar'

const PERIOD = { label: 'Aug 2026', previous: 'Jul 2026', overridden: false }

const OPTIONS = [
  {
    column: 'operator',
    values: [
      { value: 'duckyluck', label: 'DuckyLuck' },
      { value: 'bovada', label: 'Bovada' },
    ],
  },
]

function renderBar(
  filters: DashboardFilter[],
  props: { allowAdHocFilters?: boolean } = {},
) {
  const onApplyFilter = vi.fn()
  const onRemoveFilter = vi.fn()
  render(
    <DashboardFilterBar
      {...props}
      filters={filters}
      dateRange={null}
      period={PERIOD}
      options={OPTIONS}
      tiles={[{ pin_result_columns: ['operator', 'clicks'] }]}
      onApplyFilter={onApplyFilter}
      onRemoveFilter={onRemoveFilter}
      onApplyDateRange={vi.fn()}
      onRemoveDateRange={vi.fn()}
    />,
  )
  return { onApplyFilter, onRemoveFilter }
}

describe('DashboardFilterBar', () => {
  // UX-005 — "Add filter" opens the ad-hoc column picker. On a public share
  // that is a false affordance: the anonymous surface may only read values for
  // columns the dashboard already declares or displays, so any column the
  // picker offers beyond those is denied. The declared chips stay usable.
  it('withholds the ad-hoc Add filter trigger when ad-hoc filtering is not allowed', async () => {
    renderBar(
      [{ column: 'operator', values: ['duckyluck'], kind: 'multi_select' }],
      { allowAdHocFilters: false },
    )

    expect(screen.queryByRole('button', { name: 'Add filter' })).not.toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: /operator/i }),
    ).toBeInTheDocument()
  })

  it('offers a Period control, the filters and Add filter, and no Parameter, By or compare control', () => {
    renderBar([{ column: 'operator', values: ['duckyluck'], kind: 'multi_select' }])

    expect(screen.getByTestId('period-chip')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /remove filter operator/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Add filter' })).toBeInTheDocument()
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
    expect(screen.queryByText(/compare/i)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Date range' })).not.toBeInTheDocument()
  })

  it('keeps the ad-hoc Add filter trigger by default', () => {
    renderBar([])
    expect(screen.getByRole('button', { name: 'Add filter' })).toBeInTheDocument()
  })

  // UX-005 — "Edit filter" describes the declaration-editing action, which only
  // an editor has. A read-only viewer can only choose values, so naming the
  // chip that way promises something the surface cannot do.
  it('names the declared chip for what a read-only surface can actually do', () => {
    renderBar([], { allowAdHocFilters: false })
    render(
      <DashboardFilterBar
        filters={[]}
        dateRange={null}
        period={PERIOD}
        options={[]}
        tiles={[{ pin_result_columns: ['region'] }]}
        declarations={[{ column: 'region', kind: 'required_single', depends_on: null }]}
        canDeclare={false}
        onApplyFilter={vi.fn()}
        onRemoveFilter={vi.fn()}
        onApplyDateRange={vi.fn()}
        onRemoveDateRange={vi.fn()}
        />,
    )

    expect(screen.getByRole('button', { name: 'Filter by region' })).toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'Edit filter region' }),
    ).not.toBeInTheDocument()
  })

  // UX-005 — a public share deliberately does not fetch the Dataset summary,
  // so the ad-hoc column list is empty there. A DECLARED filter must still
  // open: its values come from the live filter-values endpoint, which a share
  // token can call. Gating the popover on the ad-hoc column list left the
  // declared chip rendered, clickable, and inert.
  it('opens a declared filter with no ad-hoc column options available', async () => {
    render(
      <DashboardFilterBar
        filters={[]}
        dateRange={null}
        period={PERIOD}
        options={[]}
        tiles={[{ pin_result_columns: ['region'] }]}
        declarations={[{ column: 'region', kind: 'required_single', depends_on: null }]}
        allowAdHocFilters={false}
        loadFilterValues={async () => ({
          column: 'region',
          values: ['EMEA'],
          truncated: false,
        })}
        onApplyFilter={vi.fn()}
        onRemoveFilter={vi.fn()}
        onApplyDateRange={vi.fn()}
        onRemoveDateRange={vi.fn()}
        />,
    )

    await userEvent.click(screen.getByRole('button', { name: 'Filter by region' }))

    expect(await screen.findByRole('dialog', { name: 'Filter popover' })).toBeInTheDocument()
    expect(await screen.findByText('EMEA')).toBeInTheDocument()
  })

  it('renders multi-select chip values and truncates beyond three with +N', () => {
    renderBar([
      {
        column: 'operator',
        values: ['duckyluck', 'bovada', 'wildz', 'betway', 'casumo'],
        kind: 'multi_select',
      },
    ])

    expect(
      screen.getByText('Operator: duckyluck, bovada, wildz +2'),
    ).toBeInTheDocument()
  })

  it('shows all values without truncation at three or fewer', () => {
    renderBar([
      {
        column: 'operator',
        values: ['duckyluck', 'bovada'],
        kind: 'multi_select',
      },
    ])

    expect(screen.getByText('Operator: duckyluck, bovada')).toBeInTheDocument()
  })

  it('removes a multi-select chip on click', async () => {
    const { onRemoveFilter } = renderBar([
      { column: 'operator', values: ['duckyluck'], kind: 'multi_select' },
    ])

    await userEvent.click(
      screen.getByRole('button', { name: /remove filter operator/i }),
    )

    expect(onRemoveFilter).toHaveBeenCalledWith('operator')
  })

  it('opens the popover to switch a required-single chip instead of removing it', async () => {
    const { onApplyFilter, onRemoveFilter } = renderBar([
      { column: 'operator', values: ['duckyluck'], kind: 'required_single' },
    ])

    expect(
      screen.queryByRole('button', { name: /remove filter operator/i }),
    ).not.toBeInTheDocument()

    await userEvent.click(
      screen.getByRole('button', { name: /filter by operator/i }),
    )

    // Popover opens preloaded with the required-single selection.
    expect(screen.getByRole('dialog', { name: /filter popover/i })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'DuckyLuck' })).toBeChecked()
    expect(screen.queryByRole('checkbox', { name: '(All)' })).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole('radio', { name: 'Bovada' }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(onApplyFilter).toHaveBeenCalledWith({
      column: 'operator',
      values: ['bovada'],
      kind: 'required_single',
    })
    expect(onRemoveFilter).not.toHaveBeenCalled()
  })

  it('clears a column from the add-filter popover via "(All)"', async () => {
    const { onRemoveFilter } = renderBar([
      { column: 'operator', values: ['duckyluck'], kind: 'multi_select' },
    ])

    await userEvent.click(screen.getByRole('button', { name: /add filter/i }))
    await userEvent.click(screen.getByRole('checkbox', { name: '(All)' }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(onRemoveFilter).toHaveBeenCalledWith('operator')
  })

  it('renders declared optional filters visibly as "(All)" before any selection', () => {
    render(
      <DashboardFilterBar
        filters={[]}
        dateRange={null}
        period={PERIOD}
        options={OPTIONS}
        declarations={[
          { column: 'operator', kind: 'multi_select', depends_on: null },
        ]}
        tiles={[{ pin_result_columns: ['operator', 'clicks'] }]}
        onApplyFilter={vi.fn()}
        onRemoveFilter={vi.fn()}
        onApplyDateRange={vi.fn()}
        onRemoveDateRange={vi.fn()}
        />,
    )

    expect(screen.getByRole('button', { name: /filter by operator/i })).toBeInTheDocument()
    expect(screen.getByText('Operator: (All)')).toBeInTheDocument()
  })

  it('renders declared required-single filters as switchable controls without an "(All)" state', async () => {
    render(
      <DashboardFilterBar
        filters={[]}
        dateRange={null}
        period={PERIOD}
        options={OPTIONS}
        declarations={[
          { column: 'operator', kind: 'required_single', depends_on: null },
        ]}
        tiles={[{ pin_result_columns: ['operator', 'clicks'] }]}
        onApplyFilter={vi.fn()}
        onRemoveFilter={vi.fn()}
        onApplyDateRange={vi.fn()}
        onRemoveDateRange={vi.fn()}
        />,
    )

    await userEvent.click(
      screen.getByRole('button', { name: /filter by operator/i }),
    )

    expect(screen.getByText('Operator: Select...')).toBeInTheDocument()
    expect(screen.queryByText('Operator: (All)')).not.toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: '(All)' })).not.toBeInTheDocument()
  })

  describe('as a report’s Period control', () => {
    function renderPeriodBar(
      period: { label: string; previous: string | null; overridden: boolean },
      handlers: { onRemoveDateRange?: () => void; onApplyDateRange?: () => void } = {},
    ) {
      render(
        <DashboardFilterBar
          filters={[]}
          dateRange={{ preset: 'last_month', label: 'Last month' }}
          period={period}
          options={OPTIONS}
          tiles={[]}
          onApplyFilter={vi.fn()}
          onRemoveFilter={vi.fn()}
          onApplyDateRange={handlers.onApplyDateRange ?? vi.fn()}
          onRemoveDateRange={handlers.onRemoveDateRange ?? vi.fn()}
            />,
      )
    }

    it('shows the period and the previous one, and no other date or compare control', () => {
      renderPeriodBar({ label: 'Aug 2026', previous: 'Jul 2026', overridden: false })

      expect(screen.getByTestId('period-chip')).toHaveTextContent('Period')
      expect(screen.getByTestId('period-chip')).toHaveTextContent('Aug 2026 · vs Jul 2026')
      expect(screen.queryByRole('button', { name: 'Date range' })).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /remove compare to/i })).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /remove date range/i })).not.toBeInTheDocument()
    })

    it('is the bar’s only date control even when the chosen period is a custom range', () => {
      renderPeriodBar({ label: '1–15 Aug 2026', previous: '16–31 Jul 2026', overridden: true })

      expect(screen.getAllByTestId('period-chip')).toHaveLength(1)
      expect(screen.queryByRole('button', { name: 'Date range' })).not.toBeInTheDocument()
    })

    it('shows just the period until the previous one is known', () => {
      renderPeriodBar({ label: 'Aug 2026', previous: null, overridden: false })

      expect(screen.getByTestId('period-chip')).toHaveTextContent(/^PeriodAug 2026/)
      expect(screen.getByTestId('period-chip')).not.toHaveTextContent('vs')
    })

    it('opens the period choices without a compare option', async () => {
      renderPeriodBar({ label: 'Aug 2026', previous: 'Jul 2026', overridden: false })

      await userEvent.click(screen.getByTestId('period-chip'))

      expect(screen.getByRole('button', { name: 'Last month' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Custom' })).toBeInTheDocument()
      expect(screen.queryByText('Compare to')).not.toBeInTheDocument()
    })

    it('offers a way back to the report’s own period only after another was chosen', async () => {
      const onRemoveDateRange = vi.fn()
      renderPeriodBar(
        { label: 'Sep 2026', previous: 'Aug 2026', overridden: true },
        { onRemoveDateRange },
      )

      await userEvent.click(screen.getByRole('button', { name: /use the report’s period/i }))
      expect(onRemoveDateRange).toHaveBeenCalledTimes(1)
    })

    it('does not offer that way back while the report’s own period is showing', () => {
      renderPeriodBar({ label: 'Aug 2026', previous: 'Jul 2026', overridden: false })

      expect(
        screen.queryByRole('button', { name: /use the report’s period/i }),
      ).not.toBeInTheDocument()
    })
  })
})
