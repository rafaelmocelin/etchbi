import { act, render, screen, waitFor } from '@testing-library/react'
import { StrictMode } from 'react'
import userEvent from '@testing-library/user-event'

import { ReportCanvas } from '@/features/conversations/ReportCanvas'
import * as dashboardsApi from '@/features/dashboards/api'
import * as conversationsApi from '@/features/conversations/api'
import * as pinsApi from '@/features/pins/api'

vi.mock('@/lib/auth', () => ({
  getActiveWorkspaceId: () => 'workspace-1',
}))

vi.mock('@/features/dashboards/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/dashboards/api')>()
  return {
    ...actual,
    getDashboard: vi.fn(),
    getDashboardDataset: vi.fn(),
    listDashboardOperations: vi.fn(),
    undoDashboardOperation: vi.fn(),
    fetchTileData: vi.fn(),
    updateReading: vi.fn(),
  }
})

vi.mock('@/features/pins/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/pins/api')>()
  return { ...actual, getPin: vi.fn() }
})

vi.mock('@/features/conversations/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/conversations/api')>()
  return { ...actual, applyConversationEdit: vi.fn() }
})

vi.mock('@/features/dashboards/components/DashboardFilterBar', () => ({
  DashboardFilterBar: ({
    period,
    onDeclareControl,
    onApplyDateRange,
    onApplyFilter,
    onRemoveDateRange,
  }: {
    period: { label: string; previous: string | null; overridden: boolean }
    onDeclareControl?: (declaration: unknown) => void
    onApplyDateRange: (range: unknown) => void
    onApplyFilter: (filter: unknown) => void
    onRemoveDateRange: () => void
  }) => (
    <div>
      <span data-testid="period-chip">
        {period.label}|{period.previous ?? ''}|{String(period.overridden)}
      </span>
      <button
        type="button"
        onClick={() => onApplyDateRange({ preset: 'last_month', label: 'Last month' })}
      >
        Pick last month
      </button>
      <button
        type="button"
        onClick={() =>
          onApplyFilter({ column: 'squad', values: ['North Hub'], kind: 'multi_select' })
        }
      >
        Filter squad
      </button>
      <button type="button" onClick={onRemoveDateRange}>
        Reset period
      </button>
      {onDeclareControl ? (
        <button
          type="button"
          onClick={() =>
            onDeclareControl({ column: 'region', kind: 'multi_select', scope: 'report' })
          }
        >
          Declare filter
        </button>
      ) : null}
    </div>
  ),
}))

vi.mock('@/features/dashboards/components/DashboardGrid', () => ({
  DashboardGrid: ({
    tiles,
    filterScopes = {},
    readings = {},
    savedResultNotes = {},
    emptyStateReasons = {},
    loadingTileIds,
    onUpdateReading,
    onTileRefresh,
    breakdownSelections = {},
    onBreakdownChange,
  }: {
    onUpdateReading?: (tileId: string) => Promise<void>
    onTileRefresh?: (tileId: string) => void
    breakdownSelections?: Record<string, string>
    onBreakdownChange?: (tileId: string, column: string) => void
    tiles: Array<{
      i: string
      pin_title?: string | null
      widget_spec?: Record<string, unknown> | null
      breakdown?: unknown
    }>
    filterScopes?: Record<string, { label: string } | null>
    savedResultNotes?: Record<string, string | null>
    readings?: Record<
      string,
      { text: string | null; label: string | null; mismatched: boolean } | null
    >
    emptyStateReasons?: Record<string, string | null>
    loadingTileIds?: ReadonlySet<string>
  }) => (
    <div>
      {tiles.map((tile) => (
        <div key={tile.i} data-testid={`tile-${tile.i}`}>
          <span>{tile.pin_title}</span>
          {loadingTileIds?.has(tile.i) ? <span>Loading selection…</span> :
          typeof tile.widget_spec?.markdown === 'string' ? (
            <span data-testid={`widget-${tile.i}`}>{tile.widget_spec.markdown}</span>
          ) : null}
          {filterScopes[tile.i] ? <em>{filterScopes[tile.i]?.label}</em> : null}
          {savedResultNotes[tile.i] ? <strong>{savedResultNotes[tile.i]}</strong> : null}
          {onTileRefresh ? (
            <button type="button" onClick={() => onTileRefresh(tile.i)}>
              Refresh {tile.i}
            </button>
          ) : null}
          {readings[tile.i] ? (
            <p
              data-testid={`reading-${tile.i}`}
              data-mismatched={String(readings[tile.i]?.mismatched)}
            >
              {readings[tile.i]?.text}|{readings[tile.i]?.label}
            </p>
          ) : null}
          {emptyStateReasons[tile.i] ? <b>{emptyStateReasons[tile.i]}</b> : null}
          {onUpdateReading ? (
            <button type="button" onClick={() => void onUpdateReading(tile.i)}>
              Update reading for {tile.i}
            </button>
          ) : null}
          {tile.breakdown && onBreakdownChange ? (
            <>
              <span data-testid={`breakdown-${tile.i}`}>{breakdownSelections[tile.i] ?? ''}</span>
              <button type="button" onClick={() => onBreakdownChange(tile.i, 'site_tag')}>
                Group {tile.i} by site
              </button>
            </>
          ) : null}
        </div>
      ))}
    </div>
  ),
}))

function dashboard(tileTitle: string, version: number) {
  return {
    id: 'report-1',
    workspace_id: 'workspace-1',
    dataset_id: 'dataset-1',
    title: 'Orders report',
    layout: [
      {
        i: 'tile-1',
        x: 0,
        y: 0,
        w: 6,
        h: 4,
        pin_title: tileTitle,
        item_type: 'pin',
        pin_unavailable: false,
        pin_result_columns: [],
        widget_spec: null,
        refresh_status: 'ok',
        last_refreshed_at: null,
        last_refresh_error: null,
        drift_status: [],
      },
    ],
    controls: null,
    version,
    visibility: 'private',
    can_edit: true,
    latest_data_date: null,
    soft_deleted_at: null,
    created_at: '2026-09-14T00:00:00Z',
    created_by: null,
  } as Awaited<ReturnType<typeof dashboardsApi.getDashboard>>
}

/** A report view grouped by region by default, with a site breakdown on offer. */
function breakdownDashboard(canEdit: boolean) {
  const base = dashboard('Sales by region', 1)
  return {
    ...base,
    can_edit: canEdit,
    layout: base.layout.map((tile) => ({
      ...tile,
      period_default: { kind: 'preset', preset: 'last_month' },
      breakdown: {
        options: [{ column: 'region', label: 'Region' }, { column: 'site_tag' }],
        default: 'region',
      },
    })),
  } as unknown as Awaited<ReturnType<typeof dashboardsApi.getDashboard>>
}

const TILE_DATA = {
  applied_columns: [],
  not_affected_columns: [],
} as unknown as dashboardsApi.TileDataResponse

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

