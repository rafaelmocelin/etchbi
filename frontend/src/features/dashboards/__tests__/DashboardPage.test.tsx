import { readFileSync } from 'node:fs'
import { useState } from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import {
  MemoryRouter,
  Route,
  Routes,
  useLocation,
} from 'react-router-dom'

import { DashboardPage } from '@/features/dashboards/DashboardPage'
import type {
  HydratedDashboard,
  HydratedLayoutItem,
  ReportVersion,
} from '@/features/dashboards/api'
import * as dashApi from '@/features/dashboards/api'
import * as pinsApi from '@/features/pins/api'
import { WorkspaceSwitchGuardContext, type WorkspaceSwitchGuard } from '@/lib/workspaceSwitchGuard'

async function chooseOption(label: RegExp, optionName: string) {
  await userEvent.click(screen.getByRole('combobox', { name: label }))
  await userEvent.click(await screen.findByRole('option', { name: optionName }))
}

vi.mock('react-grid-layout', () => ({
  WidthProvider: (Comp: React.ComponentType<unknown>) => Comp,
  Responsive: ({
    children,
    onDragStart,
    onDrag,
    onDragStop,
    draggableCancel,
  }: {
    children: React.ReactNode
    onDragStart?: (...args: unknown[]) => void
    onDrag?: (...args: unknown[]) => void
    onDragStop?: (...args: unknown[]) => void
    draggableCancel?: string
  }) => (
    <div
      data-testid="rgl-responsive"
      role="button"
      tabIndex={0}
      onClick={(event) => {
        const target = event.target as HTMLElement
        if (draggableCancel && target.closest(draggableCancel)) {
          return
        }
        const isGrid = event.target === event.currentTarget
        const isDragHandle = !!target.closest('.dashboard-tile-drag-handle, .dashboard-tile-header')
        if (isGrid || isDragHandle) {
          const startLayout = [{ i: 'pin-1', x: 0, y: 0, w: 6, h: 4 }]
          const endLayout = [{ i: 'pin-1', x: 1, y: 0, w: 6, h: 4 }]
          onDragStart?.(startLayout, {}, startLayout[0])
          onDrag?.(endLayout, {}, endLayout[0])
          onDragStop?.(endLayout, {}, endLayout[0])
        }
      }}
      onKeyDown={(event) => {
        const target = event.target as HTMLElement
        if (draggableCancel && target.closest(draggableCancel)) {
          return
        }
        const isGrid = event.target === event.currentTarget
        const isDragHandle = !!target.closest('.dashboard-tile-drag-handle, .dashboard-tile-header')
        if ((isGrid || isDragHandle) && (event.key === 'Enter' || event.key === ' ')) {
          const startLayout = [{ i: 'pin-1', x: 0, y: 0, w: 6, h: 4 }]
          const endLayout = [{ i: 'pin-1', x: 1, y: 0, w: 6, h: 4 }]
          onDragStart?.(startLayout, {}, startLayout[0])
          onDrag?.(endLayout, {}, endLayout[0])
          onDragStop?.(endLayout, {}, endLayout[0])
        }
      }}
    >
      {children}
    </div>
  ),
}))

vi.mock('@/features/dashboards/api', () => ({
  listDashboards: vi.fn(),
  getDashboard: vi.fn(),
  openReportConversation: vi.fn(),
  getDashboardDataset: vi.fn(),
  listReportVersions: vi.fn(),
  getPublishReadiness: vi.fn(),
  publishReport: vi.fn(),
  refreshPublishedReport: vi.fn(),
  updateReportRefreshPolicy: vi.fn(),
  exportDashboardTileCsv: vi.fn(),
  exportPublishedReportPdf: vi.fn(),
  quickTile: vi.fn(),
  getSwapOptions: vi.fn(),
  updateDashboard: vi.fn(),
  updateDashboardVisibility: vi.fn(),
  getDashboardShares: vi.fn(),
  grantDashboardViewer: vi.fn(),
  createDashboardShareLink: vi.fn(),
  revokeDashboardShareLink: vi.fn(),
  revokeDashboardViewer: vi.fn(),
  saveDashboard: vi.fn(),
  softDeleteDashboard: vi.fn(),
  restoreDashboard: vi.fn(),
  restoreReportVersion: vi.fn(),
  reorderTileColumns: vi.fn(),
  swapTileWidget: vi.fn(),
  fetchTileData: vi.fn(),
  fetchFilterValues: vi.fn(),
  updateDashboardControls: vi.fn(),
  streamRebuildTile: vi.fn(() => ({ close: vi.fn() })),
  streamAuthoringPropose: vi.fn(() => ({ close: vi.fn() })),
  streamAuthoringBuild: vi.fn(() => ({ close: vi.fn() })),
  streamAuthoringRefine: vi.fn(() => ({ close: vi.fn() })),
  streamAuthoringAsk: vi.fn(() => ({ close: vi.fn() })),
  pinAuthoringTurn: vi.fn(),
  getAuthoringHistory: vi.fn(),
  listDashboardOperations: vi.fn(),
  undoDashboardOperation: vi.fn(),
  replaceTileFromTurn: vi.fn(),
  openTurnInChat: vi.fn(),
  DashboardsApiError: class DashboardsApiError extends Error {
    status: number
    constructor(status: number, message: string) {
      super(message)
      this.name = 'DashboardsApiError'
      this.status = status
    }
  },
}))

vi.mock('@/features/pins/api', () => ({
  listPins: vi.fn(),
  triggerRefresh: vi.fn(),
}))

// The builder panel polls authoring-pool health on mount; keep it resolved so
// opening the builder in page-level tests doesn't hit a real fetch.
vi.mock('@/lib/api/health', () => ({
  getDegradedStatus: vi.fn().mockResolvedValue({
    degraded: false,
    reason: null,
    failure_rate: {
      degraded: false,
      reason: null,
      attempt_count: 0,
      failure_count: 0,
    },
    authoring_pool: {
      degraded: false,
      availability: 'unknown',
      reason: null,
      pools: [],
    },
  }),
}))

const MOCK_DASHBOARD: HydratedDashboard = {
  id: 'dash-1',
  workspace_id: 'ws-1',
  dataset_id: 'dataset-1',
  title: 'Q1 Revenue',
  visibility: 'dataset',
  layout: [],
  version: 1,
  soft_deleted_at: null,
  created_at: '2026-05-01T00:00:00Z',
  created_by: null,
  can_edit: true,
  can_manage_sharing: false,
}

const MOCK_REPORT_VERSION: ReportVersion = {
  id: 'report-version-1',
  version: 1,
  source_dashboard_version: 1,
  title: 'Q1 Revenue',
  layout: [],
  controls: null,
  tile_snapshots: {},
  acknowledged_gaps: [],
  last_refreshed_at: null,
  last_refresh_error: null,
  refresh_started_at: null,
  published_at: '2026-05-02T00:00:00Z',
  published_by: null,
  is_current: true,
}

const MOCK_TILE: HydratedLayoutItem = {
  i: 'pin-1',
  x: 0,
  y: 0,
  w: 6,
  h: 4,
  pin_unavailable: false,
  pin_title: 'Monthly Revenue',
  pin_result_columns: ['month', 'revenue'],
  widget_spec: { widget: 'prose', version: 1, markdown: 'Monthly revenue summary.' },
  refresh_status: 'ok',
  last_refreshed_at: null,
  last_refresh_error: null,
  drift_status: [],
  widget_override: null,
}

const MOCK_DASHBOARD_WITH_TILE: HydratedDashboard = {
  ...MOCK_DASHBOARD,
  layout: [MOCK_TILE],
}

const RANKED_BREAKDOWN_TILE: HydratedLayoutItem = {
  ...MOCK_TILE,
  pin_result_columns: ['region', 'revenue'],
  widget_spec: {
    widget: 'ranked_breakdown',
    version: 1,
    eyebrow: 'Breakdown',
    title: 'Revenue by region',
    x_label: 'Revenue',
    items: [
      { label: 'North America', value: 1040000 },
      { label: 'EMEA', value: 687000 },
    ],
  },
}

const TABULAR_SWAP_SPEC = {
  widget: 'tabular',
  version: 1,
  eyebrow: 'Breakdown',
  title: 'Revenue by region',
  columns: [
    { key: 'region', label: 'Region', type: 'string' },
    { key: 'revenue', label: 'Revenue', type: 'number' },
  ],
  rows: [
    { region: 'North America', revenue: 1040000 },
    { region: 'EMEA', revenue: 687000 },
  ],
}

const MOCK_DASHBOARD_WITH_RANKED_TILE: HydratedDashboard = {
  ...MOCK_DASHBOARD,
  layout: [RANKED_BREAKDOWN_TILE],
}

const INCOMPATIBLE_FILTER_TILE: HydratedLayoutItem = {
  ...MOCK_TILE,
  i: 'pin-2',
  pin_title: 'Revenue total',
  pin_result_columns: ['revenue'],
  widget_spec: { widget: 'prose', version: 1, markdown: 'Revenue total summary.' },
}

const MOCK_DASHBOARD_WITH_FILTER_MIX: HydratedDashboard = {
  ...MOCK_DASHBOARD,
  layout: [MOCK_TILE, INCOMPATIBLE_FILTER_TILE],
}

const MOCK_DATASET_SUMMARY = {
  table_name: 'Orders',
  semantic_layer: {
    columns: [
      {
        name: 'region',
        enum_values: {
          NA: 'North America',
        },
      },
    ],
  },
}

function dashboardPageTree(
  canEdit = true,
  initialEntry:
    | string
    | { pathname: string; state?: unknown } = '/datasets/dataset-1/reports/dash-1',
  canRefresh = canEdit,
  authorizationVersion = 'v1',
) {
  const dashboardProps = {
    workspaceId: 'ws-1',
    canEdit,
    canRefresh,
    authorizationVersion,
  }
  return (
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route
          path="/datasets/:datasetId/reports/:dashboardId"
          element={<DashboardPage {...dashboardProps} />}
        />
      </Routes>
    </MemoryRouter>
  )
}

function renderDashboardPage(
  canEdit = true,
  initialEntry:
    | string
    | { pathname: string; state?: unknown } = '/datasets/dataset-1/reports/dash-1',
  canRefresh = canEdit,
  authorizationVersion = 'v1',
) {
  return render(dashboardPageTree(canEdit, initialEntry, canRefresh, authorizationVersion))
}

function RouteProbe() {
  const location = useLocation()
  return (
    <output data-testid="route-probe">
      {JSON.stringify({
        pathname: location.pathname,
        search: location.search,
        hash: location.hash,
        state: location.state,
      })}
    </output>
  )
}

function WorkspaceSwitchGuardHarness({ children }: { children: React.ReactNode }) {
  const [guard, setGuard] = useState<WorkspaceSwitchGuard | null>(null)
  return (
    <WorkspaceSwitchGuardContext.Provider value={{ guard, setGuard }}>
      <button type="button" disabled={guard === null} onClick={() => guard?.pause()}>
        Prepare dashboard switch
      </button>
      <button type="button" disabled={guard === null} onClick={() => guard?.resume()}>
        Resume dashboard work
      </button>
      {children}
    </WorkspaceSwitchGuardContext.Provider>
  )
}

function renderDashboardPageWithSwitchGuard() {
  return render(
    <MemoryRouter initialEntries={['/datasets/dataset-1/reports/dash-1']}>
      <WorkspaceSwitchGuardHarness>
        <Routes>
          <Route
            path="/datasets/:datasetId/reports/:dashboardId"
            element={<DashboardPage workspaceId="ws-1" />}
          />
        </Routes>
      </WorkspaceSwitchGuardHarness>
    </MemoryRouter>,
  )
}

