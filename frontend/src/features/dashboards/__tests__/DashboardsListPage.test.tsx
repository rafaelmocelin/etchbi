import { useState } from 'react'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom'

import { DashboardsListPage } from '@/features/dashboards/DashboardsListPage'
import * as dashApi from '@/features/dashboards/api'
import type { Dashboard, HydratedDashboard } from '@/features/dashboards/api'
import { CapabilityProvider } from '@/lib/CapabilityContext'
import type { CapabilityString } from '@/lib/capabilities'

vi.mock('@/features/dashboards/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/dashboards/api')>()),
  listDashboards: vi.fn(),
  updateDashboard: vi.fn(),
  softDeleteDashboard: vi.fn(),
  setDashboardArchived: vi.fn(),
  restoreDashboard: vi.fn(),
  openReportConversation: vi.fn(),
  getDashboardDataset: vi.fn(),
}))

vi.mock('@/lib/useDatasetContext', () => ({
  useDatasetContext: () => ({
    datasetId: 'dataset-1',
    name: '',
    schema_version: 'v1',
    hasDrift: false,
    canChat: true,
  }),
}))

const MOCK_DASHBOARD: Dashboard = {
  id: 'dash-1',
  workspace_id: 'ws-1',
  dataset_id: 'dataset-1',
  title: 'Q1 Revenue',
  layout: [],
  version: 1,
  soft_deleted_at: null,
  created_at: '2026-05-01T00:00:00Z',
  created_by: null,
  visibility: 'private',
  tile_count: 4,
  last_edited_at: '2026-05-01T00:00:00Z',
  tile_previews: [],
}

function DashboardDetailRoute() {
  return <div data-testid="dashboard-detail">Dashboard detail</div>
}

function renderDashboardsListPage(
  datasetId = 'dataset-1',
  capabilities: readonly CapabilityString[] | null = null,
) {
  return render(
    <CapabilityProvider session={capabilities === null ? null : { capabilities }}>
      <MemoryRouter initialEntries={[`/datasets/${datasetId}/reports`]}>
        <Routes>
          <Route
            path="/datasets/:datasetId/reports"
            element={<DashboardsListPage workspaceId="ws-1" />}
          />
          <Route
            path="/datasets/:datasetId/reports/:dashboardId"
            element={<DashboardDetailRoute />}
          />
          <Route
            path="/datasets/:datasetId/conversations"
            element={<div data-testid="conversation-workspace">Conversation workspace</div>}
          />
          <Route
            path="/datasets/:datasetId/conversations/:conversationId"
            element={<div data-testid="conversation-workspace">Conversation workspace</div>}
          />
        </Routes>
      </MemoryRouter>
    </CapabilityProvider>,
  )
}

function DatasetRouteSwitcher() {
  const navigate = useNavigate()
  return (
    <>
      <button
        type="button"
        onClick={() => navigate('/datasets/dataset-2/reports')}
      >
        Open second Dataset
      </button>
      <button
        type="button"
        onClick={() => navigate('/datasets/dataset-1/reports')}
      >
        Return to first Dataset
      </button>
      <button type="button" onClick={() => navigate('/outside-dashboards')}>
        Leave Dashboard list
      </button>
      <DashboardsListPage workspaceId="ws-1" />
    </>
  )
}

function CapabilityVersionSwitcher() {
  const [authorizationVersion, setAuthorizationVersion] = useState('admin-v1')
  return (
    <CapabilityProvider
      session={{
        role: authorizationVersion.startsWith('admin') ? 'admin' : 'member',
        capabilities_version: authorizationVersion,
        capabilities: ['view_dataset', 'dashboard_view', 'dashboard_edit', 'chat_dataset'],
      }}
    >
      <button
        type="button"
        onClick={() => setAuthorizationVersion('member-v2')}
      >
        Rehydrate as Member
      </button>
      <MemoryRouter initialEntries={['/datasets/dataset-1/reports']}>
        <Routes>
          <Route
            path="/datasets/:datasetId/reports"
            element={<DashboardsListPage workspaceId="ws-1" />}
          />
        </Routes>
      </MemoryRouter>
    </CapabilityProvider>
  )
}

