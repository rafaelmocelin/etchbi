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

const getTrace = vi.fn()

vi.mock('@/features/trace/api', () => ({
  getTrace: (...args: unknown[]) => getTrace(...args),
}))

function tile(overrides: Partial<HydratedLayoutItem> = {}): HydratedLayoutItem {
  return {
    i: 'pin-1',
    x: 0,
    y: 0,
    w: 6,
    h: 6,
    pin_title: 'Click to deposit',
    widget_spec: {
      widget: 'single_number',
      version: 1,
      eyebrow: 'Conversion',
      label: 'Click to deposit',
      value: '4.1%',
    },
    refresh_status: 'ok',
    last_refreshed_at: null,
    last_refresh_error: null,
    drift_status: [],
    ...overrides,
  } as HydratedLayoutItem
}

function renderTile(item: HydratedLayoutItem) {
  return render(
    <MemoryRouter>
      <DashboardTile
        workspaceId="ws-1"
        dashboardId="dash-1"
        dashboardVersion={3}
        tile={item}
        datasetId="ds-1"
        isEditing
        canNavigateToPin
        filterScope={null}
        onSwap={vi.fn()}
        onRemove={vi.fn()}
      />
    </MemoryRouter>,
  )
}

describe('DashboardTile — reaching the build behind the tile', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    getTrace.mockResolvedValue({
      turn_id: 'turn-9',
      state: 'complete',
      thinking_trace: [{ text: 'one aggregate is enough' }],
      sql_runs: [
        {
          sql: 'SELECT AVG(c2d_rate) AS c2d_rate FROM gold.daily_conversion',
          purpose: 'build_dashboard_tile',
          row_count: 1,
          duration_ms: 12,
        },
      ],
      llm_calls: [],
      widget_spec: null,
      semantic_layer_version: 'v1',
      context_policy_version: 'quality-v1',
      feedback: { aggregate: { positive: 0, negative: 0 }, entries: [] },
    })
  })

  it('opens the trace of the turn that built this tile', async () => {
    renderTile(
      tile({
        source_conversation_id: 'conv-7',
        source_turn_id: 'turn-9',
      }),
    )

    await userEvent.click(screen.getByRole('button', { name: 'Tile options' }))
    await userEvent.click(screen.getByRole('menuitem', { name: 'View trace' }))

    expect(await screen.findByText('Trace debugger')).toBeInTheDocument()
    expect(getTrace).toHaveBeenCalledWith('conv-7', 'turn-9')
  })

  it('says nothing about a trace when the tile carries no turn', async () => {
    // Pins created before build turns were recorded, and quick tiles, have no
    // originating turn at all. Offering the control anyway would open the trace
    // of whatever turn happened to be nearby.
    renderTile(tile())

    await userEvent.click(screen.getByRole('button', { name: 'Tile options' }))

    expect(
      screen.queryByRole('menuitem', { name: 'View trace' }),
    ).not.toBeInTheDocument()
    expect(getTrace).not.toHaveBeenCalled()
  })

  it('needs both ids, not one: a turn with no conversation is not a trace', async () => {
    renderTile(tile({ source_turn_id: 'turn-9' }))

    await userEvent.click(screen.getByRole('button', { name: 'Tile options' }))

    expect(
      screen.queryByRole('menuitem', { name: 'View trace' }),
    ).not.toBeInTheDocument()
  })
})
