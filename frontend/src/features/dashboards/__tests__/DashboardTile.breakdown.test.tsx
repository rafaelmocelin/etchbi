import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'

import type { HydratedLayoutItem } from '@/features/dashboards/api'
import { DashboardTile } from '@/features/dashboards/components/DashboardTile'

vi.mock('@/features/dashboards/api', () => ({
  seedConversationFromPin: vi.fn(),
}))

vi.mock('@/features/pins/api', () => ({
  setPinRefreshPaused: vi.fn(),
}))

vi.mock('@/features/trace/api', () => ({
  getTrace: vi.fn(),
}))

const BREAKDOWN = {
  options: [
    { column: 'region', label: 'Region' },
    { column: 'site_tag' },
  ],
  default: 'region',
}

function tile(overrides: Partial<HydratedLayoutItem> = {}): HydratedLayoutItem {
  return {
    i: 'pin-1',
    x: 0,
    y: 0,
    w: 6,
    h: 6,
    pin_title: 'Sign-ups by place',
    widget_spec: {
      widget: 'single_number',
      version: 1,
      eyebrow: 'Sign-ups',
      label: 'Sign-ups',
      value: '1,204',
    },
    refresh_status: 'ok',
    last_refreshed_at: null,
    last_refresh_error: null,
    drift_status: [],
    ...overrides,
  } as HydratedLayoutItem
}

function renderTile(props: {
  tile?: HydratedLayoutItem
  breakdownSelected?: string | null
  onBreakdownChange?: (tileId: string, column: string) => void
  isEditing?: boolean
}) {
  return render(
    <MemoryRouter>
      <DashboardTile
        workspaceId="ws-1"
        dashboardId="dash-1"
        dashboardVersion={3}
        tile={props.tile ?? tile()}
        datasetId="ds-1"
        isEditing={props.isEditing ?? false}
        canNavigateToPin
        filterScope={null}
        breakdownSelected={props.breakdownSelected ?? null}
        onBreakdownChange={props.onBreakdownChange}
        onSwap={vi.fn()}
        onRemove={vi.fn()}
      />
    </MemoryRouter>,
  )
}

async function chooseOption(combobox: HTMLElement, optionName: string) {
  await userEvent.click(combobox)
  await userEvent.click(await screen.findByRole('option', { name: optionName }))
}

describe('DashboardTile breakdown dropdown', () => {
  it('shows a Group by dropdown with the option labels and the default selected', async () => {
    renderTile({
      tile: tile({ breakdown: BREAKDOWN }),
      onBreakdownChange: vi.fn(),
    })

    const select = screen.getByRole('combobox', { name: 'Group by' })
    expect(select).toBe(screen.getByTestId('tile-breakdown-select'))
    expect(select).toHaveTextContent('Region')
    await userEvent.click(select)
    expect(screen.getByRole('option', { name: 'Region' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Site Tag' })).toBeInTheDocument()
    expect(screen.getByText('By')).toBeInTheDocument()
  })

  it('shows the selection when one is held for the tile', () => {
    renderTile({
      tile: tile({ breakdown: BREAKDOWN }),
      breakdownSelected: 'site_tag',
      onBreakdownChange: vi.fn(),
    })

    expect(screen.getByTestId('tile-breakdown-select')).toHaveTextContent('Site Tag')
  })

  it('reports the chosen column for this tile', async () => {
    const onBreakdownChange = vi.fn()
    renderTile({
      tile: tile({ breakdown: BREAKDOWN }),
      onBreakdownChange,
    })

    await chooseOption(screen.getByTestId('tile-breakdown-select'), 'Site Tag')

    expect(onBreakdownChange).toHaveBeenCalledWith('pin-1', 'site_tag')
  })

  it('is shown to a reader, who cannot edit the report', () => {
    renderTile({
      tile: tile({ breakdown: BREAKDOWN }),
      isEditing: false,
      onBreakdownChange: vi.fn(),
    })

    expect(screen.getByTestId('tile-breakdown-select')).toBeInTheDocument()
  })

  it('shows no dropdown for a tile without a breakdown', () => {
    renderTile({ tile: tile({ breakdown: null }), onBreakdownChange: vi.fn() })

    expect(screen.queryByTestId('tile-breakdown-select')).not.toBeInTheDocument()
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
  })

  it('shows no dropdown when no change handler is provided', () => {
    renderTile({ tile: tile({ breakdown: BREAKDOWN }) })

    expect(screen.queryByTestId('tile-breakdown-select')).not.toBeInTheDocument()
  })
})