describe('DashboardPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(dashApi.openReportConversation).mockRejectedValue(new Error('unavailable'))
    vi.mocked(dashApi.getDashboardDataset).mockResolvedValue(MOCK_DATASET_SUMMARY)
    // Live filter values default to the dataset's enum codes so popover
    // value lists render the same labels the static path used to.
    vi.mocked(dashApi.fetchFilterValues).mockImplementation((_workspaceId, _dashboardId, column) =>
      Promise.resolve({
        column,
        values: column === 'region' ? ['NA'] : [],
        truncated: false,
      }),
    )
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('keeps a file-only installation in the report from both draft preview and edit', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)
    vi.mocked(dashApi.getDashboardDataset).mockResolvedValue({
      ...MOCK_DATASET_SUMMARY, model_setup: 'workspace',
    })
    renderDashboardPage(true, '/datasets/dataset-1/reports/dash-1?view=draft')
    await userEvent.click(await screen.findByTestId('reader-view-edit'))
    expect(await screen.findByTestId('open-publish-dialog')).toBeInTheDocument()
    expect(dashApi.openReportConversation).not.toHaveBeenCalled()
  })

  it('opens an older editable report through its canonical conversation', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)
    vi.mocked(dashApi.openReportConversation).mockResolvedValue('conversation-1')
    render(
      <MemoryRouter initialEntries={['/datasets/dataset-1/reports/dash-1']}>
        <Routes>
          <Route
            path="/datasets/:datasetId/reports/:dashboardId"
            element={<DashboardPage workspaceId="ws-1" />}
          />
          <Route path="/datasets/:datasetId/conversations/:conversationId" element={<RouteProbe />} />
        </Routes>
      </MemoryRouter>,
    )
    expect(await screen.findByTestId('route-probe')).toHaveTextContent(
      '/datasets/dataset-1/conversations/conversation-1',
    )
    expect(dashApi.openReportConversation).toHaveBeenCalledWith('ws-1', 'dash-1')
  })

  it('identifies the working copy on a file Report before and during layout editing', async () => {
    vi.mocked(dashApi.getDashboardDataset).mockResolvedValue({
      ...MOCK_DATASET_SUMMARY, model_setup: 'workspace',
    })
    const fileReport = { ...MOCK_DASHBOARD_WITH_TILE, published_version: 1 }
    vi.mocked(dashApi.getDashboard).mockResolvedValue(fileReport)
    vi.mocked(dashApi.saveDashboard).mockResolvedValue(fileReport)
    renderDashboardPage()
    expect(await screen.findByRole('button', { name: 'Refresh draft' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Refresh published' })).toBeEnabled()
    expect(screen.getByRole('link', { name: 'View published report' })).toHaveAttribute(
      'href', '/datasets/dataset-1/reports/dash-1?view=published',
    )

    await userEvent.click(screen.getByRole('button', { name: 'Edit' }))
    expect(screen.getByText(/editing the draft.*Done/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Refresh draft' })).toBeEnabled()
    expect(screen.queryByRole('link', { name: 'View published report' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Refresh published' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(await screen.findByRole('link', { name: 'View published report' })).toBeVisible()
    expect(dashApi.openReportConversation).not.toHaveBeenCalled()
  })

  it.each([
    ['', null],
    ['?view=published', 2],
    ['?view=draft', 2],
  ] as const)('offers no published management actions in a preview or first draft %s', async (query, version) => {
    vi.mocked(dashApi.getDashboardDataset).mockResolvedValue({
      ...MOCK_DATASET_SUMMARY, model_setup: 'workspace',
    })
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE, published_version: version,
    })
    renderDashboardPage(true, '/datasets/dataset-1/reports/dash-1' + query)
    await screen.findByText('Q1 Revenue')
    expect(screen.queryByRole('link', { name: 'View published report' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Refresh draft' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Refresh published' })).toBeNull()
  })

  it('stays on management and lets the editor check what readers see after refresh', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE, authoring_conversation_id: 'conversation-1', published_version: 1,
    })
    vi.mocked(dashApi.refreshPublishedReport).mockResolvedValue({
      status: 'refreshed', error: null, report: MOCK_REPORT_VERSION,
    })
    renderDashboardPage(true, '/datasets/dataset-1/reports/dash-1?manage=1')
    expect(await screen.findByRole('link', { name: 'View published report' })).toHaveAttribute(
      'href', '/datasets/dataset-1/reports/dash-1?view=published',
    )
    expect(screen.getByRole('button', { name: 'History' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Refresh draft' })).toBeEnabled()
    expect(screen.getByRole('combobox', { name: 'Published refresh schedule' })).toBeEnabled()
    await userEvent.click(screen.getByRole('button', { name: 'Refresh published' }))
    expect(await screen.findByText('Published data refreshed.')).toBeInTheDocument()
    expect(dashApi.refreshPublishedReport).toHaveBeenCalledWith('ws-1', 'dash-1')
    expect(dashApi.openReportConversation).not.toHaveBeenCalled()
  })

  it('keeps management out of reader sessions even with a management link', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD, can_edit: false, published_version: 1,
    })
    renderDashboardPage(false, '/datasets/dataset-1/reports/dash-1?manage=1')
    await screen.findByText('Q1 Revenue')
    expect(screen.queryByRole('button', { name: 'Refresh published' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'History' })).toBeNull()
    expect(screen.queryByRole('link', { name: 'View published report' })).toBeNull()
  })

  it('keeps the publish dialog open when Publish… arrives from the conversation', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)
    vi.mocked(dashApi.openReportConversation).mockResolvedValue('conversation-1')
    mockCleanReadiness()
    render(
      <MemoryRouter initialEntries={['/datasets/dataset-1/reports/dash-1?publish=1']}>
        <Routes>
          <Route
            path="/datasets/:datasetId/reports/:dashboardId"
            element={<DashboardPage workspaceId="ws-1" />}
          />
          <Route path="/datasets/:datasetId/conversations/:conversationId" element={<RouteProbe />} />
        </Routes>
      </MemoryRouter>,
    )
    expect(await screen.findByText('This report is ready to publish.')).toBeInTheDocument()
    expect(screen.queryByTestId('route-probe')).not.toBeInTheDocument()
    expect(dashApi.openReportConversation).not.toHaveBeenCalled()
  })

  it('shows an editor the published report as readers see it', async () => {
    const user = userEvent.setup()
    vi.mocked(dashApi.getDashboard).mockImplementation(async (_ws, _id, options) =>
      options?.source === 'published'
        ? { ...MOCK_DASHBOARD, title: 'Published title', can_edit: false, published_version: 2 }
        : { ...MOCK_DASHBOARD, published_version: 2 },
    )
    vi.mocked(dashApi.openReportConversation).mockResolvedValue('conversation-1')
    render(
      <MemoryRouter initialEntries={['/datasets/dataset-1/reports/dash-1?view=published']}>
        <Routes>
          <Route
            path="/datasets/:datasetId/reports/:dashboardId"
            element={<DashboardPage workspaceId="ws-1" />}
          />
          <Route path="/datasets/:datasetId/conversations/:conversationId" element={<RouteProbe />} />
        </Routes>
      </MemoryRouter>,
    )
    expect(await screen.findByText('Published title')).toBeInTheDocument()
    expect(dashApi.getDashboard).toHaveBeenCalledWith('ws-1', 'dash-1', { source: 'published' })
    const switcher = screen.getByTestId('reader-view-switch')
    expect(within(switcher).getByRole('button', { name: 'Published' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    expect(screen.getByTestId('published-version-pill')).toHaveTextContent('Published v2')
    expect(screen.queryByText('Read-only viewer')).not.toBeInTheDocument()
    expect(screen.queryByTestId('open-publish-dialog')).not.toBeInTheDocument()
    expect(dashApi.openReportConversation).not.toHaveBeenCalled()

    let openConversation: (id: string) => void = () => {}
    vi.mocked(dashApi.openReportConversation).mockReturnValue(
      new Promise((resolve) => {
        openConversation = resolve
      }),
    )
    await user.click(screen.getByTestId('reader-view-edit'))
    // The reader view stays on screen while the conversation is looked up.
    expect(screen.getByTestId('reader-view-edit')).toHaveTextContent('Opening…')
    expect(screen.getByTestId('reader-view-edit')).toBeDisabled()
    expect(screen.getByText('Published title')).toBeInTheDocument()

    await act(async () => openConversation('conversation-1'))
    expect(await screen.findByTestId('route-probe')).toHaveTextContent(
      '/datasets/dataset-1/conversations/conversation-1',
    )
    // Straight to the conversation: the editor's draft report never loaded.
    expect(dashApi.getDashboard).toHaveBeenCalledTimes(1)
  })

  it('brings the Report view a link names into sight, for a reader and for the published preview', async () => {
    const scrolled: string[] = []
    const original = HTMLElement.prototype.scrollIntoView
    HTMLElement.prototype.scrollIntoView = function scrollIntoView(this: HTMLElement) {
      scrolled.push(this.getAttribute('data-grid-item-id') ?? '')
    }
    try {
      vi.mocked(dashApi.getDashboard).mockResolvedValue({
        ...MOCK_DASHBOARD_WITH_TILE,
        can_edit: false,
        published_version: 1,
      })
      renderDashboardPage(false, '/datasets/dataset-1/reports/dash-1?view=published&tile=pin-1')
      await screen.findByText('Monthly revenue summary.')
      await waitFor(() => expect(scrolled).toEqual(['pin-1']))
    } finally {
      HTMLElement.prototype.scrollIntoView = original
    }
  })

  it('falls back to the report page when the conversation cannot be opened', async () => {
    const user = userEvent.setup()
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      can_edit: false,
      published_version: 1,
    })
    render(
      <MemoryRouter initialEntries={['/datasets/dataset-1/reports/dash-1?view=published']}>
        <Routes>
          <Route
            path="/datasets/:datasetId/reports/:dashboardId"
            element={
              <>
                <DashboardPage workspaceId="ws-1" />
                <RouteProbe />
              </>
            }
          />
        </Routes>
      </MemoryRouter>,
    )
    await user.click(await screen.findByTestId('reader-view-edit'))
    await waitFor(() =>
      expect(screen.getByTestId('route-probe')).toHaveTextContent('"search":""'),
    )
    expect(dashApi.openReportConversation).toHaveBeenCalledWith('ws-1', 'dash-1')
  })

  it('previews the draft read-only without leaving for the conversation', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)
    vi.mocked(dashApi.openReportConversation).mockResolvedValue('conversation-1')
    renderDashboardPage(true, '/datasets/dataset-1/reports/dash-1?view=draft')

    expect(await screen.findByText('Q1 Revenue')).toBeInTheDocument()
    expect(dashApi.getDashboard).toHaveBeenCalledWith('ws-1', 'dash-1')
    const switcher = screen.getByTestId('reader-view-switch')
    expect(within(switcher).getByRole('button', { name: 'Draft' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    // Never published: there is no published version to switch to.
    expect(within(switcher).getByRole('button', { name: 'Published' })).toBeDisabled()
    expect(screen.queryByTestId('open-publish-dialog')).not.toBeInTheDocument()
    expect(screen.queryByTestId('dashboard-title-input')).not.toBeInTheDocument()
    expect(dashApi.openReportConversation).not.toHaveBeenCalled()
  })

  it('ignores the reader view for someone who cannot edit', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      can_edit: false,
      published_version: 1,
    })
    renderDashboardPage(false, '/datasets/dataset-1/reports/dash-1?view=draft')

    expect(await screen.findByText('Read-only viewer')).toBeInTheDocument()
    expect(dashApi.getDashboard).toHaveBeenCalledWith('ws-1', 'dash-1')
    expect(screen.queryByTestId('reader-view-switch')).not.toBeInTheDocument()
  })

  it('loads a dashboard and renders the grid', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)

    renderDashboardPage()

    expect(await screen.findByText('Q1 Revenue')).toBeInTheDocument()
    expect(screen.getByTestId('dashboard-grid')).toBeInTheDocument()
    expect(dashApi.getDashboard).toHaveBeenCalledWith('ws-1', 'dash-1')
  })

  function mockCleanReadiness(overrides: Partial<dashApi.PublishReadiness> = {}): void {
    vi.mocked(dashApi.getPublishReadiness).mockResolvedValue({
      dashboard_version: 1,
      can_publish: true,
      blockers: [],
      gaps: [],
      source_outage: { required: false, tile_ids: [], oldest_cached_at: null, max_age_seconds: 0 },
      published_version: null,
      has_unpublished_changes: false,
      draft_changes: [],
      recipe_changes: [],
      title: MOCK_DASHBOARD.title,
      title_accepted: true,
      ...overrides,
    })
  }

  it('offers first publication directly from the draft without publishing on click', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)
    mockCleanReadiness({})
    renderDashboardPage(true, '/datasets/dataset-1/reports/dash-1?view=draft')
    await userEvent.click(await screen.findByRole('button', { name: 'Publish…' }))
    await screen.findByRole('dialog', { name: 'Publish this report' })
    expect(dashApi.publishReport).not.toHaveBeenCalled()
    expect(dashApi.openReportConversation).not.toHaveBeenCalled()
    expect(screen.queryByTestId('dashboard-title-input')).not.toBeInTheDocument()
  })

  it.each(['', '?view=draft', '?manage=1'])(
    'lets an authorized editor share a publication without editing the layout (%s)',
    async (search) => {
      vi.mocked(dashApi.getDashboard).mockResolvedValue({
        ...MOCK_DASHBOARD,
        published_version: 1,
        can_manage_sharing: true,
      })
      vi.mocked(dashApi.getDashboardShares).mockResolvedValue({ viewers: [], links: [] })
      renderDashboardPage(true, '/datasets/dataset-1/reports/dash-1' + search)
      await userEvent.click(await screen.findByRole('button', { name: 'Share' }))
      await screen.findByRole('dialog', { name: /share report/i })
      expect(dashApi.getDashboardShares).toHaveBeenCalledWith('ws-1', 'dash-1')
      expect(screen.queryByTestId('dashboard-title-input')).not.toBeInTheDocument()
      expect(dashApi.createDashboardShareLink).not.toHaveBeenCalled()
      expect(dashApi.updateDashboardVisibility).not.toHaveBeenCalled()
    },
  )

  it.each([
    ['?view=draft', false, true],
    ['?view=draft', true, false],
    ['?view=published', true, true],
    ['?share_token=sample', true, true],
  ] as const)(
    'keeps management controls off restricted previews (%s, %s, %s)',
    async (search, edit, share) => {
      vi.mocked(dashApi.getDashboard).mockResolvedValue({
        ...MOCK_DASHBOARD,
        can_edit: edit,
        published_version: 1,
        can_manage_sharing: share,
      })
      renderDashboardPage(true, '/datasets/dataset-1/reports/dash-1' + search)
      await screen.findByText('Q1 Revenue')
      expect(
        screen.queryByRole('button', { name: /^(Share|Publish…|Republish…)$/ }),
      ).not.toBeInTheDocument()
      expect(dashApi.getDashboardShares).not.toHaveBeenCalled()
    },
  )

  it('opens the publish dialog, checks readiness, and publishes on confirm', async () => {
    vi.mocked(dashApi.getDashboard)
      .mockResolvedValueOnce(MOCK_DASHBOARD)
      .mockResolvedValueOnce({
        ...MOCK_DASHBOARD,
        version: 2,
        published_version: 1,
        published_at: MOCK_REPORT_VERSION.published_at,
        has_unpublished_changes: false,
      })
    mockCleanReadiness()
    vi.mocked(dashApi.publishReport).mockResolvedValue(MOCK_REPORT_VERSION)

    renderDashboardPage()

    await userEvent.click(await screen.findByTestId('open-publish-dialog'))

    await waitFor(() => {
      expect(dashApi.getPublishReadiness).toHaveBeenCalledWith('ws-1', 'dash-1')
    })
    expect(await screen.findByText('This report is ready to publish.')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /^publish$/i }))

    await waitFor(() => {
      expect(dashApi.publishReport).toHaveBeenCalledWith('ws-1', 'dash-1', {
        expected_version: 1,
        acknowledged_gap_keys: [],
        acknowledge_source_outage: false,
      })
    })
    expect(await screen.findByTestId('published-version-pill')).toHaveTextContent('Published v1')
  })

  it('wraps the header actions row instead of relying on horizontal scroll', async () => {
    // At a ~920px viewport, a published editor's full toolbar (status pill,
    // refresh-policy select, Export, Refresh published, History, Republish,
    // Edit with AI, Edit) is wide enough that it must wrap onto a second
    // line — a fixed single row here is what forced the whole page to
    // scroll sideways and pushed Edit/Share off-screen in the live run.
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      published_version: 1,
      published_at: MOCK_REPORT_VERSION.published_at,
      has_unpublished_changes: false,
    })

    renderDashboardPage()

    const publishButton = await screen.findByTestId('open-publish-dialog')
    const actionsRow = publishButton.parentElement
    expect(actionsRow).not.toBeNull()
    expect(actionsRow).toHaveStyle({ flexWrap: 'wrap', maxWidth: '100%' })
    // The row's own container (the header) wraps too, so the actions row
    // and the title never compete for one fixed-width line.
    expect(actionsRow?.parentElement).toHaveStyle({ flexWrap: 'wrap' })
  })

  it('blocks publishing on an unaccepted placeholder title', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)
    mockCleanReadiness({
      can_publish: false,
      title: 'Untitled report',
      title_accepted: false,
      blockers: [
        {
          code: 'title_required',
          tile_id: null,
          tile_title: null,
          message: 'Name this report before publishing.',
        },
      ],
    })

    renderDashboardPage()

    await userEvent.click(await screen.findByTestId('open-publish-dialog'))

    expect(await screen.findByText('Name this report before publishing.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^publish$/i })).toBeDisabled()

    // The field is blank (not the placeholder text itself) — the editor
    // must type a real title, not resubmit "Untitled report".
    expect(screen.getByLabelText('Name this report')).toHaveValue('')
    expect(screen.getByLabelText('Name this report')).toHaveAttribute('placeholder', 'Untitled report')
  })

  it('accepts a suggested title inline, without closing the dialog or navigating away', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)
    const blockedReadiness: dashApi.PublishReadiness = {
      dashboard_version: 1,
      can_publish: false,
      blockers: [
        {
          code: 'title_required',
          tile_id: null,
          tile_title: null,
          message: 'Confirm the report title before publishing.',
        },
      ],
      gaps: [],
      source_outage: { required: false, tile_ids: [], oldest_cached_at: null, max_age_seconds: 0 },
      published_version: null,
      has_unpublished_changes: false,
      draft_changes: [],
      recipe_changes: [],
      title: 'Q1 Revenue',
      title_accepted: false,
    }
    const readyReadiness: dashApi.PublishReadiness = {
      ...blockedReadiness,
      can_publish: true,
      blockers: [],
      title_accepted: true,
    }
    vi.mocked(dashApi.getPublishReadiness)
      .mockResolvedValueOnce(blockedReadiness)
      .mockResolvedValueOnce(readyReadiness)
    vi.mocked(dashApi.updateDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      version: 2,
      title_accepted: true,
    })

    renderDashboardPage()

    await userEvent.click(await screen.findByTestId('open-publish-dialog'))

    expect(
      await screen.findByText('Confirm the report title before publishing.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^publish$/i })).toBeDisabled()
    // A real, non-placeholder title is prefilled — accepting it unchanged is
    // exactly what resubmitting the same title through the editor does.
    expect(screen.getByLabelText('Name this report')).toHaveValue('Q1 Revenue')

    await userEvent.click(screen.getByRole('button', { name: 'Use this title' }))

    await waitFor(() => {
      expect(dashApi.updateDashboard).toHaveBeenCalledWith('ws-1', 'dash-1', {
        title: 'Q1 Revenue',
        expected_version: 1,
      })
    })
    await waitFor(() => {
      expect(dashApi.getPublishReadiness).toHaveBeenCalledTimes(2)
    })

    // The dialog stays open and the blocker clears — no focus jump, no close.
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(
      screen.queryByText('Confirm the report title before publishing.'),
    ).not.toBeInTheDocument()
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^publish$/i })).not.toBeDisabled()
    })
  })

  it('queues a tile refresh for a result_not_current blocker and lets the editor recheck', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(pinsApi.triggerRefresh).mockResolvedValue({ job_id: 'job-1' })
    mockCleanReadiness({
      can_publish: false,
      blockers: [
        {
          code: 'result_not_current',
          tile_id: 'pin-1',
          tile_title: 'Monthly Revenue',
          message: 'This view is showing a stale result.',
        },
      ],
    })

    renderDashboardPage()

    await userEvent.click(await screen.findByTestId('open-publish-dialog'))
    await screen.findByText('This view is showing a stale result.')

    await userEvent.click(screen.getByRole('button', { name: 'Refresh view' }))

    await waitFor(() => {
      expect(pinsApi.triggerRefresh).toHaveBeenCalledWith('ws-1', 'pin-1')
    })
    expect(
      await screen.findByText(/Refresh queued — check back in a moment/),
    ).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Recheck' }))

    await waitFor(() => {
      expect(dashApi.getPublishReadiness).toHaveBeenCalledTimes(2)
    })
  })

  it('requires acknowledging gaps and a source outage before publishing', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)
    mockCleanReadiness({
      can_publish: false,
      gaps: [{ key: 'g1', title: 'Refunds by region', message: 'Could not be built.' }],
      source_outage: {
        required: true,
        tile_ids: ['tile-1'],
        oldest_cached_at: '2026-09-01T00:00:00Z',
        max_age_seconds: 3600,
      },
    })
    vi.mocked(dashApi.publishReport).mockResolvedValue(MOCK_REPORT_VERSION)

    renderDashboardPage()

    await userEvent.click(await screen.findByTestId('open-publish-dialog'))
    await screen.findByText('Refunds by region', { exact: false })

    const publishButton = screen.getByRole('button', { name: /^publish$/i })
    expect(publishButton).toBeDisabled()

    for (const checkbox of screen.getAllByRole('checkbox')) {
      await userEvent.click(checkbox)
    }
    expect(publishButton).toBeEnabled()

    await userEvent.click(publishButton)

    await waitFor(() => {
      expect(dashApi.publishReport).toHaveBeenCalledWith('ws-1', 'dash-1', {
        expected_version: 1,
        acknowledged_gap_keys: ['g1'],
        acknowledge_source_outage: true,
      })
    })
  })

  it('maps a late version-conflict refusal back onto the dialog instead of a generic error', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)
    mockCleanReadiness()
    vi.mocked(dashApi.publishReport).mockRejectedValueOnce(
      new dashApi.DashboardsApiError(409, 'publishReport: 409'),
    )

    renderDashboardPage()

    await userEvent.click(await screen.findByTestId('open-publish-dialog'))
    await screen.findByText('This report is ready to publish.')

    await userEvent.click(screen.getByRole('button', { name: /^publish$/i }))

    expect(await screen.findByText('The draft changed — review again.')).toBeInTheDocument()
    // The dialog re-checks readiness rather than leaving a stale picture up.
    expect(dashApi.getPublishReadiness).toHaveBeenCalledTimes(2)
  })

  it('restores a published version as a new editable draft and offers Undo', async () => {
    const publishedDashboard = {
      ...MOCK_DASHBOARD,
      version: 2,
      published_version: 1,
      published_at: MOCK_REPORT_VERSION.published_at,
      has_unpublished_changes: false,
    }
    vi.mocked(dashApi.getDashboard).mockResolvedValue(publishedDashboard)
    vi.mocked(dashApi.listReportVersions).mockResolvedValue([MOCK_REPORT_VERSION])
    vi.mocked(dashApi.restoreReportVersion).mockResolvedValue({
      ...publishedDashboard,
      version: 3,
      operation_id: 'op-restore-1',
    })
    vi.mocked(dashApi.undoDashboardOperation).mockResolvedValue({
      operation: {
        id: 'op-restore-1',
        op_type: 'restore_report_version',
        status: 'undone',
        summary: 'Undid restore',
        created_at: '2026-05-01T00:00:00Z',
        undoable: false,
      },
      dashboard: { ...publishedDashboard, version: 4 },
    })

    renderDashboardPage()

    await userEvent.click(await screen.findByRole('button', { name: /^history$/i }))
    await userEvent.click(await screen.findByRole('button', { name: /restore as draft/i }))

    await waitFor(() => {
      expect(dashApi.restoreReportVersion).toHaveBeenCalledWith('ws-1', 'dash-1', 1, {
        expected_version: 2,
      })
    })
    expect(await screen.findByTestId('dashboard-title-input')).toHaveValue('Q1 Revenue')

    const undoToast = await screen.findByTestId('restore-undo-toast')
    expect(undoToast).toHaveTextContent('Restored version 1 as the draft.')

    await userEvent.click(within(undoToast).getByRole('button', { name: 'Undo' }))

    await waitFor(() => {
      expect(dashApi.undoDashboardOperation).toHaveBeenCalledWith('ws-1', 'dash-1', 'op-restore-1')
    })
    expect(screen.queryByTestId('restore-undo-toast')).not.toBeInTheDocument()
  })

  it('confirms in-app before restoring over a draft with unpublished changes', async () => {
    const publishedDashboard = {
      ...MOCK_DASHBOARD,
      version: 2,
      published_version: 1,
      published_at: MOCK_REPORT_VERSION.published_at,
      has_unpublished_changes: true,
    }
    vi.mocked(dashApi.getDashboard).mockResolvedValue(publishedDashboard)
    vi.mocked(dashApi.listReportVersions).mockResolvedValue([MOCK_REPORT_VERSION])

    renderDashboardPage()

    await userEvent.click(await screen.findByRole('button', { name: /^history$/i }))
    await userEvent.click(await screen.findByRole('button', { name: /restore as draft/i }))

    // Swaps into an in-app confirmation instead of a native window.confirm
    // (off-brand, and auto-dismissed in embedded browsers).
    expect(await screen.findByText(/replaces your current draft/i)).toBeInTheDocument()
    expect(dashApi.restoreReportVersion).not.toHaveBeenCalled()

    await userEvent.click(await screen.findByRole('button', { name: /^cancel$/i }))

    // Cancelling returns to the plain "Restore as draft" button with no call made.
    expect(await screen.findByRole('button', { name: /restore as draft/i })).toBeInTheDocument()
    expect(dashApi.restoreReportVersion).not.toHaveBeenCalled()
  })

  it('replaces the draft after confirming in-app over unpublished changes', async () => {
    const publishedDashboard = {
      ...MOCK_DASHBOARD,
      version: 2,
      published_version: 1,
      published_at: MOCK_REPORT_VERSION.published_at,
      has_unpublished_changes: true,
    }
    vi.mocked(dashApi.getDashboard).mockResolvedValue(publishedDashboard)
    vi.mocked(dashApi.listReportVersions).mockResolvedValue([MOCK_REPORT_VERSION])
    vi.mocked(dashApi.restoreReportVersion).mockResolvedValue({
      ...publishedDashboard,
      version: 3,
      operation_id: 'op-restore-2',
    })

    renderDashboardPage()

    await userEvent.click(await screen.findByRole('button', { name: /^history$/i }))
    await userEvent.click(await screen.findByRole('button', { name: /restore as draft/i }))
    await userEvent.click(await screen.findByRole('button', { name: /replace draft/i }))

    await waitFor(() => {
      expect(dashApi.restoreReportVersion).toHaveBeenCalledWith('ws-1', 'dash-1', 1, {
        expected_version: 2,
      })
    })
    expect(await screen.findByTestId('restore-undo-toast')).toBeInTheDocument()
  })

  function mockCsvExport(): void {
    vi.mocked(dashApi.exportDashboardTileCsv).mockResolvedValue({
      blob: new Blob(['a,b'], { type: 'text/csv' }),
      filename: 'tile.csv',
    })
    vi.stubGlobal('URL', { ...URL, createObjectURL: vi.fn(() => 'blob:mock'), revokeObjectURL: vi.fn() })
  }

  it('exports the draft by default for an editor with no published version', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])
    mockCsvExport()

    renderDashboardPage()

    await userEvent.click(await screen.findByRole('button', { name: /^export$/i }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /monthly revenue csv$/i }))

    await waitFor(() => {
      expect(dashApi.exportDashboardTileCsv).toHaveBeenCalledWith(
        'ws-1',
        'dash-1',
        'pin-1',
        expect.anything(),
        { source: 'draft' },
      )
    })
  })

  it('offers separate draft/published CSV exports for an editor once the report is published', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      published_version: 1,
    })
    vi.mocked(pinsApi.listPins).mockResolvedValue([])
    mockCsvExport()

    renderDashboardPage()

    await userEvent.click(await screen.findByRole('button', { name: /^export$/i }))
    await userEvent.click(
      await screen.findByRole('menuitem', { name: /monthly revenue csv \(draft\)/i }),
    )

    await waitFor(() => {
      expect(dashApi.exportDashboardTileCsv).toHaveBeenCalledWith(
        'ws-1',
        'dash-1',
        'pin-1',
        expect.anything(),
        { source: 'draft' },
      )
    })

    await userEvent.click(await screen.findByRole('button', { name: /^export$/i }))
    await userEvent.click(
      await screen.findByRole('menuitem', { name: /monthly revenue csv \(published\)/i }),
    )

    await waitFor(() => {
      expect(dashApi.exportDashboardTileCsv).toHaveBeenCalledWith(
        'ws-1',
        'dash-1',
        'pin-1',
        expect.anything(),
        { source: 'published' },
      )
    })
  })

  it('never exports a draft for a viewer, even when asked generically', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      published_version: 1,
      can_edit: false,
    })
    vi.mocked(pinsApi.listPins).mockResolvedValue([])
    mockCsvExport()

    renderDashboardPage(false)

    await userEvent.click(await screen.findByRole('button', { name: /^export$/i }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /monthly revenue csv$/i }))

    await waitFor(() => {
      expect(dashApi.exportDashboardTileCsv).toHaveBeenCalledWith(
        'ws-1',
        'dash-1',
        'pin-1',
        expect.anything(),
        { source: 'published' },
      )
    })
  })

  it('exports published data through the share token and keeps current controls', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      published_version: 1,
      can_edit: false,
    })
    vi.mocked(dashApi.exportPublishedReportPdf).mockResolvedValue({
      blob: new Blob(['%PDF-1.4']),
      filename: 'report.pdf',
    })
    mockCsvExport()

    renderDashboardPage(
      false,
      '/datasets/dataset-1/reports/dash-1?share_token=opaque-token',
      false,
    )

    await screen.findByText('Monthly Revenue')
    await userEvent.click(await screen.findByRole('button', { name: /^export$/i }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /published report pdf/i }))

    await waitFor(() => {
      expect(dashApi.exportPublishedReportPdf).toHaveBeenCalledWith(
        'ws-1',
        'dash-1',
        expect.anything(),
        { shareToken: 'opaque-token' },
      )
    })

    await userEvent.click(await screen.findByRole('button', { name: /^export$/i }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /monthly revenue csv/i }))

    await waitFor(() => {
      expect(dashApi.exportDashboardTileCsv).toHaveBeenCalledWith(
        'ws-1',
        'dash-1',
        'pin-1',
        expect.anything(),
        { source: 'published', shareToken: 'opaque-token' },
      )
    })
  })

  it('retires a viewer report when an export detects a revoked grant', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      published_version: 1,
      can_edit: false,
      is_draft: false,
    })
    vi.mocked(dashApi.exportDashboardTileCsv).mockRejectedValue(
      new dashApi.DashboardsApiError(403, 'exportDashboardTileCsv: 403'),
    )

    renderDashboardPage(false)
    await userEvent.click(await screen.findByRole('button', { name: /^export$/i }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /monthly revenue csv$/i }))

    expect(await screen.findByText("You don't have access to this report.")).toBeInTheDocument()
    expect(screen.queryByText('Monthly Revenue')).not.toBeInTheDocument()
  })

  it('keeps last-good published results visible when a report refresh fails', async () => {
    const publishedDashboard = {
      ...MOCK_DASHBOARD,
      version: 2,
      published_version: 1,
      published_at: MOCK_REPORT_VERSION.published_at,
    }
    vi.mocked(dashApi.getDashboard)
      .mockResolvedValueOnce(publishedDashboard)
      .mockResolvedValueOnce({
        ...publishedDashboard,
        published_refresh_error: 'warehouse unavailable',
      })
    vi.mocked(dashApi.refreshPublishedReport).mockResolvedValue({
      status: 'failed',
      error: 'warehouse unavailable',
      report: { ...MOCK_REPORT_VERSION, last_refresh_error: 'warehouse unavailable' },
    })

    renderDashboardPage()

    await userEvent.click(await screen.findByRole('button', { name: /refresh published/i }))

    await waitFor(() => {
      expect(dashApi.refreshPublishedReport).toHaveBeenCalledWith('ws-1', 'dash-1')
    })
    expect(await screen.findByText('Refresh failed · showing last good')).toBeInTheDocument()
    expect(screen.getByTestId('dashboard-grid')).toBeInTheDocument()
  })

  it('renders breadcrumbs instead of a back-to-dashboards link', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)

    renderDashboardPage()

    expect(await screen.findByText('Q1 Revenue')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Orders' })).toHaveAttribute('href', '/datasets')
    expect(screen.getByText('Reports')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /back to dashboards/i })).not.toBeInTheDocument()
  })

  it('enters edit mode immediately when the route includes edit=1', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])

    renderDashboardPage(true, '/datasets/dataset-1/reports/dash-1?edit=1')

    await screen.findByText('Q1 Revenue')
    expect(await screen.findByRole('button', { name: /^done$/i })).toBeInTheDocument()
  })

  it('soft-deletes and offers restore from the open dashboard', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)
    vi.mocked(dashApi.softDeleteDashboard).mockResolvedValue()

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')

    // Delete is now in the overflow menu inside edit mode
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByRole('button', { name: /more actions/i }))
    await userEvent.click(screen.getByRole('menuitem', { name: /move report to Trash/i }))
    // Confirm in the dialog
    await userEvent.click(await screen.findByRole('button', { name: /^move to trash$/i }))

    await waitFor(() => {
      expect(dashApi.softDeleteDashboard).toHaveBeenCalledWith('ws-1', 'dash-1')
    })
    expect(screen.getByText(/this report is in Trash/i)).toBeInTheDocument()
    expect(screen.queryByTestId('dashboard-grid')).not.toBeInTheDocument()
  })

  it('restores a just-deleted dashboard and shows the grid again', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)
    vi.mocked(dashApi.softDeleteDashboard).mockResolvedValue()
    vi.mocked(dashApi.restoreDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      version: 2,
    })

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')

    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByRole('button', { name: /more actions/i }))
    await userEvent.click(screen.getByRole('menuitem', { name: /move report to Trash/i }))
    await userEvent.click(await screen.findByRole('button', { name: /^move to trash$/i }))

    await userEvent.click(await screen.findByRole('button', { name: 'Restore dashboard' }))

    await waitFor(() => {
      expect(dashApi.restoreDashboard).toHaveBeenCalledWith('ws-1', 'dash-1')
    })
    expect(screen.getByTestId('dashboard-grid')).toBeInTheDocument()
  })

  // ─── Test: edit-mode toggle ──────────────────────────────────────────────────

  it('shows edit-mode controls only when edit mode is active', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')

    // Edit button visible in view mode
    const editBtn = screen.getByRole('button', { name: /^edit$/i })
    expect(editBtn).toBeInTheDocument()


    await userEvent.click(editBtn)

    expect(screen.getByRole('button', { name: /^done$/i })).toBeInTheDocument()
  })

  // ─── Test: viewer read-only pill ─────────────────────────────────────────────

  it('shows read-only viewer pill and no edit toggle for viewer role', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      can_edit: false,
    })

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')

    expect(screen.getByText(/read-only viewer/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^edit$/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /share/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /refresh tiles/i })).not.toBeInTheDocument()
  })

  it('does not expose a failed tile Pin link to a Viewer without pin_create', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      can_edit: false,
      layout: [
        {
          ...MOCK_TILE,
          widget_spec: null,
          refresh_status: 'failed',
          last_refresh_error: 'Source query failed.',
        },
      ],
    })

    renderDashboardPage(false)

    expect(await screen.findByText('Source query failed.')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /open kept answer/i })).not.toBeInTheDocument()
    expect(screen.getByText('Ask a Workspace editor to update the source Kept Answer.')).toBeInTheDocument()
  })

  it('does not expose a failed tile Pin link on a share-link view', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      can_edit: false,
      layout: [
        {
          ...MOCK_TILE,
          widget_spec: null,
          refresh_status: 'failed',
          last_refresh_error: 'Source query failed.',
        },
      ],
    })

    renderDashboardPage(false, '/datasets/dataset-1/reports/dash-1?share_token=abc123', false)

    expect(await screen.findByText('Source query failed.')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /open kept answer/i })).not.toBeInTheDocument()
    expect(screen.getByText('Ask a Workspace editor to update the source Kept Answer.')).toBeInTheDocument()
  })

  it('puts each view\'s Reading behind its info control on a share-link view, flagged when written for another period', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      can_edit: false,
      layout: [
        {
          ...MOCK_TILE,
          period_applies: true,
          period_default: { kind: 'fixed', start: '2026-08-01', end: '2026-09-01' },
          reading: 'July revenue rose 38.7% from June.',
          reading_label: {
            period_start: '2026-07-01',
            period_end: '2026-08-01',
            previous_start: '2026-06-01',
            previous_end: '2026-07-01',
          },
        },
      ],
    })

    renderDashboardPage(false, '/datasets/dataset-1/reports/dash-1?share_token=abc123', false)

    // Nothing under the chart: the Reading is one tap away.
    const trigger = await screen.findByTestId('view-info-trigger')
    expect(screen.queryByText('July revenue rose 38.7% from June.')).not.toBeInTheDocument()
    expect(trigger).toHaveAccessibleName(/written for a different selection/)

    await userEvent.click(trigger)

    expect(await screen.findByText('July revenue rose 38.7% from June.')).toBeInTheDocument()
    expect(
      screen.getByText('Written for a different selection: Jul 2026 vs Jun 2026 · no population filters'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Update reading' })).not.toBeInTheDocument()
  })

  // UX-005 — an invalid, revoked, expired, or deleted-dashboard share denies
  // with a 404 "Dashboard not found", and so does a signed-in visitor who is not
  // a member of the report's workspace. Rendering the page's generic load error
  // for that leaves the viewer with no explanation and no next step: the one
  // terminal state the program says must never dead-end.
  it('names an unavailable share link instead of showing a generic load error', async () => {
    vi.mocked(dashApi.getDashboard).mockRejectedValue(
      new dashApi.DashboardsApiError(404, 'getDashboard: 404'),
    )

    renderDashboardPage(
      false,
      '/datasets/dataset-1/reports/dash-1?share_token=revoked-token',
      false,
    )

    expect(
      await screen.findByRole('heading', { name: 'This shared link is no longer available' }),
    ).toBeInTheDocument()
    expect(
      screen.getByText(/revoked or expired, the report may have been removed, or you may not be a member/i),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /back to datasets/i })).toHaveAttribute(
      'href',
      '/datasets',
    )
    expect(screen.queryByText('Could not load dashboard.')).not.toBeInTheDocument()
    // The surrounding chrome describes a dashboard that is not there: a
    // permanent "Loading report" title, and a breadcrumb naming the parent
    // Dataset to someone who cannot see it. Neither belongs on a terminal state.
    expect(screen.queryByText('Loading report')).not.toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'Breadcrumbs' })).not.toBeInTheDocument()
    expect(screen.queryByText('Read-only viewer')).not.toBeInTheDocument()
  })

  // UX-007 Slice C item 2 — the authenticated 404 used to print a bare crimson
  // "Could not load dashboard." INSIDE the full page chrome: a header whose
  // title resolved to the literal "Loading report", breadcrumbs, and pills
  // describing a dashboard that is not there. It now gets the same terminal
  // treatment the share path already had. This test kept its original purpose
  // — proving the share state does not leak into the authenticated path — in
  // the negative assertion below.
  it('names a missing dashboard on a signed-in 404, without the share state and without chrome', async () => {
    vi.mocked(dashApi.getDashboard).mockRejectedValue(
      new dashApi.DashboardsApiError(404, 'getDashboard: 404'),
    )

    renderDashboardPage(false)

    expect(
      await screen.findByRole('heading', { name: "We couldn't find that report" }),
    ).toBeInTheDocument()
    expect(
      screen.getByText(
        'It may be in Trash, or the link may point at a report in another Workspace.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Go to reports' })).toHaveAttribute(
      'href',
      '/datasets/dataset-1/reports',
    )
    expect(screen.getByRole('link', { name: 'Go to datasets' })).toHaveAttribute(
      'href',
      '/datasets',
    )
    // Found by driving the real app: these rendered as bare `<a>` with no
    // border, background or padding, so the card offered two undifferentiated
    // runs of text where its Dataset Settings twin offers a real button. The
    // whole suite passed anyway, because nothing asserted that a recovery
    // action LOOKS like one. Both links now carry the same outlined action styling the Retry
    // control does.
    for (const label of ['Go to reports', 'Go to datasets']) {
      expect(screen.getByRole('link', { name: label })).toHaveClass('reports-page-load-action')
    }
    const recoveryRule = readFileSync('src/styles/reports-pages.css', 'utf8')
      .match(/\.reports-page-load-action\[class\] \{[^}]*\}/)?.[0]
    expect(recoveryRule).toContain('border-radius:var(--radius)')
    expect(recoveryRule).toContain('background:var(--raised)')
    // A missing dashboard is terminal: nothing to retry.
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
    // The share state must not leak into the authenticated path (the original
    // purpose of this test).
    expect(
      screen.queryByRole('heading', { name: 'This shared link is no longer available' }),
    ).not.toBeInTheDocument()
    expect(screen.queryByText('Could not load dashboard.')).not.toBeInTheDocument()
    // Same chrome assertions the share test makes: none of it belongs on a
    // terminal state.
    expect(screen.queryByText('Loading report')).not.toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'Breadcrumbs' })).not.toBeInTheDocument()
    expect(screen.queryByText('Read-only viewer')).not.toBeInTheDocument()
  })

  it('names a malformed dashboard id on a 422 instead of blaming the data', async () => {
    vi.mocked(dashApi.getDashboard).mockRejectedValue(
      new dashApi.DashboardsApiError(422, 'getDashboard: 422'),
    )

    renderDashboardPage(false)

    expect(
      await screen.findByRole('heading', { name: "That isn't a report address" }),
    ).toBeInTheDocument()
    expect(
      screen.getByText(
        'The id in this link is malformed. Check the link, or pick a report from the list.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Go to reports' })).toHaveAttribute(
      'href',
      '/datasets/dataset-1/reports',
    )
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
    expect(screen.queryByText('Loading report')).not.toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'Breadcrumbs' })).not.toBeInTheDocument()
  })

  it('offers a real retry on a 500 and renders the dashboard once it succeeds', async () => {
    vi.mocked(dashApi.getDashboard)
      .mockRejectedValueOnce(new dashApi.DashboardsApiError(500, 'getDashboard: 500'))
      .mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)

    renderDashboardPage(false)

    expect(
      await screen.findByRole('heading', { name: "We couldn't load this report" }),
    ).toBeInTheDocument()
    expect(screen.queryByText('Loading report')).not.toBeInTheDocument()

    const callsBeforeRetry = vi.mocked(dashApi.getDashboard).mock.calls.length
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))

    await waitFor(() =>
      expect(vi.mocked(dashApi.getDashboard).mock.calls.length).toBeGreaterThan(callsBeforeRetry),
    )
    expect(await screen.findByText('Q1 Revenue')).toBeInTheDocument()
    expect(
      screen.queryByRole('heading', { name: "We couldn't load this report" }),
    ).not.toBeInTheDocument()
  })

  it('treats a dropped socket as retryable rather than a missing dashboard', async () => {
    vi.mocked(dashApi.getDashboard).mockRejectedValue(new TypeError('Failed to fetch'))

    renderDashboardPage(false)

    expect(
      await screen.findByRole('heading', { name: "We couldn't load this report" }),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
    expect(
      screen.queryByRole('heading', { name: "We couldn't find that report" }),
    ).not.toBeInTheDocument()
  })

  // ─── UX-018 Slice B item 3 — a failed RELOAD must not erase the page ──────
  // `loadDashboard` is not only the mount load: a refresh-status poll, a quick
  // tile, a builder completion and the section retry below all reload through
  // it while a fully-rendered dashboard is on screen. The terminal screen is
  // right when there is nothing to preserve; it is destructive when there is.
  //
  // Both tests drive the reload through the section-retry path, which is the
  // only one of the four that a user reaches with a click in this harness
  // (the poll needs timers, the other two need the Add-tile / builder docks).

  /** Revalidate a rendered viewer report when the window regains focus. */
  async function renderAndReloadOnFocus() {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      can_edit: false,
    })
    vi.mocked(pinsApi.listPins).mockResolvedValue([])

    renderDashboardPage(false)

    // The dashboard is fully rendered before anything fails.
    expect(await screen.findByText('Q1 Revenue')).toBeInTheDocument()
    expect(await screen.findByText('Monthly Revenue')).toBeInTheDocument()

    return async function reloadWith(rejection: unknown) {
      // Captured BEFORE the reload: a bare `toHaveBeenCalled()` here would be
      // satisfied by the initial render's own call and would prove nothing
      // about the reload this helper exists to trigger.
      const callsBeforeReload = vi.mocked(dashApi.getDashboard).mock.calls.length
      vi.mocked(dashApi.getDashboard).mockRejectedValue(rejection)
      act(() => window.dispatchEvent(new Event('focus')))
      await waitFor(() =>
        expect(vi.mocked(dashApi.getDashboard).mock.calls.length).toBeGreaterThan(
          callsBeforeReload,
        ),
      )
    }
  }

  it('keeps a rendered dashboard on screen when a reload fails with a 500', async () => {
    const reloadWith = await renderAndReloadOnFocus()

    await reloadWith(new dashApi.DashboardsApiError(500, 'getDashboard: 500'))

    // The failure is reported, but nothing usable was erased.
    expect(
      await screen.findByText(
        'Could not reload this dashboard. Showing the version that last loaded.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByText('Q1 Revenue')).toBeInTheDocument()
    expect(screen.getByText('Monthly Revenue')).toBeInTheDocument()
    expect(
      screen.queryByRole('heading', { name: "We couldn't load this report" }),
    ).not.toBeInTheDocument()
  })

  it('replaces a rendered dashboard when a reload finds it gone', async () => {
    const reloadWith = await renderAndReloadOnFocus()

    await reloadWith(new dashApi.DashboardsApiError(404, 'getDashboard: 404'))

    // Deleted or moved out of the workspace: continuing to show it would lie.
    expect(
      await screen.findByRole('heading', { name: "We couldn't find that report" }),
    ).toBeInTheDocument()
    expect(screen.queryByText('Monthly Revenue')).not.toBeInTheDocument()
    expect(
      screen.queryByText('Could not reload this dashboard. Showing the version that last loaded.'),
    ).not.toBeInTheDocument()
  })

  it('hides Pin-backed controls when a Member can view the Dashboard but not its Dataset', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      can_edit: true,
      layout: [
        {
          ...MOCK_TILE,
          widget_spec: null,
          refresh_status: 'failed',
          last_refresh_error: 'Source query failed.',
        },
      ],
    })
    vi.mocked(dashApi.getDashboardDataset).mockRejectedValue(
      new dashApi.DashboardsApiError(403, 'getDashboardDataset: 403'),
    )

    renderDashboardPage(true, undefined, true)

    expect(await screen.findByText('Source query failed.')).toBeInTheDocument()
    await waitFor(() => {
      expect(dashApi.getDashboardDataset).toHaveBeenCalledWith('ws-1', 'dataset-1')
    })
    expect(screen.queryByRole('button', { name: /refresh tiles/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /open kept answer/i })).not.toBeInTheDocument()
    expect(pinsApi.triggerRefresh).not.toHaveBeenCalled()
  })

  it('does not advertise restore for a deleted read-only dashboard', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      soft_deleted_at: '2026-05-02T00:00:00Z',
      can_edit: false,
    })

    renderDashboardPage()

    expect(await screen.findByLabelText('Deleted report')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /restore dashboard/i })).not.toBeInTheDocument()
  })

  it('retires edit state and revalidates the entity when session edit capability changes', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    const view = renderDashboardPage(true)

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    expect(screen.getByRole('button', { name: 'Done' })).toBeInTheDocument()

    view.rerender(dashboardPageTree(false))
    expect(screen.queryByRole('button', { name: 'Done' })).not.toBeInTheDocument()
    expect(screen.getByText('Read-only viewer')).toBeInTheDocument()

    view.rerender(dashboardPageTree(true))
    await waitFor(() => expect(dashApi.getDashboard).toHaveBeenCalledTimes(3))
    expect(await screen.findByRole('button', { name: /^edit$/i })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Done' })).not.toBeInTheDocument()
  })

  it('revalidates edit access when the session authorization version changes', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    const view = renderDashboardPage(true)

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    expect(screen.getByRole('button', { name: 'Done' })).toBeInTheDocument()

    view.rerender(
      dashboardPageTree(true, '/datasets/dataset-1/reports/dash-1', true, 'v2-member'),
    )

    expect(screen.queryByRole('button', { name: 'Done' })).not.toBeInTheDocument()
    await waitFor(() => expect(dashApi.getDashboard).toHaveBeenCalledTimes(2))
    expect(await screen.findByRole('button', { name: /^edit$/i })).toBeInTheDocument()
  })

  it('ignores an old draft load after edit access is revoked', async () => {
    let resolveOld!: (dashboard: HydratedDashboard) => void
    vi.mocked(dashApi.getDashboard)
      .mockImplementationOnce(
        () => new Promise((resolve) => { resolveOld = resolve }),
      )
      .mockResolvedValueOnce({
        ...MOCK_DASHBOARD_WITH_TILE,
        title: 'Published viewer copy',
        can_edit: false,
        is_draft: false,
      })
    const view = renderDashboardPage(true)
    await waitFor(() => expect(dashApi.getDashboard).toHaveBeenCalledTimes(1))

    view.rerender(dashboardPageTree(false))
    await screen.findByRole('heading', { name: 'Published viewer copy' })
    resolveOld({ ...MOCK_DASHBOARD_WITH_TILE, title: 'Secret draft copy' })
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Published viewer copy' })).toBeInTheDocument()
      expect(screen.queryByText('Secret draft copy')).not.toBeInTheDocument()
    })
  })

  it('shows a calm no-access state on dashboard hydration 403s', async () => {
    vi.mocked(dashApi.getDashboard).mockRejectedValue(
      new dashApi.DashboardsApiError(403, 'getDashboard: 403'),
    )

    renderDashboardPage()

    expect(await screen.findByText("You don't have access to this report.")).toBeInTheDocument()
    expect(screen.queryByTestId('dashboard-grid')).not.toBeInTheDocument()
    expect(screen.queryByText(/could not load dashboard/i)).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Back to datasets' })).toHaveAttribute(
      'href',
      '/datasets',
    )
    expect(dashApi.getDashboardDataset).not.toHaveBeenCalled()
    // UX-007 Slice C item 2 — the copy and the landmark label are pinned (a
    // browser test asserts the same strings), but the state is now terminal:
    // the chrome that described an absent dashboard is gone, and a permission
    // decision the reader cannot change is never offered a Retry.
    expect(screen.getByLabelText('Dashboard access denied')).toBeInTheDocument()
    expect(
      screen.getByText('Ask a report manager to change its visibility or share it with you.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
    expect(screen.queryByText('Loading report')).not.toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'Breadcrumbs' })).not.toBeInTheDocument()
    expect(screen.queryByText('Read-only viewer')).not.toBeInTheDocument()
  })

  it('retires an open viewer report when its grant is revoked in another session', async () => {
    vi.mocked(dashApi.getDashboard)
      .mockResolvedValueOnce({
        ...MOCK_DASHBOARD_WITH_TILE,
        can_edit: false,
        is_draft: false,
      })
      .mockRejectedValue(new dashApi.DashboardsApiError(403, 'getDashboard: 403'))

    renderDashboardPage(false)
    expect(await screen.findByText('Monthly Revenue')).toBeInTheDocument()

    fireEvent.focus(window)

    expect(await screen.findByText("You don't have access to this report.")).toBeInTheDocument()
    expect(screen.queryByText('Monthly Revenue')).not.toBeInTheDocument()
    expect(dashApi.getDashboard).toHaveBeenCalledTimes(2)
  })

  it('shares only with authenticated Dataset members', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      can_manage_sharing: true,
    })
    vi.mocked(dashApi.getDashboardShares).mockResolvedValue({
      viewers: [
        {
          id: 'user-2',
          email: 'viewer@example.com',
          display_name: 'Viewer',
          role: 'viewer',
          has_viewer_grant: false,
        },
      ],
      links: [],
    })
    vi.mocked(dashApi.updateDashboardVisibility).mockResolvedValue({
      ...MOCK_DASHBOARD,
      visibility: 'private',
      version: 2,
      can_manage_sharing: true,
    })
    vi.mocked(dashApi.grantDashboardViewer).mockResolvedValue({
      id: 'user-2',
      email: 'viewer@example.com',
      display_name: 'Viewer',
      role: 'viewer',
      has_viewer_grant: true,
    })
    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByRole('button', { name: /share/i }))

    expect(await screen.findByRole('dialog', { name: /share report/i })).toBeInTheDocument()
    expect(screen.queryByRole('radio', { name: /workspace/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /create link/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /save current view/i })).not.toBeInTheDocument()
    expect(screen.getByText(/publish the report before named viewers can open it/i)).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /members with dataset access can edit/i })).toBeInTheDocument()
    await userEvent.click(screen.getByLabelText(/private/i))
    expect(screen.getByText(/only the creator and admins can edit/i)).toBeInTheDocument()
    expect(screen.getByText(/save changes to apply the selected audience/i)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /save changes/i }))

    await waitFor(() => {
      expect(dashApi.updateDashboardVisibility).toHaveBeenCalledWith('ws-1', 'dash-1', {
        visibility: 'private',
      })
    })

    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: /share report/i })).not.toBeInTheDocument()
    })

    await userEvent.click(screen.getByRole('button', { name: /share/i }))
    await userEvent.click(await screen.findByRole('button', { name: /grant view/i }))

    await waitFor(() => {
      expect(dashApi.grantDashboardViewer).toHaveBeenCalledWith('ws-1', 'dash-1', 'user-2')
    })
    expect(await screen.findByRole('button', { name: /remove grant/i })).toBeInTheDocument()
  })

  it('says who a share link opens for, and offers one only once the report is published', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      can_manage_sharing: true,
    })
    vi.mocked(dashApi.getDashboardShares).mockResolvedValue({ viewers: [], links: [] })
    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByRole('button', { name: /share/i }))

    expect(await screen.findByRole('dialog', { name: /share report/i })).toBeInTheDocument()
    expect(
      screen.getByText('Anyone in your workspace with the link can view the published report.'),
    ).toBeInTheDocument()
    expect(screen.getByText('Publish the report to create a share link.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /create link/i })).not.toBeInTheDocument()
  })

  it('does not claim an empty audience when sharing details are unavailable', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      published_version: 1,
      can_manage_sharing: true,
    })
    vi.mocked(dashApi.getDashboardShares)
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce({
        viewers: [],
        links: [{ id: 'live', created_at: '2026-10-02T10:00:00Z', expires_at: null, share_url: null }],
      })
    const user = userEvent.setup()
    renderDashboardPage()
    await screen.findByText('Q1 Revenue')
    await user.click(screen.getByRole('button', { name: /^edit$/i }))
    await user.click(screen.getByRole('button', { name: /share/i }))
    const dialog = within(await screen.findByRole('dialog', { name: /share report/i }))
    expect(await dialog.findByText(/could not load sharing details/i)).toBeVisible()
    expect(dialog.queryByText('No live share links yet.')).toBeNull()
    expect(dialog.queryByText(/no other members/i)).toBeNull()
    expect(dialog.queryByRole('button', { name: 'Create link' })).toBeNull()
    await user.click(dialog.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText(/one active workspace link/i)).toBeVisible()
    expect(screen.getByText(/no one else is available for a named grant/i)).toBeVisible()
    expect(screen.queryByText(/could not load sharing details/i)).toBeNull()
  })

  it('keeps a paused grant removable and shows pending audience changes separately', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      visibility: 'private',
      published_version: 1,
      can_manage_sharing: true,
    })
    vi.mocked(dashApi.getDashboardShares).mockResolvedValue({
      viewers: [
        {
          id: 'sam',
          email: 'sam@example.test',
          display_name: 'Sam Quinn',
          role: 'viewer',
          has_viewer_grant: true,
          has_dataset_access: false,
        },
        {
          id: 'jules',
          email: 'jules@example.test',
          display_name: 'Jules Fox',
          role: 'member',
          has_viewer_grant: false,
          has_dataset_access: true,
        },
      ],
      links: [{ id: 'active', created_at: '2026-10-02T10:00:00Z', expires_at: null, share_url: null }],
    })
    vi.mocked(dashApi.revokeDashboardViewer)
      .mockRejectedValueOnce(new Error('interrupted'))
      .mockResolvedValueOnce(undefined)
    vi.mocked(dashApi.revokeDashboardShareLink).mockResolvedValue()
    const user = userEvent.setup()
    renderDashboardPage()
    await screen.findByText('Q1 Revenue')
    await user.click(screen.getByRole('button', { name: /^edit$/i }))
    await user.click(screen.getByRole('button', { name: /share/i }))
    const sam = within(await screen.findByRole('group', { name: 'Sam Quinn' }))
    const jules = within(screen.getByRole('group', { name: 'Jules Fox' }))
    expect(sam.getByText(/grant paused/i)).toHaveTextContent(/dataset access returns/i)
    expect(jules.getByText('Can read with a workspace link.')).toBeVisible()
    expect(screen.getByText(/one active workspace link/i)).toBeVisible()
    await user.click(screen.getByRole('radio', { name: /dataset members/i }))
    expect(jules.getByText('Can read with a workspace link.')).toBeVisible()
    expect(jules.getByText(/after saving.*can edit/i)).toBeVisible()
    expect(dashApi.updateDashboardVisibility).not.toHaveBeenCalled()
    await user.click(sam.getByRole('button', { name: 'Remove grant' }))
    expect(await screen.findByText('Could not update viewer grants.')).toBeVisible()
    expect(sam.getByText(/grant paused/i)).toBeVisible()
    await user.click(sam.getByRole('button', { name: 'Remove grant' }))
    expect(dashApi.revokeDashboardViewer).toHaveBeenCalledWith('ws-1', 'dash-1', 'sam')
    expect(screen.queryByRole('group', { name: 'Sam Quinn' })).toBeNull()
    expect(await screen.findByText('Removed the named grant for Sam Quinn.')).toBeVisible()
    expect(screen.getByText(/one active workspace link/i)).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Revoke' }))
    expect(await jules.findByText('No direct access.')).toBeVisible()
    expect(jules.getByText(/after saving.*can edit/i)).toBeVisible()
    expect(screen.queryByText(/active workspace link/i)).toBeNull()
  })

  it('keeps the configured public address when creating a link from another origin', async () => {
    const shareUrl = 'https://team.example.test:8443/datasets/dataset-1/dashboards/dash-1?share_token=tok-1'
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      published_version: 1,
      can_manage_sharing: true,
    })
    vi.mocked(dashApi.getDashboardShares).mockResolvedValue({ viewers: [], links: [] })
    vi.mocked(dashApi.createDashboardShareLink).mockResolvedValue({
      id: 'link-1',
      created_at: '2026-10-02T10:00:00Z',
      expires_at: null,
      share_url: shareUrl,
    })
    vi.mocked(dashApi.revokeDashboardShareLink).mockResolvedValue()
    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByRole('button', { name: /share/i }))
    await userEvent.click(await screen.findByRole('button', { name: /create link/i }))

    expect(dashApi.createDashboardShareLink).toHaveBeenCalledWith('ws-1', 'dash-1')
    expect(
      (await screen.findByLabelText<HTMLInputElement>('Share URL link-1')).value,
    ).toBe(shareUrl)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Copy link' }))
    expect(await navigator.clipboard.readText()).toBe(shareUrl)

    await userEvent.click(screen.getByRole('button', { name: /^revoke$/i }))
    await waitFor(() => {
      expect(dashApi.revokeDashboardShareLink).toHaveBeenCalledWith('ws-1', 'dash-1', 'link-1')
    })
    expect(screen.queryByLabelText('Share URL link-1')).not.toBeInTheDocument()
  })

  it('excludes the report creator from the share dialog viewer-grants list', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      created_by: 'user-1',
      can_manage_sharing: true,
    })
    vi.mocked(dashApi.getDashboardShares).mockResolvedValue({
      viewers: [
        {
          id: 'user-1',
          email: 'creator@example.com',
          display_name: 'Creator',
          role: 'member',
          has_viewer_grant: false,
        },
        {
          id: 'user-2',
          email: 'viewer@example.com',
          display_name: 'Viewer',
          role: 'viewer',
          has_viewer_grant: false,
        },
      ],
      links: [],
    })

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByRole('button', { name: /share/i }))

    expect(await screen.findByText('Viewer')).toBeInTheDocument()
    // The creator already has access — they never appear as a grantable row.
    expect(screen.queryByText('Creator')).not.toBeInTheDocument()
  })

  it('restores saved share-link controls before loading tile data', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      saved_view: {
        version: 1,
        filters: [{ column: 'region', values: ['NA'], kind: 'multi_select' }],
        date_range: {
          preset: 'month_to_date',
          label: 'Month to date',
        },
      },
    })
    vi.mocked(dashApi.fetchTileData).mockResolvedValue({
      widget_spec: {
        widget: 'prose',
        version: 1,
        markdown: 'Saved view monthly revenue summary.',
      },
      applied_columns: ['region'],
      not_affected_columns: [],
    })

    renderDashboardPage(true, '/datasets/dataset-1/reports/dash-1?share_token=abc123')

    await waitFor(() => {
      expect(dashApi.getDashboard).toHaveBeenCalledWith('ws-1', 'dash-1', {
        shareToken: 'abc123',
      })
    })
    await waitFor(() => {
      expect(dashApi.fetchTileData).toHaveBeenCalledWith(
        'ws-1',
        'dash-1',
        'pin-1',
        {
          filters: [{ column: 'region', values: ['NA'], kind: 'multi_select' }],
          dateRange: {
            preset: 'month_to_date',
            label: 'Month to date',
          },
        },
        { shareToken: 'abc123' },
      )
    })
  })

  function renderGroupedReport() {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      layout: [{
        ...MOCK_TILE,
        pin_result_columns: ['region', 'month', 'revenue'],
        breakdown: {
          options: [{ column: 'region' }, { column: 'site_tag' }, { column: 'month' }],
          default: 'region',
        },
      }],
    })
    renderDashboardPage()
    return screen.findByText('Q1 Revenue')
  }

  function groupedResult(markdown: string): dashApi.TileDataResponse {
    return {
      widget_spec: { widget: 'prose', version: 1, markdown },
      applied_columns: [],
      not_affected_columns: [],
    }
  }

  function delayTile() {
    let finish!: (value: dashApi.TileDataResponse) => void
    const pending = new Promise<dashApi.TileDataResponse>((resolve) => { finish = resolve })
    vi.mocked(dashApi.fetchTileData).mockReturnValueOnce(pending)
    return (markdown: string) => act(async () => { finish(groupedResult(markdown)) })
  }

  function movedReport(): HydratedDashboard {
    const period = { kind: 'fixed', start: '2026-07-01', end: '2026-08-01' } as const
    const august = { kind: 'fixed', start: '2026-08-01', end: '2026-09-01' } as const
    return {
      ...MOCK_DASHBOARD,
      can_edit: false,
      controls: { version: 1, filters: [], period },
      layout: [
        { ...MOCK_TILE, period_applies: true, period_default: august },
        { ...MOCK_TILE, i: 'already-july', y: 4, period_applies: true, period_default: period,
          widget_spec: { widget: 'prose', version: 1, markdown: 'Saved for July.' } },
        { ...MOCK_TILE, i: 'fixed', y: 8, period_applies: false, period_default: august,
          widget_spec: { widget: 'prose', version: 1, markdown: 'All orders.' } },
      ],
    }
  }

  it('reads only the view left in August when opening a July publication', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(movedReport())
    const finish = delayTile()
    renderDashboardPage(false, '/datasets/dataset-1/reports/dash-1?share_token=abc123')
    expect(await screen.findByTestId('period-chip')).toHaveTextContent('Jul 2026')
    expect(screen.getByText('Loading selection…')).toBeInTheDocument()
    expect(screen.queryByText('Monthly revenue summary.')).not.toBeInTheDocument()
    expect(screen.getByText('Saved for July.')).toBeInTheDocument()
    expect(screen.getByText('All orders.')).toBeInTheDocument()
    expect(dashApi.fetchTileData).toHaveBeenCalledTimes(1)
    expect(dashApi.fetchTileData).toHaveBeenCalledWith(
      'ws-1', 'dash-1', 'pin-1', { dateRange: null, filters: [] }, { shareToken: 'abc123' },
    )
    await finish('Live July result.')
    expect(await screen.findByText('Live July result.')).toBeInTheDocument()
  })

  it('does not present saved numbers with unverified dates when the new period fails', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(movedReport())
    vi.mocked(dashApi.fetchTileData).mockRejectedValueOnce(new Error('Offline'))
    renderDashboardPage(false)
    expect(await screen.findByText(/could not load this view for the selected period/i)).toBeInTheDocument()
    expect(screen.queryByText('Monthly revenue summary.')).not.toBeInTheDocument()
    expect(screen.queryByText('Loading selection…')).not.toBeInTheDocument()
  })

  it('keeps the latest grouping on screen and in exports when an older read finishes last', async () => {
    await renderGroupedReport()
    mockCsvExport()
    const finishSite = delayTile()
    await chooseOption(/group by/i, 'Site Tag')
    expect(screen.getByText('Loading selection…')).toBeInTheDocument()
    expect(screen.queryByText('Monthly revenue summary.')).not.toBeInTheDocument()

    vi.mocked(dashApi.fetchTileData).mockResolvedValueOnce(groupedResult('By month.'))
    await chooseOption(/group by/i, 'Month')
    expect(await screen.findByText('By month.')).toBeInTheDocument()
    await finishSite('Outdated site data.')
    expect(screen.queryByText('Outdated site data.')).not.toBeInTheDocument()
    expect(screen.getByText('By month.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /^export$/i }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /monthly revenue csv$/i }))
    expect(dashApi.exportDashboardTileCsv).toHaveBeenCalledWith(
      'ws-1', 'dash-1', 'pin-1', { filters: [], dateRange: null },
      { source: 'draft', breakdown: 'month' },
    )
  })

  it('ignores an older period response after a tile has picked its own grouping', async () => {
    await renderGroupedReport()
    const finishPeriod = delayTile()
    await userEvent.click(screen.getByTestId('period-chip'))
    await userEvent.click(screen.getByRole('button', { name: 'Last 30 days' }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))
    expect(screen.queryByText('Monthly revenue summary.')).not.toBeInTheDocument()
    vi.mocked(dashApi.fetchTileData).mockResolvedValueOnce(groupedResult('This period by site.'))
    await chooseOption(/group by/i, 'Site Tag')
    expect(await screen.findByText('This period by site.')).toBeInTheDocument()
    await finishPeriod('This period by region.')
    expect(screen.queryByText('This period by region.')).not.toBeInTheDocument()
    expect(screen.getByText('This period by site.')).toBeInTheDocument()
  })

  it('retires a pending grouping when clearing the filter that scoped it', async () => {
    await renderGroupedReport()
    vi.mocked(dashApi.fetchTileData).mockResolvedValueOnce(groupedResult('Only North America.'))
    await userEvent.click(screen.getByRole('button', { name: /add filter/i }))
    await chooseOption(/filter column/i, 'Region')
    await userEvent.click(await screen.findByRole('checkbox', { name: /north america/i }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))
    expect(await screen.findByText('Only North America.')).toBeInTheDocument()
    const finishFiltered = delayTile()
    await chooseOption(/group by/i, 'Site Tag')
    vi.mocked(dashApi.fetchTileData).mockResolvedValueOnce(groupedResult('All sites.'))
    await userEvent.click(screen.getByRole('button', { name: /remove filter region/i }))
    expect(await screen.findByText('All sites.')).toBeInTheDocument()
    await finishFiltered('Only North American sites.')
    expect(screen.queryByText('Only North American sites.')).not.toBeInTheDocument()
    expect(screen.getByText('All sites.')).toBeInTheDocument()
  })

  it('re-reads a tile for the grouping chosen in its header, leaving other requests alone', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      can_edit: false,
      layout: MOCK_DASHBOARD_WITH_TILE.layout.map((tile) => ({
        ...tile,
        breakdown: {
          options: [{ column: 'region', label: 'Region' }, { column: 'site_tag' }],
          default: 'region',
        },
      })),
    })
    vi.mocked(dashApi.fetchTileData).mockResolvedValue({
      widget_spec: { widget: 'prose', version: 1, markdown: 'Revenue by site.' },
      applied_columns: [],
      not_affected_columns: [],
    })

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    const select = screen.getByRole('combobox', { name: 'Group by' })
    expect(select).toHaveTextContent('Region')
    // The default grouping is sent as the plain request it always was.
    expect(dashApi.fetchTileData).not.toHaveBeenCalledWith(
      'ws-1',
      'dash-1',
      'pin-1',
      expect.anything(),
      expect.objectContaining({ breakdown: expect.anything() }),
    )

    await userEvent.click(select)
    await userEvent.click(await screen.findByRole('option', { name: 'Site Tag' }))

    await waitFor(() => {
      expect(dashApi.fetchTileData).toHaveBeenLastCalledWith(
        'ws-1',
        'dash-1',
        'pin-1',
        { filters: [], dateRange: null },
        { breakdown: 'site_tag' },
      )
    })
    expect(screen.getByRole('combobox', { name: 'Group by' })).toHaveTextContent('Site Tag')
  })

  it('shows no grouping control on a tile that declares no breakdown', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({ ...MOCK_DASHBOARD_WITH_TILE, can_edit: false })
    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    expect(screen.queryByTestId('tile-breakdown-select')).not.toBeInTheDocument()
  })

  it('does not offer a link for an active saved view', async () => {
    const activeSavedView = {
      version: 1 as const,
      filters: [{ column: 'region', values: ['NA'], kind: 'multi_select' as const }],
      date_range: { preset: 'month_to_date', label: 'Month to date' },
    }
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      can_manage_sharing: true,
      saved_view: activeSavedView,
    })
    vi.mocked(dashApi.getDashboardShares).mockResolvedValue({ viewers: [], links: [] })
    vi.mocked(dashApi.fetchTileData).mockResolvedValue({
      widget_spec: {
        widget: 'prose',
        version: 1,
        markdown: 'Saved view monthly revenue summary.',
      },
      applied_columns: ['region'],
      not_affected_columns: [],
    })
    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByRole('button', { name: /share/i }))

    expect(await screen.findByRole('dialog', { name: /share report/i })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /save current view/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /create link/i })).not.toBeInTheDocument()
  })

  it('lets a viewer apply filters locally without showing unsaved changes', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      can_edit: false,
    })
    vi.mocked(dashApi.fetchTileData).mockResolvedValue({
      widget_spec: {
        widget: 'prose',
        version: 1,
        markdown: 'Filtered monthly revenue summary.',
      },
      applied_columns: ['region'],
      not_affected_columns: [],
    })

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')

    await userEvent.click(screen.getByRole('button', { name: /add filter/i }))
    await chooseOption(/filter column/i, 'Region')
    await userEvent.click(await screen.findByRole('checkbox', { name: /north america/i }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    await waitFor(() => {
      expect(dashApi.fetchTileData).toHaveBeenCalledWith(
        'ws-1',
        'dash-1',
        'pin-1',
        expect.objectContaining({
          filters: [{ column: 'region', values: ['NA'], kind: 'multi_select' }],
        }),
      )
    })
    expect(screen.queryByText(/unsaved changes/i)).not.toBeInTheDocument()
  })

  it('queues refresh jobs for every visible tile from the dashboard header', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_FILTER_MIX)
    vi.mocked(pinsApi.triggerRefresh).mockResolvedValue({ job_id: 'job-1' })

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /refresh tiles/i }))

    await waitFor(() => {
      expect(pinsApi.triggerRefresh).toHaveBeenCalledWith('ws-1', 'pin-1')
      expect(pinsApi.triggerRefresh).toHaveBeenCalledWith('ws-1', 'pin-2')
    })
    expect(screen.getByText('Refreshing 2 tiles…')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /refreshing tiles/i })).toBeDisabled()
  })

  it('requires the refresh capability independently from dashboard edit access', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)

    renderDashboardPage(true, '/datasets/dataset-1/reports/dash-1', false)

    await screen.findByText('Q1 Revenue')
    expect(screen.getByRole('button', { name: /^edit$/i })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /refresh tiles/i })).not.toBeInTheDocument()
  })

  it('applies a period from the Period control and says so on a tile that has no date', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      layout: [INCOMPATIBLE_FILTER_TILE],
    })
    vi.mocked(dashApi.fetchTileData).mockResolvedValue({
      widget_spec: {
        widget: 'prose',
        version: 1,
        markdown: 'Revenue total summary.',
      },
      applied_columns: [],
      not_affected_columns: [],
      date_range_status: 'not_affected',
    } as unknown as dashApi.TileDataResponse)

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')

    // The Period control is the bar's only date control: no Date range or
    // Compare chip, and no compare choice in its popover.
    expect(screen.queryByRole('button', { name: /^date range$/i })).not.toBeInTheDocument()
    await userEvent.click(screen.getByTestId('period-chip'))
    expect(screen.getByRole('button', { name: 'Last 30 days' })).toBeInTheDocument()
    expect(screen.queryByText('Compare to')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Last 30 days' }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    await waitFor(() => {
      expect(dashApi.fetchTileData).toHaveBeenCalledWith('ws-1', 'dash-1', 'pin-2', {
        filters: [],
        dateRange: expect.objectContaining({
          preset: 'last_30_days',
          label: 'Last 30 days',
        }),
      })
    })

    expect(screen.getByTestId('period-chip')).toHaveTextContent('Last 30 days')
    expect(screen.getByText('Not affected by Date range')).toBeInTheDocument()
    expect(screen.queryByText(/compare/i)).not.toBeInTheDocument()
  })

  it('says "Not filtered by Region: this view sets it" when a view already constrains the filtered column', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      layout: [{ ...MOCK_TILE, pin_result_columns: ['region', 'month', 'revenue'] }],
    })
    vi.mocked(dashApi.fetchTileData).mockResolvedValue({
      widget_spec: {
        widget: 'prose',
        version: 1,
        markdown: 'North America only.',
      },
      applied_columns: [],
      not_affected_columns: ['region'],
      constrained_columns: ['region'],
      date_range_status: 'not_affected',
    } as unknown as dashApi.TileDataResponse)

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /add filter/i }))
    await chooseOption(/filter column/i, 'Region')
    await userEvent.click(await screen.findByRole('checkbox', { name: /north america/i }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(
      await screen.findByText('Not filtered by Region: this view sets it'),
    ).toBeInTheDocument()
    expect(screen.queryByText(/not affected by region/i)).not.toBeInTheDocument()
  })

  it('says a tile is showing its saved result when the filtered view fails', async () => {
    // The quietest lie the dashboard told. A tile-data request that fails falls
    // back to the pin's saved spec, which is a *different window* from the one
    // the control bar is promising — checkpoint 4 read all-time numbers under
    // "Last 30 days" and nothing on the page admitted the substitution.
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(dashApi.fetchTileData).mockRejectedValue(
      new Error('Unable to connect to the configured database.'),
    )

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByTestId('period-chip'))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(
      await screen.findByText(
        /showing this tile’s saved result — the filtered view could not be loaded/i,
      ),
    ).toBeInTheDocument()
  })

  it('loads a queued file result without asking for another refresh', async () => {
    vi.mocked(dashApi.getDashboard)
      .mockResolvedValueOnce({
        ...MOCK_DASHBOARD_WITH_TILE,
        layout: [{ ...MOCK_TILE, widget_spec: null, refresh_status: 'refreshing' }],
      })
      .mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)

    renderDashboardPage()

    await screen.findByText('Refreshing…')
    await screen.findByText('Monthly revenue summary.', {}, { timeout: 3500 })
    expect(pinsApi.triggerRefresh).not.toHaveBeenCalled()
    expect(dashApi.getDashboard).toHaveBeenCalledTimes(2)
    expect(screen.queryByText('Refreshing…')).not.toBeInTheDocument()
  })

  it('stops re-querying every tile on each refresh-status poll', async () => {
    // One click of "Refresh tiles" polls the dashboard up to six times. The
    // tile-data effect was keyed on the `liveTiles` array, whose identity
    // changes on every one of those reloads, so each tick fired a warehouse
    // query per tile *into a pooler already running the refresh itself*. That
    // is how a button that refreshes a couple of tiles came back reporting
    // "Unable to connect to the configured database", and how the tiles then
    // fell back to their saved all-time results under a thirty-day bar.
    //
    // Held here with tiles that never leave `refreshing`, so every poll runs
    // and none of them has any legitimate reason to re-query.
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      layout: MOCK_DASHBOARD_WITH_TILE.layout.map((tile) => ({
        ...tile,
        refresh_status: 'refreshing' as const,
      })),
    })
    vi.mocked(pinsApi.triggerRefresh).mockResolvedValue({ job_id: 'job-1' })
    vi.mocked(dashApi.fetchTileData).mockResolvedValue({
      widget_spec: { widget: 'prose', version: 1, markdown: 'Filtered.' },
      applied_columns: ['ordered_at'],
      not_affected_columns: [],
      date_range_status: 'applied',
    } as unknown as dashApi.TileDataResponse)

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByTestId('period-chip'))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))
    await waitFor(() => {
      expect(dashApi.fetchTileData).toHaveBeenCalled()
    })
    const afterApply = vi.mocked(dashApi.fetchTileData).mock.calls.length

    await userEvent.click(screen.getByRole('button', { name: /refresh tiles/i }))
    await waitFor(() => {
      expect(pinsApi.triggerRefresh).toHaveBeenCalled()
    })
    // Past the whole 6 × 1500ms poll sequence.
    await waitFor(
      () => {
        expect(vi.mocked(dashApi.getDashboard).mock.calls.length).toBeGreaterThanOrEqual(6)
      },
      { timeout: 12_000 },
    )

    expect(vi.mocked(dashApi.fetchTileData).mock.calls.length).toBe(afterApply)
  }, 20_000)

  it('does not restate the global date filter on an honoring tile (slice #243)', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(dashApi.fetchTileData).mockResolvedValue({
      widget_spec: {
        widget: 'prose',
        version: 1,
        markdown: 'Monthly revenue summary.',
      },
      applied_columns: ['ordered_at'],
      not_affected_columns: [],
      date_range_status: 'applied',
    } as unknown as dashApi.TileDataResponse)

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByTestId('period-chip'))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    await waitFor(() => {
      expect(dashApi.fetchTileData).toHaveBeenCalledWith(
        'ws-1',
        'dash-1',
        'pin-1',
        expect.objectContaining({
          filters: [],
          dateRange: expect.objectContaining({
            preset: 'last_30_days',
            label: 'Last 30 days',
          }),
        }),
      )
    })
    // The control bar owns the active scope; an honoring tile restates nothing,
    // so "Last 30 days" appears once (the control bar), not also on the tile.
    expect(screen.getAllByText('Last 30 days')).toHaveLength(1)
  })

  it('shows a tile-level empty state when filtered results have no rows', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(dashApi.fetchTileData).mockResolvedValue({
      applied_columns: ['ordered_at'],
      not_affected_columns: [],
      date_range_status: 'applied',
      empty_reason: 'No data for selected filters.',
    } as dashApi.TileDataResponse)

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByTestId('period-chip'))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    await waitFor(() => {
      expect(dashApi.fetchTileData).toHaveBeenCalledWith(
        'ws-1',
        'dash-1',
        'pin-1',
        expect.objectContaining({
          filters: [],
          dateRange: expect.objectContaining({
            preset: 'last_30_days',
            label: 'Last 30 days',
          }),
        }),
      )
    })

    expect(screen.getByText('No data for selected filters.')).toBeInTheDocument()
    expect(screen.queryByText('Monthly revenue summary.')).not.toBeInTheDocument()
    // Control bar owns the scope; the honoring tile does not restate it.
    expect(screen.getAllByText('Last 30 days')).toHaveLength(1)
  })

  // ─── Test: layout autosave debounce ─────────────────────────────────────────

  it('debounce-autosaves layout after 800ms on grid change', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])
    vi.mocked(dashApi.saveDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      version: 2,
    })

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')

    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))

    // Simulate layout change (mock RGL fires onLayoutChange on click)
    await userEvent.click(screen.getByTestId('rgl-responsive'))

    // Not saved immediately (debounce pending)
    expect(dashApi.saveDashboard).not.toHaveBeenCalled()

    // Wait for 800ms debounce to fire with real timers
    await waitFor(
      () => {
        expect(dashApi.saveDashboard).toHaveBeenCalledWith(
          'ws-1',
          'dash-1',
          expect.objectContaining({ layout: expect.any(Array) }),
        )
      },
      { timeout: 2000 },
    )
  }, 10000)

  it('flushes a pending debounced autosave on unmount instead of dropping the edit', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])
    vi.mocked(dashApi.saveDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      version: 2,
    })

    const { unmount } = renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    // Fires onLayoutChange, which schedules an 800ms debounced autosave.
    await userEvent.click(screen.getByTestId('rgl-responsive'))

    expect(dashApi.saveDashboard).not.toHaveBeenCalled()

    // Navigate away well inside the debounce window — the pre-fix behavior
    // dropped this edit silently (clearTimeout with no flush).
    unmount()

    await waitFor(() => {
      expect(dashApi.saveDashboard).toHaveBeenCalledWith(
        'ws-1',
        'dash-1',
        expect.objectContaining({ layout: expect.any(Array) }),
      )
    })
  })

  // ─── Test: title joins the autosaved draft ───────────────────────────────────

  it('autosaves a title edit and uses Done only to leave edit mode', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])
    vi.mocked(dashApi.saveDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      title: 'New Title',
      version: 2,
    })

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')

    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))

    // Click the title to edit it
    const titleInput = screen.getByTestId('dashboard-title-input')
    await userEvent.clear(titleInput)
    await userEvent.type(titleInput, 'New Title')

    // Unsaved changes pill appears
    expect(screen.getByText(/unsaved changes/i)).toBeInTheDocument()

    await waitFor(
      () => {
        expect(dashApi.saveDashboard).toHaveBeenCalledWith(
          'ws-1',
          'dash-1',
          expect.objectContaining({ title: 'New Title' }),
        )
      },
      { timeout: 2000 },
    )

    // The autosave response makes the draft clean without an explicit Save.
    await waitFor(() => {
      expect(screen.queryByText(/unsaved changes/i)).not.toBeInTheDocument()
    })

    expect(screen.queryByRole('button', { name: /^save$/i })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /^done$/i }))
    expect(screen.queryByTestId('dashboard-title-input')).not.toBeInTheDocument()
  })

  it('renders the pin headline as a read-only title in view mode', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')

    // The agent-authored headline (ADR 0010) shows on the tile, but there is no
    // rename affordance until the dashboard is in edit mode.
    expect(screen.getByText('Monthly Revenue')).toBeInTheDocument()
    expect(screen.queryByTitle(/rename tile/i)).not.toBeInTheDocument()
  })

  it('renders the pin title as an inline-rename control in edit mode', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))

    const titleButton = await screen.findByTitle(/rename tile/i)
    expect(titleButton).toHaveTextContent('Monthly Revenue')

    // Clicking the title reveals the inline editor.
    await userEvent.click(titleButton)
    expect(screen.getByRole('textbox', { name: /tile title/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /tile options/i })).toBeInTheDocument()
  })

  it('saves a renamed view with this Report and its expected version', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])
    vi.mocked(dashApi.saveDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      version: 2,
    })

    const { unmount } = renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))

    await userEvent.click(await screen.findByTitle(/rename tile/i))
    const input = screen.getByRole('textbox', { name: /tile title/i })
    await userEvent.clear(input)
    await userEvent.type(input, 'Revenue by month{Enter}')

    expect(screen.getByRole('button', { name: 'Revenue by month' })).toBeInTheDocument()
    unmount()
    await waitFor(() => {
      expect(dashApi.saveDashboard).toHaveBeenCalledWith(
        'ws-1',
        'dash-1',
        expect.objectContaining({
          expected_version: MOCK_DASHBOARD_WITH_TILE.version,
          layout: [expect.objectContaining({ i: 'pin-1', pin_title_override: 'Revenue by month' })],
        }),
      )
    })
  })

  it('persists table column order via reorderTileColumns on header drop', async () => {
    const tabularTile: HydratedLayoutItem = {
      ...MOCK_TILE,
      pin_title: 'Operator performance',
      pin_result_columns: ['operator', 'ftds'],
      widget_spec: {
        widget: 'tabular',
        version: 1,
        eyebrow: 'Table',
        title: 'Operators',
        columns: [
          { key: 'operator', label: 'Operator', type: 'string' },
          { key: 'ftds', label: 'FTDs', type: 'number' },
        ],
        rows: [{ operator: 'GSORG', ftds: 12 }],
      },
    }
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      layout: [tabularTile],
    })
    vi.mocked(pinsApi.listPins).mockResolvedValue([])
    vi.mocked(dashApi.reorderTileColumns).mockResolvedValue({
      id: 'pin-1',
      widget_spec: {
        ...tabularTile.widget_spec,
        columns: [
          { key: 'ftds', label: 'FTDs', type: 'number' },
          { key: 'operator', label: 'Operator', type: 'string' },
        ],
      },
    })

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))

    const operatorHeader = await screen.findByRole('button', { name: 'Operator' })
    screen.getAllByRole('columnheader').forEach((header, index) => {
      vi.spyOn(header, 'getBoundingClientRect').mockReturnValue({
        x: index * 80,
        y: 0,
        left: index * 80,
        right: (index + 1) * 80,
        top: 0,
        bottom: 24,
        width: 80,
        height: 24,
        toJSON() {
          return {}
        },
      } as DOMRect)
    })
    fireEvent.pointerDown(operatorHeader, {
      pointerId: 1,
      button: 0,
      clientX: 10,
      clientY: 10,
    })
    fireEvent.pointerMove(operatorHeader, { pointerId: 1, clientX: 30, clientY: 10 })
    fireEvent.pointerMove(operatorHeader, { pointerId: 1, clientX: 120, clientY: 12 })
    fireEvent.pointerUp(operatorHeader, { pointerId: 1, clientX: 120, clientY: 12 })

    await waitFor(() => {
      expect(dashApi.reorderTileColumns).toHaveBeenCalledWith('ws-1', 'pin-1', ['ftds', 'operator'])
    })
    expect(dashApi.saveDashboard).not.toHaveBeenCalled()
    const headers = screen.getAllByRole('columnheader').map((header) => header.textContent)
    expect(headers).toEqual(['FTDs', 'Operator'])
  })

  it('clears filtered tile data when the last filter chip is removed', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      layout: [
        {
          ...MOCK_TILE,
          pin_result_columns: ['region', 'month', 'revenue'],
        },
      ],
    })
    vi.mocked(dashApi.fetchTileData).mockResolvedValue({
      widget_spec: {
        widget: 'prose',
        version: 1,
        markdown: 'Filtered monthly revenue summary.',
      },
      applied_columns: ['region'],
      not_affected_columns: [],
    })

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /add filter/i }))
    await chooseOption(/filter column/i, 'Region')
    await userEvent.click(await screen.findByRole('checkbox', { name: /north america/i }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(await screen.findByText('Filtered monthly revenue summary.')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /remove filter region/i }))

    await waitFor(() => {
      expect(screen.queryByText('Filtered monthly revenue summary.')).not.toBeInTheDocument()
    })
    expect(screen.getByText('Monthly revenue summary.')).toBeInTheDocument()
  })

  it('marks filter edits dirty in edit mode and shows honest per-tile filter pills', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_FILTER_MIX)
    vi.mocked(dashApi.fetchTileData).mockImplementation(async (_ws, _dash, tileId) => {
      if (tileId === 'pin-1') {
        return {
          widget_spec: {
            widget: 'prose',
            version: 1,
            markdown: 'Filtered monthly revenue summary.',
          },
          applied_columns: ['region'],
          not_affected_columns: [],
        }
      }
      return {
        widget_spec: {
          widget: 'prose',
          version: 1,
          markdown: 'Revenue total summary.',
        },
        applied_columns: [],
        not_affected_columns: ['region'],
      }
    })

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByRole('button', { name: /add filter/i }))
    await chooseOption(/filter column/i, 'Region')
    await userEvent.click(await screen.findByRole('checkbox', { name: /north america/i }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    await waitFor(() => {
      expect(dashApi.fetchTileData).toHaveBeenCalledWith(
        'ws-1',
        'dash-1',
        'pin-1',
        expect.objectContaining({
          filters: [{ column: 'region', values: ['NA'], kind: 'multi_select' }],
        }),
      )
      expect(dashApi.fetchTileData).toHaveBeenCalledWith(
        'ws-1',
        'dash-1',
        'pin-2',
        expect.objectContaining({
          filters: [{ column: 'region', values: ['NA'], kind: 'multi_select' }],
        }),
      )
    })
    expect(screen.getByText(/unsaved changes/i)).toBeInTheDocument()
    expect(screen.getByText('Filtered monthly revenue summary.')).toBeInTheDocument()
    // Only the divergence marker renders; the honoring tile no longer restates
    // its applied "NA" value (slice #243).
    expect(screen.getByText(/not affected by region/i)).toBeInTheDocument()
  })

  it('does not mark the dashboard dirty when a multi-select keeps the same values in a new order', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(dashApi.fetchTileData).mockResolvedValue({
      widget_spec: {
        widget: 'prose',
        version: 1,
        markdown: 'Filtered monthly revenue summary.',
      },
      applied_columns: ['region'],
      not_affected_columns: [],
    })
    vi.mocked(dashApi.saveDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      version: 2,
    })

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByRole('button', { name: /add filter/i }))
    await chooseOption(/filter column/i, 'Region')
    await userEvent.click(await screen.findByRole('checkbox', { name: /north america/i }))
    await userEvent.type(screen.getByLabelText(/free filter value/i), 'alpha')
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(screen.getByText(/unsaved changes/i)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /^done$/i }))
    await waitFor(() => {
      expect(dashApi.saveDashboard).toHaveBeenCalledWith(
        'ws-1',
        'dash-1',
        expect.objectContaining({
          expected_version: 1,
        }),
      )
    })
    await waitFor(() => {
      expect(screen.queryByText(/unsaved changes/i)).not.toBeInTheDocument()
    })

    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByRole('button', { name: /add filter/i }))
    await userEvent.click(await screen.findByRole('checkbox', { name: /north america/i }))
    await userEvent.click(await screen.findByRole('checkbox', { name: /north america/i }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(screen.queryByText(/unsaved changes/i)).not.toBeInTheDocument()
  })

  it('hides the preceding result during a filter read without adding an applying pill', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)

    let resolveFetch: (value: dashApi.TileDataResponse) => void = () => {}
    vi.mocked(dashApi.fetchTileData).mockImplementation(
      () =>
        new Promise<dashApi.TileDataResponse>((resolve) => {
          resolveFetch = resolve
        }),
    )

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /add filter/i }))
    await chooseOption(/filter column/i, 'Region')
    await userEvent.click(await screen.findByRole('checkbox', { name: /north america/i }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(screen.getByText('Loading selection…').closest('[aria-busy="true"]')).not.toBeNull()
    expect(screen.queryByText('Monthly revenue summary.')).not.toBeInTheDocument()
    expect(screen.queryByTestId('tile-filter-applying-pulse')).not.toBeInTheDocument()

    resolveFetch({
      widget_spec: {
        widget: 'prose',
        version: 1,
        markdown: 'Filtered monthly revenue summary.',
      },
      applied_columns: ['region'],
      not_affected_columns: [],
    })

    expect(await screen.findByText('Filtered monthly revenue summary.')).toBeInTheDocument()
    expect(screen.queryByText('Loading selection…')).not.toBeInTheDocument()
  })

  it('shows a failed filter chip instead of hanging in applying when tile data fails', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(dashApi.fetchTileData).mockRejectedValue(new Error('boom'))

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /add filter/i }))
    await chooseOption(/filter column/i, 'Region')
    await userEvent.click(await screen.findByRole('checkbox', { name: /north america/i }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    await waitFor(() => {
      expect(screen.getByText('Filter unavailable')).toBeInTheDocument()
    })
    expect(screen.queryByTestId('tile-filter-applying-pulse')).not.toBeInTheDocument()
    expect(screen.getByText('Monthly revenue summary.')).toBeInTheDocument()
  })

  it('keeps successful filtered tiles updated when another tile filter request fails', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_FILTER_MIX)
    vi.mocked(dashApi.fetchTileData).mockImplementation(async (_ws, _dash, tileId) => {
      if (tileId === 'pin-1') {
        return {
          widget_spec: {
            widget: 'prose',
            version: 1,
            markdown: 'Filtered monthly revenue summary.',
          },
          applied_columns: ['region'],
          not_affected_columns: [],
        }
      }
      throw new Error('boom')
    })

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /add filter/i }))
    await chooseOption(/filter column/i, 'Region')
    await userEvent.click(await screen.findByRole('checkbox', { name: /north america/i }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    await waitFor(() => {
      expect(screen.getByText('Filtered monthly revenue summary.')).toBeInTheDocument()
    })
    expect(screen.getAllByText('Filter unavailable')).toHaveLength(1)
  })

  it('renders the Period control and the declared filters immediately on load, and nothing else', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      latest_data_date: '2026-05-15T00:00:00Z',
      controls: {
        version: 1,
        period: { kind: 'preset', preset: 'month_to_date' },
        filters: [{ column: 'region', kind: 'multi_select', depends_on: null }],
      },
    })

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')

    expect(screen.getByText('Region: (All)')).toBeInTheDocument()
    expect(screen.getByTestId('period-chip')).toHaveTextContent('Month to date')
    expect(screen.getByRole('button', { name: 'Add filter' })).toBeInTheDocument()
    // No Parameter, By or compare control, and no second date control.
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^date range$/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^compare/i })).not.toBeInTheDocument()
  })

  // ─── Phase 15 slice 4: live filter values + declared cascading ──────────────

  it('narrows live filter values by the declared cascading parent', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      controls: {
        version: 1,
        filters: [
          { column: 'region', kind: 'multi_select', depends_on: null },
          { column: 'city', kind: 'multi_select', depends_on: 'region' },
        ],
      },
    })
    vi.mocked(dashApi.getDashboardDataset).mockResolvedValue({
      table_name: 'Orders',
      semantic_layer: {
        columns: [
          { name: 'region', enum_values: { NA: 'North America' } },
          { name: 'city', enum_values: {} },
        ],
      },
    })
    vi.mocked(dashApi.fetchFilterValues).mockImplementation(
      (_workspaceId, _dashboardId, column, upstream) => {
        if (column === 'region') {
          return Promise.resolve({ column, values: ['NA'], truncated: false })
        }
        const narrowed = upstream.some(
          (filter) => filter.column === 'region' && filter.values.includes('NA'),
        )
        return Promise.resolve({
          column,
          values: narrowed ? ['Toronto'] : ['Toronto', 'Lisbon'],
          truncated: false,
        })
      },
    )
    vi.mocked(dashApi.fetchTileData).mockResolvedValue({
      widget_spec: { widget: 'prose', version: 1, markdown: 'Filtered.' },
      applied_columns: ['region'],
      not_affected_columns: [],
    })

    renderDashboardPage()
    await screen.findByText('Q1 Revenue')

    // Apply the parent (Region) selection first.
    await userEvent.click(screen.getByRole('button', { name: /filter by region/i }))
    await userEvent.click(await screen.findByRole('checkbox', { name: /north america/i }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))
    await screen.findByText('Region: NA')

    // The child (City) value list is narrowed by the active parent selection.
    await userEvent.click(screen.getByRole('button', { name: /filter by city/i }))

    expect(await screen.findByRole('checkbox', { name: 'Toronto' })).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: 'Lisbon' })).not.toBeInTheDocument()
    await waitFor(() => {
      expect(dashApi.fetchFilterValues).toHaveBeenCalledWith(
        'ws-1',
        'dash-1',
        'city',
        [{ column: 'region', values: ['NA'], kind: 'multi_select' }],
        { shareToken: null },
      )
    })
  })

  it('clears a stale child selection when the parent selection changes', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      controls: {
        version: 1,
        filters: [
          { column: 'region', kind: 'multi_select', depends_on: null },
          { column: 'city', kind: 'multi_select', depends_on: 'region' },
        ],
      },
    })
    vi.mocked(dashApi.getDashboardDataset).mockResolvedValue({
      table_name: 'Orders',
      semantic_layer: {
        columns: [
          { name: 'region', enum_values: { NA: 'North America', EU: 'Europe' } },
          { name: 'city', enum_values: {} },
        ],
      },
    })
    vi.mocked(dashApi.fetchFilterValues).mockImplementation((_workspaceId, _dashboardId, column) =>
      Promise.resolve({
        column,
        values: column === 'region' ? ['NA', 'EU'] : ['Toronto'],
        truncated: false,
      }),
    )
    vi.mocked(dashApi.fetchTileData).mockResolvedValue({
      widget_spec: { widget: 'prose', version: 1, markdown: 'Filtered.' },
      applied_columns: ['region'],
      not_affected_columns: [],
    })

    renderDashboardPage()
    await screen.findByText('Q1 Revenue')

    await userEvent.click(screen.getByRole('button', { name: /filter by region/i }))
    await userEvent.click(await screen.findByRole('checkbox', { name: /north america/i }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))
    await screen.findByText('Region: NA')

    await userEvent.click(screen.getByRole('button', { name: /filter by city/i }))
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Toronto' }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))
    await screen.findByText('City: Toronto')

    // Switching the parent selection drops the now-out-of-scope child chip.
    await userEvent.click(screen.getByRole('button', { name: /filter by region/i }))
    await userEvent.click(await screen.findByRole('checkbox', { name: /europe/i }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    await screen.findByText('Region: NA, EU')
    expect(screen.queryByText('City: Toronto')).not.toBeInTheDocument()
  })

  it('persists a declared cascade from the popover in edit mode', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(dashApi.getDashboardDataset).mockResolvedValue({
      table_name: 'Orders',
      semantic_layer: {
        columns: [
          { name: 'region', enum_values: { NA: 'North America' } },
          { name: 'city', enum_values: {} },
        ],
      },
    })
    vi.mocked(dashApi.updateDashboardControls).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      version: 2,
      controls: {
        version: 1,
        filters: [
          { column: 'region', kind: 'multi_select', depends_on: null },
          { column: 'city', kind: 'multi_select', depends_on: 'region' },
        ],
      },
    })
    vi.mocked(dashApi.fetchTileData).mockResolvedValue({
      widget_spec: { widget: 'prose', version: 1, markdown: 'Filtered.' },
      applied_columns: ['city'],
      not_affected_columns: [],
    })
    vi.mocked(pinsApi.listPins).mockResolvedValue([])

    renderDashboardPage(true, '/datasets/dataset-1/reports/dash-1?edit=1')
    await screen.findByText('Q1 Revenue')

    await userEvent.click(screen.getByRole('button', { name: /add filter/i }))
    await chooseOption(/filter column/i, 'City')
    await chooseOption(/narrow by column/i, 'Region')
    await userEvent.type(screen.getByLabelText(/free filter value/i), 'Toronto')
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    await waitFor(() => {
      expect(dashApi.updateDashboardControls).toHaveBeenCalledWith('ws-1', 'dash-1', {
        version: 1,
        filters: [
          { column: 'region', kind: 'multi_select', depends_on: null },
          { column: 'city', kind: 'multi_select', depends_on: 'region' },
        ],
      })
    })
  })

  // ─── Test: 409 shows non-blocking toast (debounced autosave path) ───────────

  it('shows a non-blocking toast on 409 version conflict', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])
    // saveDashboard rejects with a real DashboardsApiError(409, …) — the same
    // shape `_checked` always throws in production. A plain `Error` with a
    // bolted-on `.status` used to pass this duck-typed check; it no longer
    // does, on purpose (see `performAutosaveNow`'s `instanceof` check).
    vi.mocked(dashApi.saveDashboard).mockRejectedValue(
      new dashApi.DashboardsApiError(409, 'conflict'),
    )

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')

    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByTestId('rgl-responsive'))

    // Wait for debounce + saveDashboard rejection to surface as toast
    await waitFor(
      () => {
        expect(screen.getByTestId('version-conflict-toast')).toBeInTheDocument()
      },
      { timeout: 2000 },
    )
  }, 10000)

  // ─── Test: 409 on explicit Save shows non-blocking toast ────────────────────

  it('shows a non-blocking toast on 409 during explicit save', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])
    const error = new dashApi.DashboardsApiError(409, 'conflict')
    vi.mocked(dashApi.saveDashboard).mockRejectedValue(error)

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')

    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))

    const titleInput = screen.getByTestId('dashboard-title-input')
    await userEvent.clear(titleInput)
    await userEvent.type(titleInput, 'Conflict Title')

    await userEvent.click(screen.getByRole('button', { name: /^done$/i }))

    await waitFor(() => {
      expect(screen.getByTestId('version-conflict-toast')).toBeInTheDocument()
    })
  })

  it('shows a recoverable message and a working Retry on a non-409 autosave failure', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])
    vi.mocked(dashApi.saveDashboard)
      .mockRejectedValueOnce(new dashApi.DashboardsApiError(500, 'saveDashboard: 500'))
      .mockResolvedValueOnce({ ...MOCK_DASHBOARD_WITH_TILE, version: 2 })

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByTestId('rgl-responsive'))

    const banner = await screen.findByTestId('autosave-error')
    expect(banner).toHaveTextContent('Could not save automatically')
    // Not the silent path — no version-conflict toast for a 500.
    expect(screen.queryByTestId('version-conflict-toast')).not.toBeInTheDocument()

    await userEvent.click(within(banner).getByRole('button', { name: 'Retry' }))

    await waitFor(() => {
      expect(dashApi.saveDashboard).toHaveBeenCalledTimes(2)
    })
    await waitFor(() => {
      expect(screen.queryByTestId('autosave-error')).not.toBeInTheDocument()
    })
  })

  // ─── Test: Cancel reverts live tiles to persisted layout ────────────────────

  it('discard changes from overflow reverts live tiles and cancels pending autosave', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')

    // Enter edit mode, make a layout change, then discard before debounce fires.
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByTestId('rgl-responsive'))

    await userEvent.click(screen.getByRole('button', { name: /more actions/i }))
    await userEvent.click(screen.getByRole('menuitem', { name: /discard changes/i }))

    // Discarded layout was not saved.
    await new Promise((resolve) => setTimeout(resolve, 900))
    expect(dashApi.saveDashboard).not.toHaveBeenCalled()
  }, 5000)

  it('registers pending layout autosave as dirty Workspace-switch work', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])

    renderDashboardPageWithSwitchGuard()
    await screen.findByText('Q1 Revenue')
    const prepareSwitch = screen.getByRole('button', { name: 'Prepare dashboard switch' })
    expect(prepareSwitch).toBeDisabled()

    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByTestId('rgl-responsive'))

    await waitFor(() => expect(prepareSwitch).toBeEnabled())
    await userEvent.click(prepareSwitch)
    await new Promise((resolve) => setTimeout(resolve, 900))
    expect(dashApi.saveDashboard).not.toHaveBeenCalled()

    await userEvent.click(screen.getByRole('button', { name: 'Resume dashboard work' }))
    await waitFor(() => expect(dashApi.saveDashboard).toHaveBeenCalledTimes(1), {
      timeout: 2000,
    })
  }, 5000)

  it('keeps failed layout autosave registered as dirty Workspace-switch work', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(dashApi.saveDashboard).mockRejectedValue(new Error('save failed'))
    vi.mocked(pinsApi.listPins).mockResolvedValue([])

    renderDashboardPageWithSwitchGuard()
    await screen.findByText('Q1 Revenue')
    const prepareSwitch = screen.getByRole('button', { name: 'Prepare dashboard switch' })

    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByTestId('rgl-responsive'))
    await waitFor(() => expect(dashApi.saveDashboard).toHaveBeenCalled(), {
      timeout: 2000,
    })

    expect(prepareSwitch).toBeEnabled()
    await userEvent.click(prepareSwitch)
    await userEvent.click(screen.getByRole('button', { name: 'Resume dashboard work' }))
    await new Promise((resolve) => setTimeout(resolve, 900))
    expect(dashApi.saveDashboard).toHaveBeenCalledTimes(1)
  }, 5000)

  it('keeps a failed explicit layout save registered as dirty Workspace-switch work', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(dashApi.saveDashboard).mockRejectedValue(new Error('save failed'))
    vi.mocked(pinsApi.listPins).mockResolvedValue([])

    renderDashboardPageWithSwitchGuard()
    await screen.findByText('Q1 Revenue')
    const prepareSwitch = screen.getByRole('button', { name: 'Prepare dashboard switch' })

    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByTestId('rgl-responsive'))
    await userEvent.click(screen.getByRole('button', { name: /^done$/i }))

    await screen.findByText('Could not save report.')
    expect(prepareSwitch).toBeEnabled()
  }, 5000)

  it('does not guard layout work once autosave is in flight or saved', async () => {
    let resolveSave!: (dashboard: HydratedDashboard) => void
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(dashApi.saveDashboard).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveSave = resolve
        }),
    )
    vi.mocked(pinsApi.listPins).mockResolvedValue([])

    renderDashboardPageWithSwitchGuard()
    await screen.findByText('Q1 Revenue')
    const prepareSwitch = screen.getByRole('button', { name: 'Prepare dashboard switch' })

    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByTestId('rgl-responsive'))
    await waitFor(() => expect(dashApi.saveDashboard).toHaveBeenCalled(), {
      timeout: 2000,
    })
    expect(prepareSwitch).toBeDisabled()

    resolveSave({ ...MOCK_DASHBOARD_WITH_TILE, version: 2 })
    await screen.findByText('Saved')
    expect(prepareSwitch).toBeDisabled()
  }, 5000)

  it('serializes a newer title edit behind an in-flight layout autosave', async () => {
    let resolveFirst!: (dashboard: HydratedDashboard) => void
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(dashApi.saveDashboard)
      .mockImplementationOnce(
        () => new Promise((resolve) => { resolveFirst = resolve }),
      )
      .mockResolvedValueOnce({ ...MOCK_DASHBOARD_WITH_TILE, title: 'Newer title', version: 3 })
    vi.mocked(pinsApi.listPins).mockResolvedValue([])

    renderDashboardPage(true)
    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByTestId('rgl-responsive'))
    await waitFor(() => expect(dashApi.saveDashboard).toHaveBeenCalledTimes(1), {
      timeout: 2000,
    })
    await userEvent.clear(screen.getByTestId('dashboard-title-input'))
    await userEvent.type(screen.getByTestId('dashboard-title-input'), 'Newer title')
    resolveFirst({ ...MOCK_DASHBOARD_WITH_TILE, version: 2 })

    await waitFor(() => expect(dashApi.saveDashboard).toHaveBeenCalledTimes(2), {
      timeout: 2000,
    })
    expect(dashApi.saveDashboard).toHaveBeenLastCalledWith(
      'ws-1',
      'dash-1',
      expect.objectContaining({ title: 'Newer title', expected_version: 2 }),
    )
    expect(screen.getByTestId('dashboard-title-input')).toHaveValue('Newer title')
  }, 5000)

  it('swaps a tile widget in edit mode and persists widget_override on save', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_RANKED_TILE)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])
    vi.mocked(dashApi.getSwapOptions).mockResolvedValue([
      {
        widget: 'prose',
        compatible: false,
        reason: 'Not compatible with this widget',
      },
      {
        widget: 'single_number',
        compatible: false,
        reason: 'Not compatible with this widget',
      },
      {
        widget: 'time_trend',
        compatible: false,
        reason: 'No date column in this pin',
      },
      {
        widget: 'ranked_breakdown',
        compatible: false,
        reason: 'Current widget',
      },
      { widget: 'tabular', compatible: true, reason: null },
    ])
    vi.mocked(dashApi.swapTileWidget).mockResolvedValue(TABULAR_SWAP_SPEC)
    vi.mocked(dashApi.saveDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_RANKED_TILE,
      version: 2,
      layout: [
        {
          ...RANKED_BREAKDOWN_TILE,
          widget_override: TABULAR_SWAP_SPEC,
          widget_spec: TABULAR_SWAP_SPEC,
        },
      ],
    })

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    expect(screen.queryByRole('table')).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByRole('button', { name: /tile options/i }))
    await userEvent.click(screen.getByRole('menuitem', { name: /swap widget/i }))

    await waitFor(() => {
      expect(dashApi.getSwapOptions).toHaveBeenCalledWith('ws-1', 'dash-1', 'pin-1')
    })
    expect(screen.getByText('Current')).toBeInTheDocument()
    expect(screen.getByText('No date column in this pin')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /swap →/i }))

    await waitFor(() => {
      expect(dashApi.swapTileWidget).toHaveBeenCalledWith('ws-1', 'dash-1', 'pin-1', 'tabular')
    })
    expect(await screen.findByRole('table')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /^done$/i }))

    await waitFor(() => {
      expect(dashApi.saveDashboard).toHaveBeenCalledWith(
        'ws-1',
        'dash-1',
        expect.objectContaining({
          layout: [
            expect.objectContaining({
              i: 'pin-1',
              widget_override: TABULAR_SWAP_SPEC,
            }),
          ],
        }),
      )
    })
  })

  it('does not trigger a layout change/autosave when clicking inside the tile body in edit mode', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))

    // Click inside the body
    await userEvent.click(screen.getByText('Monthly revenue summary.'))

    // Ensure saveDashboard is not called (meaning layout change was not triggered/autosaved)
    await new Promise((resolve) => setTimeout(resolve, 900))
    expect(dashApi.saveDashboard).not.toHaveBeenCalled()
  })

  it('does not trigger a layout change/autosave when clicking the options menu button in edit mode', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))

    // Click the menu button
    await userEvent.click(screen.getByRole('button', { name: 'Tile options' }))

    // Ensure saveDashboard is not called
    await new Promise((resolve) => setTimeout(resolve, 900))
    expect(dashApi.saveDashboard).not.toHaveBeenCalled()
  })

  it('triggers a layout change/autosave when clicking the header/drag-handle in edit mode', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])
    vi.mocked(dashApi.saveDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD_WITH_TILE,
      version: 2,
    })

    const { container } = renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))

    // Click the tile header. It carries the title but is also the drag grip,
    // so clicking its chrome (not the title/menu) triggers a layout change.
    const dragHandle = container.querySelector('.dashboard-tile-header')
    expect(dragHandle).not.toBeNull()
    await userEvent.click(dragHandle as HTMLElement)

    // Wait for the 800ms debounce to fire saveDashboard
    await waitFor(() => {
      expect(dashApi.saveDashboard).toHaveBeenCalledWith('ws-1', 'dash-1', expect.any(Object))
    })
  })

  // ─── Issue #130: slim edit header ────────────────────────────────────────────

  it('view mode header has no standalone Delete button and no version display', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')

    expect(screen.queryByRole('button', { name: /^delete$/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /move report to Trash/i })).not.toBeInTheDocument()
    expect(screen.queryByText(/version \d/i)).not.toBeInTheDocument()
  })

  it('edit mode header has no standalone Cancel button and has a More actions overflow trigger', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))

    expect(screen.queryByRole('button', { name: /^cancel$/i })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /more actions/i })).toBeInTheDocument()
  })

  it('overflow menu in edit mode contains Discard changes and Delete dashboard', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)
    vi.mocked(pinsApi.listPins).mockResolvedValue([])

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByRole('button', { name: /more actions/i }))

    expect(screen.getByRole('menuitem', { name: /discard changes/i })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /move report to Trash/i })).toBeInTheDocument()
  })

  it('Delete dashboard in overflow shows confirmation dialog before calling the API', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)
    vi.mocked(dashApi.softDeleteDashboard).mockResolvedValue()

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByRole('button', { name: /more actions/i }))
    await userEvent.click(screen.getByRole('menuitem', { name: /move report to Trash/i }))

    // Confirmation dialog appears — API not yet called
    expect(await screen.findByRole('dialog', { name: /move report to Trash/i })).toBeInTheDocument()
    expect(dashApi.softDeleteDashboard).not.toHaveBeenCalled()

    // Confirming calls the API
    await userEvent.click(screen.getByRole('button', { name: /^move to trash$/i }))
    await waitFor(() => {
      expect(dashApi.softDeleteDashboard).toHaveBeenCalledWith('ws-1', 'dash-1')
    })
  })

  it('cancelling the delete confirmation dialog does not call the delete API', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD)
    vi.mocked(dashApi.softDeleteDashboard).mockResolvedValue()

    renderDashboardPage()

    await screen.findByText('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    await userEvent.click(screen.getByRole('button', { name: /more actions/i }))
    await userEvent.click(screen.getByRole('menuitem', { name: /move report to Trash/i }))

    await screen.findByRole('dialog', { name: /move report to Trash/i })
    await userEvent.click(screen.getByRole('button', { name: /^cancel$/i }))

    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: /move report to Trash/i })).not.toBeInTheDocument()
    })
    expect(dashApi.softDeleteDashboard).not.toHaveBeenCalled()
  })

  // ─── Dashboard AI editing workspace (PRD stories 1, 9, 11-12, 66-67) ──────

  it('hides analysis authoring when the Dataset is not ready', async () => {
    vi.mocked(dashApi.getDashboard).mockResolvedValue(MOCK_DASHBOARD_WITH_TILE)
    vi.mocked(dashApi.getDashboardDataset).mockResolvedValue({
      ...MOCK_DATASET_SUMMARY,
      analysis_readiness: {
        decision: 'block',
        kind: 'empty',
        message: 'This Dataset has no semantic layer yet. Finish configuration before analysis.',
        next_actions: ['Open the Configurator and complete critical facts.'],
        test_mode: false,
      },
    })

    renderDashboardPage()
    expect(await screen.findByText(/no semantic layer yet/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /edit with ai/i })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /^edit$/i }))
    expect(screen.queryByRole('button', { name: /edit with ai/i })).not.toBeInTheDocument()
  })
})