describe('DashboardsListPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(dashApi.openReportConversation).mockResolvedValue('conv-from-report')
    vi.mocked(dashApi.getDashboardDataset).mockResolvedValue({
      table_name: 'Orders',
      semantic_layer: {},
    })
  })

  // ─── Empty first-run state ──────────────────────────────────────────────

  it('offers one new report action from the empty state', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([])

    renderDashboardsListPage()

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'No reports yet', level: 2 })).toBeInTheDocument()
    })

    expect(screen.getByText('Describe the report you need in a conversation.')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'New report' })).toHaveLength(2)
    expect(screen.queryByRole('button', { name: /build with ai|blank dashboard/i })).not.toBeInTheDocument()

    expect(screen.queryByTestId('dashboard-card')).not.toBeInTheDocument()
    expect(screen.queryByTestId('draft-card')).not.toBeInTheDocument()
    expect(screen.queryByPlaceholderText('Search reports…')).not.toBeInTheDocument()
  })

  it('uses a read-only empty state for a Viewer', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([])

    renderDashboardsListPage('dataset-1', ['view_dataset', 'dashboard_view'])

    expect(await screen.findByRole('heading', { name: 'No reports yet', level: 2 })).toBeInTheDocument()
    expect(
      screen.getByText('Reports shared with this Dataset will appear here.'),
    ).toBeInTheDocument()
    expect(screen.queryByText(/describe a goal/i)).not.toBeInTheDocument()
  })

  it('shows named recovery when the Dataset dashboard list is forbidden', async () => {
    vi.mocked(dashApi.listDashboards).mockRejectedValue(
      new dashApi.DashboardsApiError(403, 'listDashboards: 403'),
    )

    renderDashboardsListPage('dataset-1', ['view_dataset', 'dashboard_view'])

    expect(
      await screen.findByRole('heading', {
        name: "You don't have access to this Dataset's reports.",
      }),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Back to datasets' })).toHaveAttribute(
      'href',
      '/datasets',
    )
    expect(screen.queryByText('Could not load reports.')).not.toBeInTheDocument()
  })

  it('lets entity-level denial dominate a Member session edit capability', async () => {
    vi.mocked(dashApi.listDashboards).mockRejectedValue(
      new dashApi.DashboardsApiError(403, 'listDashboards: 403'),
    )

    renderDashboardsListPage('dataset-1', [
      'view_dataset',
      'dashboard_view',
      'dashboard_edit',
    ])

    await screen.findByRole('heading', {
      name: "You don't have access to this Dataset's reports.",
    })
    expect(screen.queryByRole('button', { name: /new report/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /build with ai/i })).not.toBeInTheDocument()
  })

  it('ignores a stale list response after navigating to another Dataset', async () => {
    let resolveFirst!: (dashboards: Dashboard[]) => void
    let resolveSecond!: (dashboards: Dashboard[]) => void
    const first = new Promise<Dashboard[]>((resolve) => {
      resolveFirst = resolve
    })
    const second = new Promise<Dashboard[]>((resolve) => {
      resolveSecond = resolve
    })
    vi.mocked(dashApi.listDashboards).mockImplementation(
      (_workspaceId, datasetId) => datasetId === 'dataset-1' ? first : second,
    )

    render(
      <CapabilityProvider session={null}>
        <MemoryRouter initialEntries={['/datasets/dataset-1/reports']}>
          <Routes>
            <Route
              path="/datasets/:datasetId/reports"
              element={<DatasetRouteSwitcher />}
            />
          </Routes>
        </MemoryRouter>
      </CapabilityProvider>,
    )

    await waitFor(() => {
      expect(dashApi.listDashboards).toHaveBeenCalledWith('ws-1', 'dataset-1', undefined)
    })
    await userEvent.click(screen.getByRole('button', { name: 'Open second Dataset' }))
    expect(screen.queryByText('Q1 Revenue')).not.toBeInTheDocument()

    await act(async () => {
      resolveSecond([{ ...MOCK_DASHBOARD, id: 'dash-2', dataset_id: 'dataset-2', title: 'Q2 Revenue' }])
    })
    expect(await screen.findByText('Q2 Revenue')).toBeInTheDocument()

    await act(async () => {
      resolveFirst([MOCK_DASHBOARD])
    })
    expect(screen.getByText('Q2 Revenue')).toBeInTheDocument()
    expect(screen.queryByText('Q1 Revenue')).not.toBeInTheDocument()
  })

  it('does not resurrect a prior Dataset scope while revisiting it for revalidation', async () => {
    let rejectSecondFirstDataset!: (error: unknown) => void
    let firstDatasetCalls = 0
    const secondFirstDataset = new Promise<Dashboard[]>((_resolve, reject) => {
      rejectSecondFirstDataset = reject
    })
    const pendingSecondDataset = new Promise<Dashboard[]>(() => undefined)
    vi.mocked(dashApi.listDashboards).mockImplementation(
      (_workspaceId, datasetId) => {
        if (datasetId === 'dataset-2') return pendingSecondDataset
        firstDatasetCalls += 1
        return firstDatasetCalls === 1
          ? Promise.resolve([MOCK_DASHBOARD])
          : secondFirstDataset
      },
    )

    render(
      <CapabilityProvider session={null}>
        <MemoryRouter initialEntries={['/datasets/dataset-1/reports']}>
          <Routes>
            <Route
              path="/datasets/:datasetId/reports"
              element={<DatasetRouteSwitcher />}
            />
          </Routes>
        </MemoryRouter>
      </CapabilityProvider>,
    )

    expect(await screen.findByText('Q1 Revenue')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Open second Dataset' }))
    await userEvent.click(screen.getByRole('button', { name: 'Return to first Dataset' }))

    expect(screen.queryByText('Q1 Revenue')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /more actions for q1 revenue/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /new report/i })).not.toBeInTheDocument()

    await act(async () => {
      rejectSecondFirstDataset(
        new dashApi.DashboardsApiError(403, 'listDashboards: 403'),
      )
    })
    expect(
      await screen.findByRole('heading', {
        name: "You don't have access to this Dataset's reports.",
      }),
    ).toBeInTheDocument()
  })

  it('refetches entity access when the session role/version changes with the same capabilities', async () => {
    vi.mocked(dashApi.listDashboards)
      .mockResolvedValueOnce([MOCK_DASHBOARD])
      .mockRejectedValueOnce(
        new dashApi.DashboardsApiError(403, 'listDashboards: 403'),
      )

    render(<CapabilityVersionSwitcher />)

    expect(await screen.findByText('Q1 Revenue')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'New report' }).length).toBeGreaterThan(0)

    await userEvent.click(screen.getByRole('button', { name: 'Rehydrate as Member' }))

    await screen.findByRole('heading', {
      name: "You don't have access to this Dataset's reports.",
    })
    expect(dashApi.listDashboards).toHaveBeenCalledTimes(2)
    expect(screen.queryByRole('button', { name: /new report/i })).not.toBeInTheDocument()
  })

  it('starts a report in the conversation workspace without creating a legacy dashboard', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([])
    renderDashboardsListPage()
    await userEvent.click((await screen.findAllByRole('button', { name: 'New report' }))[0])
    expect(await screen.findByTestId('conversation-workspace')).toBeInTheDocument()
  })

  // ─── Reports / drafts grouping ──────────────────────────────────────────

  it('groups named dashboards under Reports and untitled ones under Drafts', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([
      MOCK_DASHBOARD,
      { ...MOCK_DASHBOARD, id: 'dash-2', title: 'Monthly Active Users' },
      { ...MOCK_DASHBOARD, id: 'dash-3', title: 'New dashboard', tile_count: 2 },
    ])

    renderDashboardsListPage()

    await waitFor(() => {
      expect(screen.getByText('Q1 Revenue')).toBeInTheDocument()
    })
    expect(screen.getByText('Monthly Active Users')).toBeInTheDocument()
    expect(screen.getAllByTestId('dashboard-card')).toHaveLength(2)
    expect(screen.getAllByTestId('draft-card')).toHaveLength(1)
    expect(screen.getByText('Untitled report')).toBeInTheDocument()

    expect(screen.getByText('2 reports')).toBeInTheDocument()
    expect(screen.getByText('Untitled drafts')).toBeInTheDocument()

    expect(screen.getAllByRole('button', { name: 'New report' })).toHaveLength(2)
  })

  it('opens a report directly without attaching a conversation when there is no model', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([MOCK_DASHBOARD])
    vi.mocked(dashApi.getDashboardDataset).mockResolvedValue({
      table_name: 'orders', semantic_layer: {}, model_setup: 'workspace',
    })
    renderDashboardsListPage()
    const card = await screen.findByTestId('dashboard-card')
    expect(screen.queryByRole('button', { name: 'New report' })).not.toBeInTheDocument()
    await userEvent.click(card)
    expect(await screen.findByTestId('dashboard-detail')).toBeInTheDocument()
    expect(dashApi.openReportConversation).not.toHaveBeenCalled()
  })

  it('opens a legacy report in an attached canonical conversation', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([
      { ...MOCK_DASHBOARD, id: 'dash/revenue' },
    ])

    renderDashboardsListPage()

    await userEvent.click(await screen.findByTestId('dashboard-card'))

    expect(await screen.findByTestId('conversation-workspace')).toBeInTheDocument()
    expect(dashApi.openReportConversation).toHaveBeenCalledWith('ws-1', 'dash/revenue')
  })

  // ─── Subtitle counts ─────────────────────────────────────────────────────

  it('shows dashboard/report/draft counts in the subtitle', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([
      MOCK_DASHBOARD,
      { ...MOCK_DASHBOARD, id: 'dash-2', title: 'Monthly Active Users' },
      { ...MOCK_DASHBOARD, id: 'dash-3', title: 'New dashboard', tile_count: 0 },
    ])

    renderDashboardsListPage()

    await waitFor(() => {
      expect(screen.getByText(/2 reports · 1 draft/)).toBeInTheDocument()
    })
  })

  it('keeps a Viewer dashboard list read-only without mutation affordances', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([
      { ...MOCK_DASHBOARD, title: 'Turn revenue into a weekly report' },
      { ...MOCK_DASHBOARD, id: 'draft-1', title: 'New dashboard', tile_count: 0 },
    ])

    renderDashboardsListPage('dataset-1', ['view_dataset', 'dashboard_view'])

    await waitFor(() => {
      expect(screen.getByText('Turn revenue into a weekly report')).toBeInTheDocument()
    })

    expect(screen.getAllByTestId('dashboard-card')).toHaveLength(1)
    expect(screen.getAllByTestId('draft-card')).toHaveLength(1)
    expect(screen.queryByRole('button', { name: /build with ai/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /new report/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /more actions/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /rename/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /clean up empties/i })).not.toBeInTheDocument()
  })

  // ─── Search filtering ────────────────────────────────────────────────────

  it('filters cards by title as the user types in the search box', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([
      MOCK_DASHBOARD,
      { ...MOCK_DASHBOARD, id: 'dash-2', title: 'Monthly Active Users' },
    ])

    renderDashboardsListPage()

    await waitFor(() => expect(screen.getByText('Q1 Revenue')).toBeInTheDocument())

    await userEvent.type(screen.getByPlaceholderText('Search reports…'), 'revenue')

    expect(screen.getByText('Q1 Revenue')).toBeInTheDocument()
    expect(screen.queryByText('Monthly Active Users')).not.toBeInTheDocument()
  })

  it('shows a quiet message when search matches nothing', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([MOCK_DASHBOARD])

    renderDashboardsListPage()

    await waitFor(() => expect(screen.getByText('Q1 Revenue')).toBeInTheDocument())

    await userEvent.type(screen.getByPlaceholderText('Search reports…'), 'zzz-no-match')

    expect(screen.queryByText('Q1 Revenue')).not.toBeInTheDocument()
    expect(screen.getByText(/no reports match/i)).toBeInTheDocument()
  })

  // ─── Segmented filter ────────────────────────────────────────────────────

  it('segmented control isolates Reports or Drafts', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([
      MOCK_DASHBOARD,
      { ...MOCK_DASHBOARD, id: 'dash-2', title: 'New dashboard', tile_count: 0 },
    ])

    renderDashboardsListPage()

    await waitFor(() => expect(screen.getByText('Q1 Revenue')).toBeInTheDocument())

    await userEvent.click(screen.getByRole('button', { name: 'Drafts' }))
    expect(screen.queryByText('Q1 Revenue')).not.toBeInTheDocument()
    expect(screen.getByText('Untitled report')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Reports' }))
    expect(screen.getByText('Q1 Revenue')).toBeInTheDocument()
    expect(screen.queryByText('Untitled report')).not.toBeInTheDocument()
  })

  // ─── Sort default order ──────────────────────────────────────────────────

  it('defaults to "Recently edited" order (most recently edited first)', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([
      { ...MOCK_DASHBOARD, id: 'dash-1', title: 'Older Report', last_edited_at: '2026-01-01T00:00:00Z' },
      { ...MOCK_DASHBOARD, id: 'dash-2', title: 'Newer Report', last_edited_at: '2026-06-01T00:00:00Z' },
    ])

    renderDashboardsListPage()

    await waitFor(() => expect(screen.getAllByTestId('dashboard-card')).toHaveLength(2))

    const cards = screen.getAllByTestId('dashboard-card')
    expect(within(cards[0]).getByText('Newer Report')).toBeInTheDocument()
    expect(within(cards[1]).getByText('Older Report')).toBeInTheDocument()
  })

  // ─── Shared pill ─────────────────────────────────────────────────────────

  it('marks a report with unfinished sections as needing attention', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([
      { ...MOCK_DASHBOARD, needs_attention: true },
    ])

    renderDashboardsListPage()

    const card = await screen.findByTestId('dashboard-card')
    expect(within(card).getByText('Needs attention')).toBeInTheDocument()
    expect(within(card).getByText(/Edited/)).toBeInTheDocument()
  })

  it('shows a Shared pill only for workspace-visible dashboards (dataset is the creation default)', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([
      { ...MOCK_DASHBOARD, id: 'dash-1', title: 'Private Report', visibility: 'private' },
      { ...MOCK_DASHBOARD, id: 'dash-2', title: 'Shared Report', visibility: 'workspace' },
      { ...MOCK_DASHBOARD, id: 'dash-3', title: 'Default Report', visibility: 'dataset' },
    ])

    renderDashboardsListPage()

    await waitFor(() => expect(screen.getByText('Private Report')).toBeInTheDocument())

    const sharedCard = screen.getByText('Shared Report').closest('[data-testid="dashboard-card"]')
    const privateCard = screen.getByText('Private Report').closest('[data-testid="dashboard-card"]')
    const defaultCard = screen.getByText('Default Report').closest('[data-testid="dashboard-card"]')
    expect(sharedCard).not.toBeNull()
    expect(privateCard).not.toBeNull()
    expect(defaultCard).not.toBeNull()
    expect(within(sharedCard as HTMLElement).getByText('Shared')).toBeInTheDocument()
    expect(within(privateCard as HTMLElement).queryByText('Shared')).not.toBeInTheDocument()
    expect(within(defaultCard as HTMLElement).queryByText('Shared')).not.toBeInTheDocument()
  })

  // ─── Rename flow ─────────────────────────────────────────────────────────

  it('renames a report card inline via the kebab menu and commits via updateDashboard', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([MOCK_DASHBOARD])
    vi.mocked(dashApi.updateDashboard).mockResolvedValue({
      ...MOCK_DASHBOARD,
      title: 'Q1 Revenue (final)',
      version: 2,
      visibility: 'private',
      layout: [],
      can_edit: true,
    })

    renderDashboardsListPage()

    await waitFor(() => expect(screen.getByText('Q1 Revenue')).toBeInTheDocument())

    await userEvent.click(screen.getByRole('button', { name: /more actions for q1 revenue/i }))
    await userEvent.click(screen.getByRole('menuitem', { name: /rename/i }))

    const input = await screen.findByLabelText('Dashboard title')
    await userEvent.clear(input)
    await userEvent.type(input, 'Q1 Revenue (final){Enter}')

    await waitFor(() => {
      expect(dashApi.updateDashboard).toHaveBeenCalledWith('ws-1', 'dash-1', {
        title: 'Q1 Revenue (final)',
        expected_version: 1,
      })
    })
    await waitFor(() => expect(screen.getByText('Q1 Revenue (final)')).toBeInTheDocument())
  })

  it('does not let a stale Dataset rename completion close the current rename input', async () => {
    let resolveFirstRename!: (dashboard: HydratedDashboard) => void
    vi.mocked(dashApi.listDashboards).mockImplementation(
      (_workspaceId, datasetId) =>
        Promise.resolve([
          datasetId === 'dataset-1'
            ? MOCK_DASHBOARD
            : {
                ...MOCK_DASHBOARD,
                id: 'dash-2',
                dataset_id: 'dataset-2',
                title: 'Q2 Revenue',
              },
        ]),
    )
    vi.mocked(dashApi.updateDashboard).mockReturnValue(
      new Promise<HydratedDashboard>((resolve) => {
        resolveFirstRename = resolve
      }),
    )

    render(
      <CapabilityProvider session={null}>
        <MemoryRouter initialEntries={['/datasets/dataset-1/reports']}>
          <Routes>
            <Route
              path="/datasets/:datasetId/reports"
              element={<DatasetRouteSwitcher />}
            />
          </Routes>
        </MemoryRouter>
      </CapabilityProvider>,
    )

    expect(await screen.findByText('Q1 Revenue')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /more actions for q1 revenue/i }))
    await userEvent.click(screen.getByRole('menuitem', { name: /rename/i }))
    const firstInput = await screen.findByLabelText('Dashboard title')
    await userEvent.clear(firstInput)
    await userEvent.type(firstInput, 'Pending A{Enter}')
    await waitFor(() => expect(dashApi.updateDashboard).toHaveBeenCalledTimes(1))

    await userEvent.click(screen.getByRole('button', { name: 'Open second Dataset' }))
    expect(await screen.findByText('Q2 Revenue')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /more actions for q2 revenue/i }))
    await userEvent.click(screen.getByRole('menuitem', { name: /rename/i }))
    const currentInput = await screen.findByLabelText('Dashboard title')
    await userEvent.clear(currentInput)
    await userEvent.type(currentInput, 'Q2 rename in progress')

    await act(async () => {
      resolveFirstRename({
        ...MOCK_DASHBOARD,
        layout: [],
        title: 'Pending A',
        version: 2,
        visibility: 'private',
        can_edit: true,
        can_manage_sharing: true,
      })
    })

    expect(screen.getByLabelText('Dashboard title')).toHaveValue(
      'Q2 rename in progress',
    )
  })

  // ─── Delete flow ─────────────────────────────────────────────────────────

  it('deletes a report card via the kebab menu and removes it locally', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([
      MOCK_DASHBOARD,
      { ...MOCK_DASHBOARD, id: 'dash-2', title: 'Monthly Active Users' },
    ])
    vi.mocked(dashApi.softDeleteDashboard).mockResolvedValue(undefined)

    renderDashboardsListPage()

    await waitFor(() => expect(screen.getByText('Q1 Revenue')).toBeInTheDocument())

    await userEvent.click(screen.getByRole('button', { name: /more actions for q1 revenue/i }))
    await userEvent.click(screen.getByRole('menuitem', { name: /move to trash/i }))

    await waitFor(() => {
      expect(dashApi.softDeleteDashboard).toHaveBeenCalledWith('ws-1', 'dash-1')
    })
    await waitFor(() => expect(screen.queryByText('Q1 Revenue')).not.toBeInTheDocument())
    expect(screen.getByText('Monthly Active Users')).toBeInTheDocument()
  })

  it('archives a report and makes it recoverable from Archived', async () => {
    const archived = { ...MOCK_DASHBOARD, archived_at: '2026-09-23T00:00:00Z' }
    vi.mocked(dashApi.listDashboards).mockImplementation(async (_workspace, _dataset, opts) =>
      opts?.includeArchived ? [archived] : [MOCK_DASHBOARD],
    )
    vi.mocked(dashApi.setDashboardArchived).mockResolvedValue(archived)
    renderDashboardsListPage()

    await userEvent.click(await screen.findByRole('button', { name: 'More actions for Q1 Revenue' }))
    await userEvent.click(screen.getByRole('menuitem', { name: 'Archive' }))
    await waitFor(() => expect(dashApi.setDashboardArchived).toHaveBeenCalledWith('ws-1', 'dash-1', true))
    await userEvent.click(screen.getByRole('button', { name: 'Archived' }))
    expect(await screen.findByRole('region', { name: 'Archived reports' })).toHaveTextContent('Q1 Revenue')
    await userEvent.click(screen.getByRole('button', { name: 'Unarchive' }))
    await waitFor(() => expect(dashApi.setDashboardArchived).toHaveBeenCalledWith('ws-1', 'dash-1', false))
  })

  // ─── Clean up empties ────────────────────────────────────────────────────

  it('"Clean up empties" deletes only empty drafts after a confirm step', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([
      { ...MOCK_DASHBOARD, id: 'draft-empty-1', title: 'New dashboard', tile_count: 0 },
      { ...MOCK_DASHBOARD, id: 'draft-empty-2', title: 'Untitled', tile_count: 0 },
      { ...MOCK_DASHBOARD, id: 'draft-full', title: 'Untitled dashboard', tile_count: 3 },
    ])
    vi.mocked(dashApi.softDeleteDashboard).mockResolvedValue(undefined)

    renderDashboardsListPage()

    await waitFor(() => expect(screen.getAllByTestId('draft-card')).toHaveLength(3))

    await userEvent.click(screen.getByRole('button', { name: /clean up empties/i }))
    expect(screen.getByText(/delete 2 empty drafts\?/i)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /^confirm$/i }))

    await waitFor(() => {
      expect(dashApi.softDeleteDashboard).toHaveBeenCalledWith('ws-1', 'draft-empty-1')
      expect(dashApi.softDeleteDashboard).toHaveBeenCalledWith('ws-1', 'draft-empty-2')
    })
    expect(dashApi.softDeleteDashboard).not.toHaveBeenCalledWith('ws-1', 'draft-full')

    await waitFor(() => expect(screen.getAllByTestId('draft-card')).toHaveLength(1))
  })

  it('opens a conversation-backed report through its canonical conversation', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([
      { ...MOCK_DASHBOARD, authoring_conversation_id: 'conversation-1' },
    ])
    renderDashboardsListPage()
    await userEvent.click(await screen.findByTestId('dashboard-card'))
    expect(await screen.findByTestId('conversation-workspace')).toBeInTheDocument()
  })

  it('hides New report when ordinary analysis is blocked', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([MOCK_DASHBOARD])
    vi.mocked(dashApi.getDashboardDataset).mockResolvedValue({
      table_name: 'Orders',
      semantic_layer: {},
      analysis_readiness: {
        decision: 'block',
        kind: 'empty',
        message:
          'This Dataset has no semantic layer yet. Finish configuration before analysis.',
        next_actions: ['Open the Configurator and complete critical facts.'],
        test_mode: false,
      },
    })

    renderDashboardsListPage()

    expect(
      await screen.findByRole('alert'),
    ).toHaveTextContent(/no semantic layer yet/i)
    expect(
      screen.queryByRole('button', { name: /new report/i }),
    ).not.toBeInTheDocument()
  })

  // ─── Breadcrumb ──────────────────────────────────────────────────────────

  it('renders a dataset breadcrumb instead of a "Back to chat" link', async () => {
    vi.mocked(dashApi.listDashboards).mockResolvedValue([])
    renderDashboardsListPage()
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Reports' })).toBeInTheDocument())
    // With no resolved Dataset name the crumb says "Dataset" — never the raw
    // id, which is what this test used to assert and what shipped as a bare
    // UUID in the real UI.
    expect(screen.getByText('Dataset')).toBeInTheDocument()
    expect(screen.queryByText('dataset-1')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /back to chat/i })).not.toBeInTheDocument()
  })
})