describe('ReportCanvas', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(dashboardsApi.getDashboard).mockResolvedValue(dashboard('Status mix', 1))
    vi.mocked(dashboardsApi.getDashboardDataset).mockResolvedValue({
      table_name: 'orders',
      semantic_layer: {},
    })
    vi.mocked(dashboardsApi.listDashboardOperations).mockResolvedValue({
      items: [],
      next_cursor: null,
    })
  })

  it('reloads its server snapshot after the adjacent chat turn completes', async () => {
    const props = {
      reportId: 'report-1',
      conversationId: 'conversation-1',
      lastOperationId: null,
      selectedTileId: null,
      onSelectTile: vi.fn(),
      onAskAboutTile: vi.fn(),
    }
    const view = render(<ReportCanvas {...props} refreshRevision={0} />)

    expect(await screen.findByText('Status mix')).toBeInTheDocument()
    vi.mocked(dashboardsApi.getDashboard).mockResolvedValue(dashboard('Order status breakdown', 2))

    view.rerender(<ReportCanvas {...props} refreshRevision={1} />)

    expect(await screen.findByText('Order status breakdown')).toBeInTheDocument()
    await waitFor(() => expect(dashboardsApi.getDashboard).toHaveBeenCalledTimes(2))
  })

  describe('tile breakdown', () => {
    const PROPS = {
      reportId: 'report-1',
      conversationId: 'conversation-1',
      lastOperationId: null,
      selectedTileId: null,
      onSelectTile: vi.fn(),
      onAskAboutTile: vi.fn(),
    }
    const DEFAULT_QUERY = { filters: [], dateRange: null }

    beforeEach(() => {
      vi.mocked(dashboardsApi.fetchTileData).mockResolvedValue(TILE_DATA)
    })

    it('re-reads the tile for the chosen column and sends the default request unchanged', async () => {
      vi.mocked(dashboardsApi.getDashboard).mockResolvedValue(breakdownDashboard(true))
      render(<ReportCanvas {...PROPS} />)

      expect(await screen.findByTestId('breakdown-tile-1')).toBeEmptyDOMElement()
      await waitFor(() =>
        expect(dashboardsApi.fetchTileData).toHaveBeenCalledWith(
          'workspace-1',
          'report-1',
          'tile-1',
          DEFAULT_QUERY,
        ),
      )

      await userEvent.click(screen.getByRole('button', { name: 'Group tile-1 by site' }))

      await waitFor(() =>
        expect(dashboardsApi.fetchTileData).toHaveBeenLastCalledWith(
          'workspace-1',
          'report-1',
          'tile-1',
          DEFAULT_QUERY,
          { breakdown: 'site_tag' },
        ),
      )
      expect(screen.getByTestId('breakdown-tile-1')).toHaveTextContent('site_tag')
    })

    it('sends no breakdown for a report view that has none', async () => {
      const base = dashboard('Status mix', 1)
      vi.mocked(dashboardsApi.getDashboard).mockResolvedValue({
        ...base,
        layout: base.layout.map((tile) => ({
          ...tile,
          period_default: { kind: 'preset', preset: 'last_month' },
        })),
      } as unknown as Awaited<ReturnType<typeof dashboardsApi.getDashboard>>)
      render(<ReportCanvas {...PROPS} />)

      expect(await screen.findByText('Status mix')).toBeInTheDocument()
      await waitFor(() => expect(dashboardsApi.fetchTileData).toHaveBeenCalled())
      expect(screen.queryByRole('button', { name: /Group tile-1/ })).not.toBeInTheDocument()
      for (const call of vi.mocked(dashboardsApi.fetchTileData).mock.calls) {
        expect(call).toHaveLength(4)
      }
    })

    it('keeps the grouping returned for a new period when the original request fails late', async () => {
      vi.mocked(dashboardsApi.getDashboard).mockResolvedValue(breakdownDashboard(true))
      render(<ReportCanvas {...PROPS} />)
      await screen.findByTestId('breakdown-tile-1')
      await waitFor(() => expect(dashboardsApi.fetchTileData).toHaveBeenCalled())
      const older = deferred<dashboardsApi.TileDataResponse>()
      vi.mocked(dashboardsApi.fetchTileData).mockReturnValueOnce(older.promise)
      await userEvent.click(screen.getByRole('button', { name: 'Group tile-1 by site' }))
      await userEvent.click(screen.getByRole('button', { name: 'Pick last month' }))
      await act(async () => { older.reject(new Error('Earlier read failed')) })
      expect(screen.getByTestId('breakdown-tile-1')).toHaveTextContent('site_tag')
    })

    it('stays on the previous grouping when the re-read fails', async () => {
      vi.mocked(dashboardsApi.getDashboard).mockResolvedValue(breakdownDashboard(true))
      render(<ReportCanvas {...PROPS} />)
      await screen.findByTestId('breakdown-tile-1')
      await waitFor(() => expect(dashboardsApi.fetchTileData).toHaveBeenCalled())

      vi.mocked(dashboardsApi.fetchTileData).mockRejectedValueOnce(new Error('Failed to fetch'))
      await userEvent.click(screen.getByRole('button', { name: 'Group tile-1 by site' }))

      await waitFor(() =>
        expect(screen.getByTestId('breakdown-tile-1')).toBeEmptyDOMElement(),
      )
    })

    it('is offered to a reader who cannot edit the report', async () => {
      vi.mocked(dashboardsApi.getDashboard).mockResolvedValue(breakdownDashboard(false))
      render(<ReportCanvas {...PROPS} />)

      expect(await screen.findByRole('button', { name: 'Group tile-1 by site' })).toBeInTheDocument()
    })
  })

  it('lets the reader retry an initial metadata load after a transient failure', async () => {
    vi.mocked(dashboardsApi.getDashboard)
      .mockRejectedValueOnce(new Error('Failed to fetch'))
      .mockResolvedValueOnce(dashboard('Status mix', 1))

    render(
      <ReportCanvas
        reportId="report-1"
        conversationId="conversation-1"
        lastOperationId={null}
        selectedTileId={null}
        onSelectTile={vi.fn()}
        onAskAboutTile={vi.fn()}
      />,
    )

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'We could not load this report. Try again.',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Status mix')).toBeInTheDocument()
    expect(dashboardsApi.getDashboard).toHaveBeenCalledTimes(2)
  })

  it('accepts the active load after StrictMode replays mount effects', async () => {
    render(
      <StrictMode>
        <ReportCanvas
          reportId="report-1"
          conversationId="conversation-1"
          lastOperationId={null}
          selectedTileId={null}
          onSelectTile={vi.fn()}
          onAskAboutTile={vi.fn()}
        />
      </StrictMode>,
    )

    expect(await screen.findByText('Status mix')).toBeInTheDocument()
    expect(screen.queryByLabelText('Loading canvas')).not.toBeInTheDocument()
  })

  it('keeps the loaded canvas visible when only operation history fails and retries history alone', async () => {
    vi.mocked(dashboardsApi.listDashboardOperations).mockRejectedValueOnce(
      new Error('History unavailable'),
    )

    render(
      <ReportCanvas
        reportId="report-1"
        conversationId="conversation-1"
        lastOperationId={null}
        selectedTileId={null}
        onSelectTile={vi.fn()}
        onAskAboutTile={vi.fn()}
      />,
    )

    expect(await screen.findByText('Status mix')).toBeInTheDocument()
    expect(await screen.findByRole('status')).toHaveTextContent(
      'Operation history could not be loaded',
    )
    expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument()
    vi.mocked(dashboardsApi.listDashboardOperations).mockResolvedValueOnce({
      items: [
        {
          id: 'operation-1',
          op_type: 'retitle',
          status: 'applied',
          summary: 'Renamed report.',
          created_at: '2026-09-14T00:00:00Z',
          undoable: true,
        },
      ],
      next_cursor: null,
    })
    await userEvent.click(screen.getByRole('button', { name: 'Retry history' }))
    expect(await screen.findByRole('button', { name: 'Undo' })).toBeInTheDocument()
    expect(dashboardsApi.getDashboard).toHaveBeenCalledTimes(1)
  })

  it('preserves the same report controls through a transient reload failure and successful retry', async () => {
    const props = {
      reportId: 'report-1',
      conversationId: 'conversation-1',
      lastOperationId: null,
      selectedTileId: null,
      onSelectTile: vi.fn(),
      onAskAboutTile: vi.fn(),
    }
    vi.mocked(dashboardsApi.getDashboard)
      .mockResolvedValueOnce(dashboard('Status mix', 1))
      .mockRejectedValueOnce(new Error('Failed to fetch'))
      .mockResolvedValueOnce(dashboard('Fresh status mix', 2))
    const view = render(<ReportCanvas {...props} refreshRevision={0} />)
    expect(await screen.findByText('Status mix')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Pick last month' }))
    await userEvent.click(screen.getByRole('button', { name: 'Filter squad' }))
    vi.mocked(dashboardsApi.getDashboard).mockRejectedValueOnce(new Error('Failed to fetch'))

    view.rerender(<ReportCanvas {...props} refreshRevision={1} />)

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not reload this report')
    expect(screen.getByText('Status mix')).toBeInTheDocument()
    expect(screen.getByText('Last month||true')).toBeInTheDocument()
    expect(screen.getByText('Save as default')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Fresh status mix')).toBeInTheDocument()
    expect(screen.getByText('Last month||true')).toBeInTheDocument()
    expect(screen.getByText('Save as default')).toBeInTheDocument()
  })

  it('does not let an older overlapping load overwrite the newer snapshot', async () => {
    const older = deferred<Awaited<ReturnType<typeof dashboardsApi.getDashboard>>>()
    vi.mocked(dashboardsApi.getDashboard)
      .mockReturnValueOnce(older.promise)
      .mockResolvedValueOnce(dashboard('New snapshot', 2))
    const props = {
      reportId: 'report-1',
      conversationId: 'conversation-1',
      lastOperationId: null,
      selectedTileId: null,
      onSelectTile: vi.fn(),
      onAskAboutTile: vi.fn(),
    }
    const view = render(<ReportCanvas {...props} refreshRevision={0} />)
    view.rerender(<ReportCanvas {...props} refreshRevision={1} />)

    expect(await screen.findByText('New snapshot')).toBeInTheDocument()
    await act(async () => {
      older.resolve(dashboard('Stale snapshot', 1))
      await older.promise
    })
    expect(screen.getByText('New snapshot')).toBeInTheDocument()
    expect(screen.queryByText('Stale snapshot')).not.toBeInTheDocument()
  })

  it('does not show a previous report while the next report is loading', async () => {
    const next = deferred<Awaited<ReturnType<typeof dashboardsApi.getDashboard>>>()
    const props = {
      reportId: 'report-1',
      conversationId: 'conversation-1',
      lastOperationId: null,
      selectedTileId: null,
      onSelectTile: vi.fn(),
      onAskAboutTile: vi.fn(),
    }
    const view = render(<ReportCanvas {...props} />)
    expect(await screen.findByText('Status mix')).toBeInTheDocument()
    vi.mocked(dashboardsApi.getDashboard).mockReturnValueOnce(next.promise)
    view.rerender(<ReportCanvas {...props} reportId="report-2" />)

    expect(screen.queryByText('Status mix')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Loading canvas')).toBeInTheDocument()
    next.resolve({ ...dashboard('Other report', 1), id: 'report-2' })
    expect(await screen.findByText('Other report')).toBeInTheDocument()
  })

  it.each([
    [403, 'You do not have access to this report.'],
    [404, 'This report could not be found.'],
  ])('retires rendered report data after terminal HTTP %i', async (status, message) => {
    const props = {
      reportId: 'report-1',
      conversationId: 'conversation-1',
      lastOperationId: null,
      selectedTileId: null,
      onSelectTile: vi.fn(),
      onAskAboutTile: vi.fn(),
    }
    const view = render(<ReportCanvas {...props} refreshRevision={0} />)
    expect(await screen.findByText('Status mix')).toBeInTheDocument()
    vi.mocked(dashboardsApi.getDashboard).mockRejectedValueOnce(
      Object.assign(new Error('denied'), { status }),
    )

    view.rerender(<ReportCanvas {...props} refreshRevision={1} />)

    expect(await screen.findByRole('alert')).toHaveTextContent(message)
    expect(screen.queryByText('Status mix')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
  })

  it('ignores an operation history response made stale by a newer load', async () => {
    const oldHistory = deferred<Awaited<ReturnType<typeof dashboardsApi.listDashboardOperations>>>()
    vi.mocked(dashboardsApi.listDashboardOperations)
      .mockReturnValueOnce(oldHistory.promise)
      .mockResolvedValueOnce({ items: [], next_cursor: null })
    const props = {
      reportId: 'report-1',
      conversationId: 'conversation-1',
      lastOperationId: null,
      selectedTileId: null,
      onSelectTile: vi.fn(),
      onAskAboutTile: vi.fn(),
    }
    const view = render(<ReportCanvas {...props} refreshRevision={0} />)
    expect(await screen.findByText('Status mix')).toBeInTheDocument()
    vi.mocked(dashboardsApi.getDashboard).mockResolvedValueOnce(dashboard('New snapshot', 2))
    view.rerender(<ReportCanvas {...props} refreshRevision={1} />)
    expect(await screen.findByText('New snapshot')).toBeInTheDocument()
    await waitFor(() => expect(dashboardsApi.listDashboardOperations).toHaveBeenCalledTimes(2))

    oldHistory.resolve({
      items: [
        {
          id: 'stale-operation',
          op_type: 'retitle',
          status: 'applied',
          summary: 'Stale edit.',
          created_at: '2026-09-14T00:00:00Z',
          undoable: true,
        },
      ],
      next_cursor: null,
    })
    await act(async () => {})
    expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument()
  })

  it('ignores metadata that resolves after the canvas unmounts', async () => {
    const pending = deferred<Awaited<ReturnType<typeof dashboardsApi.getDashboard>>>()
    vi.mocked(dashboardsApi.getDashboard).mockReturnValueOnce(pending.promise)
    const onDashboardVersion = vi.fn()
    const view = render(
      <ReportCanvas
        reportId="report-1"
        conversationId="conversation-1"
        lastOperationId={null}
        selectedTileId={null}
        onSelectTile={vi.fn()}
        onAskAboutTile={vi.fn()}
        onDashboardVersion={onDashboardVersion}
      />,
    )
    view.unmount()
    await act(async () => {
      pending.resolve(dashboard('Late report', 1))
      await pending.promise
    })
    expect(onDashboardVersion).not.toHaveBeenCalled()
  })

  it('keeps the composer label in sync when a selected tile is renamed', async () => {
    const onSelectTile = vi.fn()
    const props = {
      reportId: 'report-1',
      conversationId: 'conversation-1',
      lastOperationId: null,
      selectedTileId: 'tile-1',
      onSelectTile,
      onAskAboutTile: vi.fn(),
    }
    const view = render(<ReportCanvas {...props} refreshRevision={0} />)

    await waitFor(() => expect(onSelectTile).toHaveBeenCalledWith('tile-1', 'Status mix'))
    vi.mocked(dashboardsApi.getDashboard).mockResolvedValue(dashboard('Last 30 day revenue', 2))
    view.rerender(<ReportCanvas {...props} refreshRevision={1} />)

    await waitFor(() => expect(onSelectTile).toHaveBeenCalledWith('tile-1', 'Last 30 day revenue'))
  })

  it('reports the exact operation id when Undo succeeds', async () => {
    const onUndo = vi.fn()
    vi.mocked(dashboardsApi.listDashboardOperations).mockResolvedValue({
      items: [
        {
          id: 'operation-1',
          op_type: 'retitle',
          status: 'applied',
          summary: 'Renamed report.',
          created_at: '2026-09-14T00:00:00Z',
          undoable: true,
        },
      ],
      next_cursor: null,
    })
    vi.mocked(dashboardsApi.undoDashboardOperation).mockResolvedValue({
      dashboard: dashboard('Status mix', 2),
      operation: {
        id: 'operation-1',
        op_type: 'retitle',
        status: 'undone',
        summary: 'Renamed report to Revenue snapshot.',
        created_at: '2026-09-14T00:00:00Z',
        undoable: false,
        undone_at: '2026-09-14T00:01:00Z',
      },
    })

    render(
      <ReportCanvas
        reportId="report-1"
        conversationId="conversation-1"
        lastOperationId="operation-1"
        selectedTileId={null}
        onSelectTile={vi.fn()}
        onAskAboutTile={vi.fn()}
        onUndo={onUndo}
      />,
    )

    await userEvent.click(await screen.findByRole('button', { name: 'Undo' }))

    expect(dashboardsApi.undoDashboardOperation).toHaveBeenCalledWith(
      'workspace-1',
      'report-1',
      'operation-1',
    )
    expect(onUndo).toHaveBeenCalledWith('operation-1')
  })

  it('keeps the grid visible and reports an Undo failure in the canvas', async () => {
    vi.mocked(dashboardsApi.listDashboardOperations).mockResolvedValue({
      items: [
        {
          id: 'operation-1',
          op_type: 'retitle',
          status: 'applied',
          summary: 'Renamed report.',
          created_at: '2026-09-14T00:00:00Z',
          undoable: true,
        },
      ],
      next_cursor: null,
    })
    vi.mocked(dashboardsApi.undoDashboardOperation).mockRejectedValueOnce(
      new Error('Undo is no longer available.'),
    )
    render(
      <ReportCanvas
        reportId="report-1"
        conversationId="conversation-1"
        lastOperationId={null}
        selectedTileId={null}
        onSelectTile={vi.fn()}
        onAskAboutTile={vi.fn()}
      />,
    )

    await userEvent.click(await screen.findByRole('button', { name: 'Undo' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Undo is no longer available.')
    expect(screen.getByText('Status mix')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Report canvas' })).toBeInTheDocument()
  })

  it('keeps the grid visible and reports a rejected edit request', async () => {
    vi.mocked(conversationsApi.applyConversationEdit).mockRejectedValueOnce(
      new Error('Edit request failed'),
    )
    render(
      <ReportCanvas
        reportId="report-1"
        conversationId="conversation-1"
        lastOperationId={null}
        selectedTileId={null}
        onSelectTile={vi.fn()}
        onAskAboutTile={vi.fn()}
      />,
    )

    await userEvent.click(await screen.findByRole('button', { name: 'Declare filter' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Edit request failed')
    expect(screen.getByText('Status mix')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Report canvas' })).toBeInTheDocument()
  })

  it('keeps reload feedback when a later edit request also fails', async () => {
    vi.mocked(dashboardsApi.getDashboard)
      .mockResolvedValueOnce(dashboard('Status mix', 1))
      .mockRejectedValueOnce(new Error('Metadata unavailable'))
    vi.mocked(conversationsApi.applyConversationEdit).mockRejectedValueOnce(
      new Error('Edit request failed'),
    )
    const props = {
      reportId: 'report-1',
      conversationId: 'conversation-1',
      lastOperationId: null,
      selectedTileId: null,
      onSelectTile: vi.fn(),
      onAskAboutTile: vi.fn(),
    }
    const view = render(<ReportCanvas {...props} refreshRevision={0} />)
    expect(await screen.findByText('Status mix')).toBeInTheDocument()
    view.rerender(<ReportCanvas {...props} refreshRevision={1} />)
    expect(await screen.findByText(/Could not reload this report/)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Declare filter' }))

    expect(await screen.findByText('Edit request failed')).toBeInTheDocument()
    expect(screen.getByText(/Could not reload this report/)).toBeInTheDocument()
  })

  it('reports already-undone operation ids from the server on load', async () => {
    vi.mocked(dashboardsApi.listDashboardOperations).mockResolvedValue({
      items: [
        {
          id: 'operation-1',
          op_type: 'retitle',
          status: 'undone',
          summary: 'Renamed report to Revenue snapshot.',
          created_at: '2026-09-14T00:00:00Z',
          undoable: false,
          undone_at: '2026-09-14T00:01:00Z',
        },
        {
          id: 'operation-2',
          op_type: 'remove_tile',
          status: 'applied',
          summary: 'Removed a tile.',
          created_at: '2026-09-14T00:02:00Z',
          undoable: true,
        },
      ],
      next_cursor: null,
    })
    const onUndoneOperations = vi.fn()

    render(
      <ReportCanvas
        reportId="report-1"
        conversationId="conversation-1"
        lastOperationId={null}
        selectedTileId={null}
        onSelectTile={vi.fn()}
        onAskAboutTile={vi.fn()}
        onUndoneOperations={onUndoneOperations}
      />,
    )

    await screen.findByText('Status mix')
    await waitFor(() => expect(onUndoneOperations).toHaveBeenCalledWith(['operation-1']))
    // The still-undoable operation surfaces as the toolbar's Undo target,
    // not as an already-undone id.
    expect(await screen.findByRole('button', { name: 'Undo' })).toBeInTheDocument()
  })
  // A parent re-render is not a reason to re-read the server. `ReportCanvas`
  // reloads when `refreshRevision` or `lastOperationId` changes; the callback
  // props it also depends on must not drag a fetch along with them. The parent
  // passes these as inline arrows, so every one of its renders — every
  // chat stream update — hands this component new function identities. When those identities reached the load effect, the
  // canvas refetched the whole dashboard on each tick and a simple tile
  // selection cost a full hydration round-trip.
  it('does not refetch the dashboard when only its callback props change identity', async () => {
    const props = {
      reportId: 'report-1',
      conversationId: 'conversation-1',
      lastOperationId: null,
      refreshRevision: 0,
      selectedTileId: null,
    }
    const view = render(
      <ReportCanvas
        {...props}
        onSelectTile={() => {}}
        onAskAboutTile={() => {}}
        onUndoneOperations={() => {}}
      />,
    )

    expect(await screen.findByText('Status mix')).toBeInTheDocument()
    await waitFor(() => expect(dashboardsApi.getDashboard).toHaveBeenCalledTimes(1))

    // Exactly what the parent does on any state change of its own.
    for (let i = 0; i < 3; i += 1) {
      view.rerender(
        <ReportCanvas
          {...props}
          onSelectTile={() => {}}
          onAskAboutTile={() => {}}
          onUndoneOperations={() => {}}
        />,
      )
    }

    await waitFor(() => expect(dashboardsApi.getDashboard).toHaveBeenCalledTimes(1))
    expect(dashboardsApi.listDashboardOperations).toHaveBeenCalledTimes(1)
  })

  // ─── Report views and the Period control (RB-4) ────────────────────────────

  const AUG = {
    period_start: '2026-08-01',
    period_end: '2026-09-01',
    previous_start: '2026-07-01',
    previous_end: '2026-08-01',
  }
  const LAST_MONTH_WINDOW = {
    period_start: '2026-09-01',
    period_end: '2026-10-01',
    previous_start: '2026-08-01',
    previous_end: '2026-09-01',
  }

  function reportView(id: string, title: string, periodApplies: boolean) {
    return {
      ...dashboard(title, 1).layout[0],
      i: id,
      pin_title: title,
      period_applies: periodApplies,
      // The view that follows the period reads the previous one too.
      period_compares: periodApplies,
      period_default: { kind: 'fixed', start: '2026-08-01', end: '2026-09-01' },
      reading_label: { ...AUG, written_at: '2026-09-02T10:00:00+00:00', filters: [] },
      reading: `Reading of ${id}.`,
    }
  }

  function report() {
    return {
      ...dashboard('unused', 1),
      layout: [
        reportView('view-follows', 'Sign-ups', true),
        reportView('view-fixed', 'All-time leaders', false),
        { ...dashboard('Kept answer', 1).layout[0], i: 'kept' },
      ],
      controls: {
        version: 1,
        filters: [],
        period: { kind: 'fixed', start: '2026-08-01', end: '2026-09-01' },
      },
    } as unknown as Awaited<ReturnType<typeof dashboardsApi.getDashboard>>
  }

  function tileAnswer(overrides: Record<string, unknown> = {}) {
    return {
      applied_columns: [],
      not_affected_columns: [],
      period_applies: true,
      date_range_status: 'applied',
      window: AUG,
      reading_label: { ...AUG, filters: [] },
      reading_matches: true,
      ...overrides,
    } as Awaited<ReturnType<typeof dashboardsApi.fetchTileData>>
  }

  function mockReport() {
    vi.mocked(dashboardsApi.getDashboard).mockResolvedValue(report())
    vi.mocked(dashboardsApi.fetchTileData).mockImplementation(async (_w, _d, tileId) =>
      tileAnswer(tileId === 'view-fixed' ? { period_applies: false, window: null } : {}),
    )
  }

  function renderReport() {
    return render(
      <ReportCanvas
        reportId="report-1"
        conversationId="conversation-1"
        lastOperationId={null}
        selectedTileId={null}
        onSelectTile={vi.fn()}
        onAskAboutTile={vi.fn()}
      />,
    )
  }

  it('keeps the August widget out of the July canvas while its first read is pending', async () => {
    const moved = report()
    moved.controls = { version: 1, filters: [], period: { kind: 'fixed', start: '2026-07-01', end: '2026-08-01' } }
    moved.layout = [{ ...moved.layout[0], widget_spec: { widget: 'prose', version: 1, markdown: 'August rows.' } }]
    vi.mocked(dashboardsApi.getDashboard).mockResolvedValue(moved)
    const pending = deferred<dashboardsApi.TileDataResponse>()
    vi.mocked(dashboardsApi.fetchTileData).mockReturnValueOnce(pending.promise)
    renderReport()
    expect(await screen.findByTestId('period-chip')).toHaveTextContent('Jul 2026')
    expect(screen.getByText('Loading selection…')).toBeInTheDocument()
    expect(screen.queryByText('August rows.')).not.toBeInTheDocument()
    await act(async () => { pending.reject(new Error('Offline')) })
    expect(screen.queryByText('Loading selection…')).not.toBeInTheDocument()
    expect(screen.getByText(/Showing the last successful result for Aug 2026/i)).toBeInTheDocument()
    expect(screen.getByText('August rows.')).toBeInTheDocument()
  })

  it('retires a completed read after a period-only conversation edit keeps the same view ID', async () => {
    const old = report()
    old.layout = [old.layout[0]]
    const moved = { ...old, controls: {
      version: 1, filters: [], period: { kind: 'fixed', start: '2026-07-01', end: '2026-08-01' },
    } } as typeof old
    vi.mocked(dashboardsApi.getDashboard).mockResolvedValueOnce(old).mockResolvedValueOnce(moved)
    const pending = deferred<dashboardsApi.TileDataResponse>()
    vi.mocked(dashboardsApi.fetchTileData)
      .mockResolvedValueOnce(tileAnswer({ widget_spec: { widget: 'prose', version: 1, markdown: 'August rows.' } }))
      .mockReturnValueOnce(pending.promise)
    const canvas = (refreshRevision: number) => (
      <ReportCanvas
        reportId="report-1"
        conversationId="conversation-1"
        lastOperationId={null}
        refreshRevision={refreshRevision}
        selectedTileId={null}
        onSelectTile={vi.fn()}
        onAskAboutTile={vi.fn()}
      />
    )
    const view = render(canvas(0))
    expect(await screen.findByText('August rows.')).toBeInTheDocument()
    view.rerender(canvas(1))
    expect(await screen.findByText('Loading selection…')).toBeInTheDocument()
    expect(screen.getByTestId('period-chip')).toHaveTextContent('Jul 2026')
    expect(screen.queryByText('August rows.')).not.toBeInTheDocument()
    await act(async () => { pending.resolve(tileAnswer({
      widget_spec: { widget: 'prose', version: 1, markdown: 'July rows.' },
      window: { period_start: '2026-07-01', period_end: '2026-08-01', previous_start: '2026-06-01', previous_end: '2026-07-01' },
      reading_matches: false,
    })) })
    expect(screen.getByText('July rows.')).toBeInTheDocument()
  })

  it('reads each report view once on load, with no date, so the report’s own period applies', async () => {
    mockReport()
    renderReport()

    await waitFor(() => expect(dashboardsApi.fetchTileData).toHaveBeenCalledTimes(2))
    const calls = vi.mocked(dashboardsApi.fetchTileData).mock.calls
    expect(calls.map((call) => call[2]).sort()).toEqual(['view-fixed', 'view-follows'])
    for (const call of calls) {
      expect(call[3]).toEqual({ filters: [], dateRange: null })
    }
  })

  it('names the period and the previous one on the control', async () => {
    mockReport()
    renderReport()

    expect(await screen.findByText('Aug 2026|Jul 2026|false')).toBeInTheDocument()
  })

  it('names no previous period when no view compares', async () => {
    const noComparison = report()
    noComparison.layout = noComparison.layout.map((tile) => ({ ...tile, period_compares: false }))
    vi.mocked(dashboardsApi.getDashboard).mockResolvedValue(noComparison)
    vi.mocked(dashboardsApi.fetchTileData).mockImplementation(async (_w, _d, tileId) =>
      tileAnswer(tileId === 'view-fixed' ? { period_applies: false, window: null } : {}),
    )
    renderReport()

    expect(await screen.findByText('Aug 2026||false')).toBeInTheDocument()
  })

  it('says "Not filtered by period" on a view without period slots, and only there', async () => {
    mockReport()
    renderReport()

    await waitFor(() =>
      expect(screen.getByTestId('tile-view-fixed')).toHaveTextContent('Not filtered by period'),
    )
    expect(screen.getByTestId('tile-view-follows')).not.toHaveTextContent('Not filtered by period')
    expect(screen.getByTestId('tile-kept')).not.toHaveTextContent('Not filtered by period')
  })

  it('says "Not filtered by Squad: this view sets it" on a view whose own SQL constrains the filtered column', async () => {
    mockReport()
    renderReport()
    await waitFor(() => expect(dashboardsApi.fetchTileData).toHaveBeenCalledTimes(2))
    vi.mocked(dashboardsApi.fetchTileData).mockClear()
    vi.mocked(dashboardsApi.fetchTileData).mockImplementation(async (_w, _d, tileId) =>
      tileId === 'view-follows'
        ? tileAnswer({
            applied_columns: ['squad'],
            not_affected_columns: [],
          })
        : tileAnswer({
            period_applies: tileId !== 'view-fixed',
            window: tileId === 'view-fixed' ? null : AUG,
            not_affected_columns: ['squad'],
            constrained_columns: ['squad'],
          }),
    )

    await userEvent.click(screen.getByRole('button', { name: 'Filter squad' }))

    await waitFor(() =>
      expect(screen.getByTestId('tile-kept')).toHaveTextContent(
        'Not filtered by Squad: this view sets it',
      ),
    )
    // A view the filter narrowed says nothing.
    expect(screen.getByTestId('tile-view-follows')).not.toHaveTextContent('Not filtered by')
    expect(vi.mocked(dashboardsApi.fetchTileData).mock.calls[0][3]).toEqual({
      filters: [{ column: 'squad', values: ['North Hub'], kind: 'multi_select' }],
      dateRange: null,
    })
  })

  it('shows each Reading with what it was written for', async () => {
    mockReport()
    renderReport()

    const reading = await screen.findByText(
      'Reading of view-follows.|Written for Aug 2026 vs Jul 2026 · no population filters',
    )
    expect(reading).toHaveAttribute('data-mismatched', 'false')
    // The Reading arrives with the report; no view is fetched for it.
    expect(pinsApi.getPin).not.toHaveBeenCalled()
  })

  it('re-requests every tile for the chosen period', async () => {
    mockReport()
    renderReport()
    await waitFor(() => expect(dashboardsApi.fetchTileData).toHaveBeenCalledTimes(2))
    vi.mocked(dashboardsApi.fetchTileData).mockClear()
    vi.mocked(dashboardsApi.fetchTileData).mockImplementation(async (_w, _d, tileId) =>
      tileAnswer(
        tileId === 'view-follows'
          ? { window: LAST_MONTH_WINDOW, reading_matches: false }
          : tileId === 'view-fixed'
            ? { period_applies: false, window: null }
            : {},
      ),
    )

    await userEvent.click(screen.getByRole('button', { name: 'Pick last month' }))

    await waitFor(() => expect(dashboardsApi.fetchTileData).toHaveBeenCalledTimes(3))
    const byTile = Object.fromEntries(
      vi.mocked(dashboardsApi.fetchTileData).mock.calls.map((call) => [call[2], call[3]]),
    )
    expect(byTile['view-follows']).toEqual({
      filters: [],
      dateRange: { preset: 'last_month', label: 'Last month' },
    })
    expect(byTile['view-fixed']).not.toHaveProperty('compareTo')
    // The chip follows the window the server answered with, as an override.
    expect(await screen.findByText('Sep 2026|Aug 2026|true')).toBeInTheDocument()
  })

  it('says the Reading was written for a different selection once the period moves', async () => {
    mockReport()
    renderReport()
    await waitFor(() => expect(dashboardsApi.fetchTileData).toHaveBeenCalledTimes(2))
    vi.mocked(dashboardsApi.fetchTileData).mockImplementation(async (_w, _d, tileId) =>
      tileAnswer(
        tileId === 'view-follows'
          ? { window: LAST_MONTH_WINDOW, reading_matches: false }
          : { period_applies: false, window: null },
      ),
    )

    await userEvent.click(screen.getByRole('button', { name: 'Pick last month' }))

    const reading = await screen.findByText(
      'Reading of view-follows.|Written for a different selection: Aug 2026 vs Jul 2026 · no population filters',
    )
    expect(reading).toHaveAttribute('data-mismatched', 'true')
  })

  it('keeps the last successful view and Reading label when a selected-period refresh fails', async () => {
    mockReport()
    vi.mocked(dashboardsApi.fetchTileData).mockImplementation(async (_w, _d, tileId) =>
      tileAnswer(
        tileId === 'view-follows'
          ? {
              widget_spec: { widget: 'prose', version: 1, markdown: 'August rows.' },
              window: AUG,
              reading_label: { ...AUG, filters: [] },
              reading_matches: true,
            }
          : { period_applies: false, window: null },
      ),
    )
    renderReport()
    await waitFor(() =>
      expect(screen.getByTestId('widget-view-follows')).toHaveTextContent('August rows.'),
    )

    vi.mocked(dashboardsApi.fetchTileData).mockImplementation(async (_w, _d, tileId) =>
      tileId === 'view-follows'
        ? ({
            widget_spec: { widget: 'prose', version: 1, markdown: 'Untrusted fallback.' },
            applied_columns: [],
            not_affected_columns: [],
            reason: 'query_failed',
            date_range_status: 'failed',
            period_applies: true,
          } as Awaited<ReturnType<typeof dashboardsApi.fetchTileData>>)
        : tileAnswer(tileId === 'view-fixed' ? { period_applies: false, window: null } : {}),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Pick last month' }))

    expect(await screen.findByText(/Could not refresh orders for Last month/i)).toBeInTheDocument()
    expect(screen.getByText(/Showing the last successful result for Aug 2026/i)).toBeInTheDocument()
    expect(screen.getByTestId('widget-view-follows')).toHaveTextContent('August rows.')
    expect(screen.getByTestId('reading-view-follows')).toHaveTextContent(
      'Written for Aug 2026 vs Jul 2026 · no population filters',
    )
    expect(screen.getByTestId('period-chip')).toHaveTextContent('Last month|')
    expect(screen.getByTestId('tile-view-follows')).toHaveTextContent('Query unavailable')
    expect(screen.queryByText('Untrusted fallback.')).not.toBeInTheDocument()
  })

  it('clears a query failure after the selected period is successfully retried', async () => {
    mockReport()
    vi.mocked(dashboardsApi.fetchTileData).mockImplementation(async (_w, _d, tileId) =>
      tileAnswer(
        tileId === 'view-follows'
          ? {
              widget_spec: { widget: 'prose', version: 1, markdown: 'Last good rows.' },
              window: AUG,
              reading_label: { ...AUG, filters: [] },
              reading_matches: true,
            }
          : { period_applies: false, window: null },
      ),
    )
    renderReport()
    await waitFor(() =>
      expect(screen.getByTestId('widget-view-follows')).toHaveTextContent('Last good rows.'),
    )

    vi.mocked(dashboardsApi.fetchTileData).mockResolvedValue({
      widget_spec: { widget: 'prose', version: 1, markdown: 'Untrusted fallback.' },
      applied_columns: [],
      not_affected_columns: [],
      reason: 'query_failed',
      date_range_status: 'failed',
      period_applies: true,
    } as Awaited<ReturnType<typeof dashboardsApi.fetchTileData>>)
    await userEvent.click(screen.getByRole('button', { name: 'Refresh view-follows' }))
    expect(await screen.findByText(/Could not refresh orders for Aug 2026/i)).toBeInTheDocument()
    expect(dashboardsApi.fetchTileData).toHaveBeenLastCalledWith(
      'workspace-1',
      'report-1',
      'view-follows',
      { filters: [], dateRange: null, forceRefresh: true },
    )

    vi.mocked(dashboardsApi.fetchTileData).mockImplementation(async (_w, _d, tileId) =>
      tileAnswer(
        tileId === 'view-follows'
          ? {
              widget_spec: { widget: 'prose', version: 1, markdown: 'Recovered rows.' },
              window: AUG,
              reading_label: { ...AUG, filters: [] },
              reading_matches: true,
            }
          : { period_applies: false, window: null },
      ),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Refresh view-follows' }))

    await waitFor(() =>
      expect(screen.getByTestId('widget-view-follows')).toHaveTextContent('Recovered rows.'),
    )
    expect(screen.queryByText(/Could not refresh orders/i)).not.toBeInTheDocument()
  })

  it('ignores a delayed failure from an older selection', async () => {
    mockReport()
    vi.mocked(dashboardsApi.fetchTileData).mockImplementation(async (_w, _d, tileId) =>
      tileAnswer(
        tileId === 'view-follows'
          ? {
              widget_spec: { widget: 'prose', version: 1, markdown: 'August rows.' },
              window: AUG,
              reading_label: { ...AUG, filters: [] },
              reading_matches: true,
            }
          : { period_applies: false, window: null },
      ),
    )
    renderReport()
    await waitFor(() =>
      expect(screen.getByTestId('widget-view-follows')).toHaveTextContent('August rows.'),
    )

    const oldSelection = deferred<Awaited<ReturnType<typeof dashboardsApi.fetchTileData>>>()
    vi.mocked(dashboardsApi.fetchTileData).mockImplementation(async (_w, _d, tileId, query) => {
      if (tileId === 'view-follows' && query?.dateRange?.preset === 'last_month') {
        return oldSelection.promise
      }
      return tileAnswer(
        tileId === 'view-follows'
          ? {
              widget_spec: { widget: 'prose', version: 1, markdown: 'Current August rows.' },
              window: AUG,
              reading_label: { ...AUG, filters: [] },
              reading_matches: true,
            }
          : { period_applies: false, window: null },
      )
    })
    await userEvent.click(screen.getByRole('button', { name: 'Pick last month' }))
    await userEvent.click(screen.getByRole('button', { name: 'Reset period' }))
    await waitFor(() =>
      expect(screen.getByTestId('widget-view-follows')).toHaveTextContent('Current August rows.'),
    )

    oldSelection.resolve({
      widget_spec: { widget: 'prose', version: 1, markdown: 'Untrusted old failure payload.' },
      applied_columns: [],
      not_affected_columns: [],
      reason: 'query_failed',
      date_range_status: 'failed',
      period_applies: true,
    } as Awaited<ReturnType<typeof dashboardsApi.fetchTileData>>)

    await waitFor(() => expect(screen.getByText('Aug 2026|Jul 2026|false')).toBeInTheDocument())
    expect(screen.getByTestId('widget-view-follows')).toHaveTextContent('Current August rows.')
    expect(screen.queryByText(/Query unavailable/i)).not.toBeInTheDocument()
    expect(screen.queryByText('Untrusted old failure payload.')).not.toBeInTheDocument()
  })

  it('allows out-of-order refreshes for different tiles to both settle', async () => {
    mockReport()
    const follows = deferred<Awaited<ReturnType<typeof dashboardsApi.fetchTileData>>>()
    const fixed = deferred<Awaited<ReturnType<typeof dashboardsApi.fetchTileData>>>()
    vi.mocked(dashboardsApi.fetchTileData).mockImplementation(async (_w, _d, tileId, query) => {
      if (query?.forceRefresh && tileId === 'view-follows') return follows.promise
      if (query?.forceRefresh && tileId === 'view-fixed') return fixed.promise
      return tileAnswer(tileId === 'view-fixed' ? { period_applies: false, window: null } : {})
    })
    renderReport()
    await waitFor(() => expect(dashboardsApi.fetchTileData).toHaveBeenCalledTimes(2))

    await userEvent.click(screen.getByRole('button', { name: 'Refresh view-follows' }))
    await userEvent.click(screen.getByRole('button', { name: 'Refresh view-fixed' }))
    fixed.resolve({
      applied_columns: [],
      not_affected_columns: [],
      widget_spec: { widget: 'prose', version: 1, markdown: 'Fixed refreshed.' },
      period_applies: false,
      window: null,
    } as Awaited<ReturnType<typeof dashboardsApi.fetchTileData>>)
    await waitFor(() => expect(screen.getByTestId('widget-view-fixed')).toHaveTextContent('Fixed refreshed.'))
    follows.resolve({
      applied_columns: [],
      not_affected_columns: [],
      widget_spec: { widget: 'prose', version: 1, markdown: 'Follows refreshed.' },
      window: AUG,
      reading_label: { ...AUG, filters: [] },
      reading_matches: true,
    } as Awaited<ReturnType<typeof dashboardsApi.fetchTileData>>)
    await waitFor(() => expect(screen.getByTestId('widget-view-follows')).toHaveTextContent('Follows refreshed.'))
  })

  it('keeps only the newest response when the same tile is refreshed twice', async () => {
    mockReport()
    const older = deferred<Awaited<ReturnType<typeof dashboardsApi.fetchTileData>>>()
    let refreshCount = 0
    vi.mocked(dashboardsApi.fetchTileData).mockImplementation(async (_w, _d, tileId, query) => {
      if (query?.forceRefresh && tileId === 'view-follows') {
        refreshCount += 1
        if (refreshCount === 1) return older.promise
        return {
          applied_columns: [],
          not_affected_columns: [],
          widget_spec: { widget: 'prose', version: 1, markdown: 'Newest refreshed.' },
          window: AUG,
          reading_label: { ...AUG, filters: [] },
          reading_matches: true,
        } as Awaited<ReturnType<typeof dashboardsApi.fetchTileData>>
      }
      return tileAnswer(tileId === 'view-fixed' ? { period_applies: false, window: null } : {})
    })
    renderReport()
    await waitFor(() => expect(dashboardsApi.fetchTileData).toHaveBeenCalledTimes(2))

    await userEvent.click(screen.getByRole('button', { name: 'Refresh view-follows' }))
    await userEvent.click(screen.getByRole('button', { name: 'Refresh view-follows' }))
    await waitFor(() => expect(screen.getByTestId('widget-view-follows')).toHaveTextContent('Newest refreshed.'))
    older.resolve({
      applied_columns: [],
      not_affected_columns: [],
      widget_spec: { widget: 'prose', version: 1, markdown: 'Older response.' },
      window: AUG,
      reading_label: { ...AUG, filters: [] },
      reading_matches: true,
    } as Awaited<ReturnType<typeof dashboardsApi.fetchTileData>>)
    await waitFor(() => expect(screen.getByTestId('widget-view-follows')).toHaveTextContent('Newest refreshed.'))
    expect(screen.queryByText('Older response.')).not.toBeInTheDocument()
  })

  it('lets a same-selection tile refresh supersede only that tile in a selection batch', async () => {
    mockReport()
    const batchFollows = deferred<Awaited<ReturnType<typeof dashboardsApi.fetchTileData>>>()
    const batchFixed = deferred<Awaited<ReturnType<typeof dashboardsApi.fetchTileData>>>()
    vi.mocked(dashboardsApi.fetchTileData).mockImplementation(async (_w, _d, tileId, query) => {
      if (query?.forceRefresh && tileId === 'view-follows') {
        return {
          applied_columns: [],
          not_affected_columns: [],
          widget_spec: { widget: 'prose', version: 1, markdown: 'Explicit refresh wins.' },
          window: LAST_MONTH_WINDOW,
          reading_label: { ...LAST_MONTH_WINDOW, filters: [] },
          reading_matches: true,
        } as Awaited<ReturnType<typeof dashboardsApi.fetchTileData>>
      }
      if (query?.dateRange?.preset === 'last_month') {
        return tileId === 'view-follows' ? batchFollows.promise : batchFixed.promise
      }
      return tileAnswer(tileId === 'view-fixed' ? { period_applies: false, window: null } : {})
    })
    renderReport()
    await waitFor(() => expect(dashboardsApi.fetchTileData).toHaveBeenCalledTimes(2))

    await userEvent.click(screen.getByRole('button', { name: 'Pick last month' }))
    await waitFor(() => expect(dashboardsApi.fetchTileData).toHaveBeenCalledTimes(5))
    await userEvent.click(screen.getByRole('button', { name: 'Refresh view-follows' }))
    await waitFor(() => expect(screen.getByTestId('widget-view-follows')).toHaveTextContent('Explicit refresh wins.'))

    batchFixed.resolve({
      applied_columns: [],
      not_affected_columns: [],
      widget_spec: { widget: 'prose', version: 1, markdown: 'Unrelated batch tile.' },
      period_applies: false,
      window: null,
    } as Awaited<ReturnType<typeof dashboardsApi.fetchTileData>>)
    batchFollows.resolve({
      applied_columns: [],
      not_affected_columns: [],
      widget_spec: { widget: 'prose', version: 1, markdown: 'Stale batch result.' },
      window: LAST_MONTH_WINDOW,
      reading_label: { ...LAST_MONTH_WINDOW, filters: [] },
      reading_matches: true,
    } as Awaited<ReturnType<typeof dashboardsApi.fetchTileData>>)

    await waitFor(() => expect(screen.getByTestId('widget-view-fixed')).toHaveTextContent('Unrelated batch tile.'))
    expect(screen.getByTestId('widget-view-follows')).toHaveTextContent('Explicit refresh wins.')
    expect(screen.queryByText('Stale batch result.')).not.toBeInTheDocument()
  })

  it('explains a successful chart without a comparison and clears the note after recovery', async () => {
    mockReport()
    let refreshCount = 0
    vi.mocked(dashboardsApi.fetchTileData).mockImplementation(async (_w, _d, tileId, query) => {
      if (tileId !== 'view-follows') return tileAnswer({ period_applies: false, window: null })
      if (query?.forceRefresh) {
        refreshCount += 1
        return tileAnswer({
          widget_spec: {
            widget: 'prose',
            version: 1,
            markdown: refreshCount === 1 ? 'Chart without comparison.' : 'Recovered comparison.',
          },
          period_compares: refreshCount !== 1,
          comparison_unavailable_reason: refreshCount === 1 ? 'no_valid_baseline' : undefined,
        })
      }
      return tileAnswer({
        widget_spec: { widget: 'prose', version: 1, markdown: 'Initial comparison.' },
        period_compares: true,
      })
    })
    renderReport()
    await waitFor(() =>
      expect(screen.getByTestId('widget-view-follows')).toHaveTextContent('Initial comparison.'),
    )

    await userEvent.click(screen.getByRole('button', { name: 'Refresh view-follows' }))
    expect(await screen.findByText(
      'No valid baseline points were available, so this chart is shown without its comparison.',
    )).toBeInTheDocument()
    expect(screen.getByTestId('widget-view-follows')).toHaveTextContent('Chart without comparison.')
    expect(screen.queryByText('Query unavailable')).not.toBeInTheDocument()
    expect(screen.getByTestId('period-chip')).toHaveTextContent('Aug 2026||false')

    await userEvent.click(screen.getByRole('button', { name: 'Refresh view-follows' }))
    await waitFor(() =>
      expect(screen.getByTestId('widget-view-follows')).toHaveTextContent('Recovered comparison.'),
    )
    expect(screen.queryByText(/No valid baseline points/i)).not.toBeInTheDocument()
    expect(screen.getByTestId('period-chip')).toHaveTextContent('Aug 2026|Jul 2026|false')
  })

  it('updates a Reading for the selection on screen, then reloads the report and its views', async () => {
    mockReport()
    // Each load answers with a fresh snapshot, as the server does.
    vi.mocked(dashboardsApi.getDashboard).mockImplementation(async () => report())
    vi.mocked(dashboardsApi.updateReading).mockResolvedValue({
      title: 'Sign-ups in September',
      reading: 'Sign-ups fell.',
      reading_label: { ...LAST_MONTH_WINDOW, written_at: '2026-10-02T10:00:00+00:00', filters: [] },
      operation_id: 'op-reading',
    })
    renderReport()
    await waitFor(() => expect(dashboardsApi.fetchTileData).toHaveBeenCalledTimes(2))
    await userEvent.click(screen.getByRole('button', { name: 'Pick last month' }))
    await waitFor(() => expect(dashboardsApi.fetchTileData).toHaveBeenCalledTimes(5))
    const loads = vi.mocked(dashboardsApi.getDashboard).mock.calls.length
    vi.mocked(dashboardsApi.fetchTileData).mockClear()

    await userEvent.click(screen.getByRole('button', { name: 'Update reading for view-follows' }))

    await waitFor(() =>
      expect(dashboardsApi.updateReading).toHaveBeenCalledWith(
        'workspace-1',
        'report-1',
        'view-follows',
        {
          filters: [],
          dateRange: { preset: 'last_month', label: 'Last month' },
        },
      ),
    )
    await waitFor(() =>
      expect(vi.mocked(dashboardsApi.getDashboard).mock.calls.length).toBeGreaterThan(loads),
    )
    await waitFor(() => expect(dashboardsApi.fetchTileData).toHaveBeenCalled())
  })

  it('keeps an explicit refresh on just that view through Update reading, until the selection changes', async () => {
    mockReport()
    vi.mocked(dashboardsApi.getDashboard).mockImplementation(async () => report())
    vi.mocked(dashboardsApi.updateReading).mockResolvedValue({
      title: 'Sign-ups', reading: 'Updated.',
      reading_label: { ...AUG, written_at: '2026-10-02T10:00:00+00:00', filters: [] },
      operation_id: 'op-reading',
    })
    const fetchData = vi.mocked(dashboardsApi.fetchTileData)
    fetchData.mockImplementation(async (_w, _d, _id, query) =>
      tileAnswer({
        widget_spec: { widget: 'prose', version: 1, markdown: query?.forceRefresh ? 'Fresh.' : 'Saved.' },
      }),
    )
    renderReport()
    const target = () => screen.getByTestId('widget-view-follows')
    await waitFor(() => expect(target()).toHaveTextContent('Saved.'))
    await userEvent.click(screen.getByRole('button', { name: 'Refresh view-follows' }))
    await waitFor(() => expect(target()).toHaveTextContent('Fresh.'))

    fetchData.mockClear()
    await userEvent.click(screen.getByRole('button', { name: 'Update reading for view-follows' }))
    const fresh = { filters: [], dateRange: null, forceRefresh: true }
    expect(dashboardsApi.updateReading).toHaveBeenCalledWith('workspace-1', 'report-1', 'view-follows', fresh)
    await waitFor(() => expect(fetchData).toHaveBeenCalledTimes(2))
    expect(fetchData).toHaveBeenCalledWith('workspace-1', 'report-1', 'view-follows', fresh)
    expect(fetchData).toHaveBeenCalledWith('workspace-1', 'report-1', 'view-fixed', { filters: [], dateRange: null })
    expect(target()).toHaveTextContent('Fresh.')

    await userEvent.click(screen.getByRole('button', { name: 'Pick last month' }))
    await waitFor(() => expect(target()).toHaveTextContent('Saved.'))
    await userEvent.click(screen.getByRole('button', { name: 'Update reading for view-follows' }))
    expect(dashboardsApi.updateReading).toHaveBeenLastCalledWith('workspace-1', 'report-1', 'view-follows', {
      filters: [], dateRange: { preset: 'last_month', label: 'Last month' },
    })
  })

  it('offers no Update reading to a viewer who cannot edit the report', async () => {
    vi.mocked(dashboardsApi.getDashboard).mockResolvedValue({
      ...report(),
      can_edit: false,
    } as Awaited<ReturnType<typeof dashboardsApi.getDashboard>>)
    vi.mocked(dashboardsApi.fetchTileData).mockImplementation(async () => tileAnswer())
    renderReport()

    await screen.findByText('Sign-ups')
    expect(screen.queryByRole('button', { name: /update reading/i })).not.toBeInTheDocument()
  })

  it('goes back to the report’s own period when the chosen one is reset', async () => {
    mockReport()
    renderReport()
    await waitFor(() => expect(dashboardsApi.fetchTileData).toHaveBeenCalledTimes(2))
    await userEvent.click(screen.getByRole('button', { name: 'Pick last month' }))
    await waitFor(() => expect(dashboardsApi.fetchTileData).toHaveBeenCalledTimes(5))

    await userEvent.click(screen.getByRole('button', { name: 'Reset period' }))

    await waitFor(() => expect(dashboardsApi.fetchTileData).toHaveBeenCalledTimes(8))
    const last = vi.mocked(dashboardsApi.fetchTileData).mock.calls.at(-1)
    expect(last?.[3]).toEqual({ filters: [], dateRange: null })
  })

  it('does not read a tile that is not a report view on load', async () => {
    vi.mocked(dashboardsApi.getDashboard).mockResolvedValue(dashboard('Status mix', 1))
    renderReport()

    await screen.findByText('Status mix')
    expect(dashboardsApi.fetchTileData).not.toHaveBeenCalled()
    expect(pinsApi.getPin).not.toHaveBeenCalled()
  })

  // ─── Publish… toolbar action (P9) ───────────────────────────────────────────
  // Publishing itself has one implementation — the report page's
  // `PublishDialog` — so this toolbar only shows where the report stands and
  // hands off via a plain callback prop rather than routing directly. That
  // keeps this component testable without a `<MemoryRouter>` wrapper, which
  // none of the tests in this file provide.

  it('shows an unpublished draft status and opens publish via the callback prop', async () => {
    const onOpenPublish = vi.fn()
    render(
      <ReportCanvas
        reportId="report-1"
        conversationId="conversation-1"
        lastOperationId={null}
        selectedTileId={null}
        onSelectTile={vi.fn()}
        onAskAboutTile={vi.fn()}
        onManagePublication={vi.fn()}
        onOpenPublish={onOpenPublish}
      />,
    )

    const status = await screen.findByTestId('cv-publication-status')
    expect(screen.queryByRole('button', { name: 'Refresh & history' })).toBeNull()
    expect(status).toHaveTextContent('Draft — not published')
    expect(status).toHaveAttribute('data-tone', 'draft')

    await userEvent.click(screen.getByRole('button', { name: 'Publish…' }))
    expect(onOpenPublish).toHaveBeenCalledTimes(1)
  })

  it('shows Published vN once the report has a clean publication', async () => {
    vi.mocked(dashboardsApi.getDashboard).mockResolvedValue({
      ...dashboard('Status mix', 1),
      published_version: 3,
      has_unpublished_changes: false,
    })

    const manage = vi.fn()
    render(
      <ReportCanvas
        reportId="report-1"
        conversationId="conversation-1"
        lastOperationId={null}
        selectedTileId={null}
        onSelectTile={vi.fn()}
        onAskAboutTile={vi.fn()}
        onManagePublication={manage}
        onOpenPublish={vi.fn()}
      />,
    )

    const status = await screen.findByTestId('cv-publication-status')
    await userEvent.click(screen.getByRole('button', { name: 'Refresh & history' }))
    expect(manage).toHaveBeenCalledOnce()
    expect(status).toHaveTextContent('Published v3')
    expect(status).toHaveAttribute('data-tone', 'published')
  })

  it('shows unpublished changes over a stale publication', async () => {
    vi.mocked(dashboardsApi.getDashboard).mockResolvedValue({
      ...dashboard('Status mix', 2),
      published_version: 3,
      has_unpublished_changes: true,
    })

    render(
      <ReportCanvas
        reportId="report-1"
        conversationId="conversation-1"
        lastOperationId={null}
        selectedTileId={null}
        onSelectTile={vi.fn()}
        onAskAboutTile={vi.fn()}
        onManagePublication={vi.fn()}
        onOpenPublish={vi.fn()}
      />,
    )

    const status = await screen.findByTestId('cv-publication-status')
    expect(status).toHaveTextContent('Unpublished changes')
    expect(status).toHaveAttribute('data-tone', 'unpublished-changes')
  })

  it('shows neither the publication status nor Publish… for a non-editor', async () => {
    vi.mocked(dashboardsApi.getDashboard).mockResolvedValue({
      ...dashboard('Status mix', 1),
      can_edit: false,
      published_version: 1,
    })

    render(
      <ReportCanvas
        reportId="report-1"
        conversationId="conversation-1"
        lastOperationId={null}
        selectedTileId={null}
        onSelectTile={vi.fn()}
        onAskAboutTile={vi.fn()}
        onManagePublication={vi.fn()}
        onOpenPublish={vi.fn()}
      />,
    )

    await screen.findByText('Status mix')
    expect(screen.queryByRole('button', { name: 'Refresh & history' })).toBeNull()
    expect(screen.queryByTestId('cv-publication-status')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Publish…' })).not.toBeInTheDocument()
  })

  it('opens the reader view: published once published, the draft before that', async () => {
    const onOpenView = vi.fn()
    const props = {
      reportId: 'report-1',
      conversationId: 'conversation-1',
      lastOperationId: null,
      selectedTileId: null,
      onSelectTile: vi.fn(),
      onAskAboutTile: vi.fn(),
      onOpenView,
    }
    const { unmount } = render(<ReportCanvas {...props} />)
    await screen.findByTestId('cv-publication-status')
    await userEvent.click(screen.getByRole('button', { name: 'View' }))
    expect(onOpenView).toHaveBeenLastCalledWith('draft')
    unmount()

    vi.mocked(dashboardsApi.getDashboard).mockResolvedValue({
      ...dashboard('Status mix', 1),
      published_version: 3,
    })
    render(<ReportCanvas {...props} />)
    await screen.findByText('Published v3')
    await userEvent.click(screen.getByRole('button', { name: 'View' }))
    expect(onOpenView).toHaveBeenLastCalledWith('published')
  })

  it('offers no reader view to a non-editor', async () => {
    vi.mocked(dashboardsApi.getDashboard).mockResolvedValue({
      ...dashboard('Status mix', 1),
      can_edit: false,
      published_version: 1,
    })
    render(
      <ReportCanvas
        reportId="report-1"
        conversationId="conversation-1"
        lastOperationId={null}
        selectedTileId={null}
        onSelectTile={vi.fn()}
        onAskAboutTile={vi.fn()}
        onOpenView={vi.fn()}
      />,
    )
    await screen.findByText('Status mix')
    expect(screen.queryByRole('button', { name: 'View' })).not.toBeInTheDocument()
  })
})
