import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom'

import { DatasetsListPage } from '@/features/datasets/DatasetsListPage'
import * as datasetsApi from '@/features/datasets/api'
import { capabilitiesForRole, type CapabilityString } from '@/lib/capabilities'
import * as capabilityContext from '@/lib/useCapabilities'

vi.mock('@/features/datasets/api', () => ({
  listDatasets: vi.fn(),
  listSharedDashboards: vi.fn(),
  provisionSampleDataset: vi.fn(),
}))

vi.mock('@/lib/useCapabilities', () => ({
  useCapabilities: vi.fn(),
}))

/** Same pattern as Sidebar.test.tsx: most tests here are about the list's
 * own search/filter/sort/group behaviour, not the capability policy — so the
 * default grants everything, and the dedicated describe block below drives
 * every role from one fixture (mirroring backend/permissions/resolver.py's
 * matrix) rather than three hand-written capability lists. */
const allowAllCapabilities = { hasCapability: () => true, hasAnyCapability: () => true }

const ROLE_CAPABILITIES: Record<'admin' | 'member' | 'viewer', readonly CapabilityString[]> = {
  admin: capabilitiesForRole('admin'),
  member: capabilitiesForRole('member'),
  viewer: capabilitiesForRole('viewer'),
}

function allowRole(role: keyof typeof ROLE_CAPABILITIES) {
  const granted = ROLE_CAPABILITIES[role]
  return {
    hasCapability: (capability: CapabilityString) => granted.includes(capability),
    hasAnyCapability: (capabilities: readonly CapabilityString[]) =>
      capabilities.some((capability) => granted.includes(capability)),
  }
}

const MOCK_DATASET: datasetsApi.DatasetListItem = {
  id: 'ds-1',
  connection_id: 'conn-1',
  table_name: 'orders',
  schema_name: 'public',
  connection_name: 'prod-db',
  configurator_state: 'ready',
  row_count: 42000,
  has_drift: false,
  is_sample: false,
  column_count: 6,
  column_names: ['order_id', 'customer', 'total', 'status'],
  dashboard_count: 0,
  pin_count: 0,
  can_chat: true,
  last_opened_at: null,
}

const MOCK_SHARED_DASHBOARD: datasetsApi.SharedDashboardListItem = {
  id: 'dash-1',
  dataset_id: 'shared-ds-1',
  title: 'Order performance overview',
  table_name: 'orders',
  visibility: 'workspace',
  version: 3,
}

function ds(overrides: Partial<datasetsApi.DatasetListItem>): datasetsApi.DatasetListItem {
  return { ...MOCK_DATASET, ...overrides }
}

function mockList(datasets: datasetsApi.DatasetListItem[]) {
  vi.mocked(datasetsApi.listDatasets).mockResolvedValue(datasets)
  vi.mocked(datasetsApi.listSharedDashboards).mockResolvedValue([])
}

function LocationProbe() {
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

function RouteProbe({ testId, label }: { testId: string; label: string }) {
  const navigate = useNavigate()
  return (
    <>
      <div data-testid={testId}>{label}</div>
      <LocationProbe />
      <button type="button" onClick={() => navigate(-1)}>
        Back
      </button>
    </>
  )
}

function DatasetsListRoute() {
  return (
    <>
      <DatasetsListPage workspaceId="ws-1" />
      <LocationProbe />
    </>
  )
}

function renderPage(
  initialEntry:
    | string
    | { pathname: string; search?: string; hash?: string; state?: unknown } = '/datasets',
) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="/datasets" element={<DatasetsListRoute />} />
        <Route path="/datasets/new" element={<div data-testid="configurator">Configurator</div>} />
        <Route
          path="/datasets/:datasetId/configure"
          element={<div data-testid="configure-page">Configure</div>}
        />
        <Route path="/datasets/:datasetId/conversations" element={<div data-testid="chat-page">Chat</div>} />
        <Route
          path="/datasets/:datasetId/settings"
          element={<RouteProbe testId="settings-page" label="Settings" />}
        />
        <Route
          path="/datasets/:datasetId/reports"
          element={<RouteProbe testId="dashboards-page" label="Dashboards" />}
        />
        <Route path="/datasets/:datasetId/kept-answers" element={<div data-testid="pins-page">Pins</div>} />
        <Route
          path="/datasets/:datasetId/reports/:dashboardId"
          element={<div data-testid="dashboard-page">Dashboard</div>}
        />
        <Route path="/connections" element={<div data-testid="connections-page">Connections</div>} />
        <Route
          path="/connections/:connectionId"
          element={<div data-testid="connection-detail">Connection</div>}
        />
      </Routes>
    </MemoryRouter>,
  )
}

async function rows() {
  await waitFor(() => expect(screen.getAllByTestId('dataset-card').length).toBeGreaterThan(0))
  return screen.getAllByTestId('dataset-card')
}

function rowNames(): string[] {
  return screen
    .getAllByTestId('dataset-card')
    .map((row) => row.querySelector('.dsi-row-table')?.textContent ?? '')
}

function groupHeaders(): string[] {
  return screen
    .queryAllByTestId('dataset-group-header')
    .map((header) => header.textContent ?? '')
}

describe('DatasetsListPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    localStorage.clear()
    sessionStorage.clear()
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowAllCapabilities)
  })

  // ─── Cycle 1: tracer — page renders ────────────────────────────────────────

  it('renders the datasets list page', async () => {
    mockList([])
    renderPage()
    expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()
  })

  // ─── Cycle 3: empty state ───────────────────────────────────────────────────

  it('shows empty state with link to Connections when there are no datasets', async () => {
    mockList([])
    renderPage()

    await waitFor(() => {
      expect(screen.getByTestId('datasets-empty-state')).toBeInTheDocument()
    })

    expect(screen.getByRole('heading', { name: 'Create your first dataset' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Import a file' })).toHaveAttribute('href', '/datasets/new?source=file')
    const connectionsLink = screen.getByRole('link', { name: /connections/i })
    expect(connectionsLink).toHaveAttribute('href', '/connections')
  })

  // ─── Sample mode (PRD story 22) ─────────────────────────────────────────────

  it('provisions the sample dataset and navigates to its chat', async () => {
    mockList([])
    vi.mocked(datasetsApi.provisionSampleDataset).mockResolvedValue({
      dataset_id: 'sample-ds-1',
    })
    renderPage()

    const button = await screen.findByRole('button', {
      name: 'Try the sample dataset',
    })
    await userEvent.click(button)

    expect(datasetsApi.provisionSampleDataset).toHaveBeenCalledWith('ws-1')
    expect(await screen.findByTestId('chat-page')).toBeInTheDocument()
  })

  it('surfaces an error when sample provisioning fails', async () => {
    mockList([])
    vi.mocked(datasetsApi.provisionSampleDataset).mockRejectedValue(
      new Error('Missing capability: manage_datasets'),
    )
    renderPage()

    const button = await screen.findByRole('button', {
      name: 'Try the sample dataset',
    })
    await userEvent.click(button)

    expect(
      await screen.findByText('Missing capability: manage_datasets'),
    ).toBeInTheDocument()
    expect(screen.queryByTestId('chat-page')).not.toBeInTheDocument()
  })

  // ─── Cycle 4: rows render with identity + metadata ─────────────────────────

  it('renders a row per dataset with identity, connection, row count, and no pill when ready', async () => {
    mockList([MOCK_DATASET, ds({ id: 'ds-2', table_name: 'customers', row_count: null })])
    renderPage()

    await rows()
    expect(rowNames()).toEqual(['public.customers', 'public.orders'])
    expect(screen.getAllByTestId('dataset-card')).toHaveLength(2)

    // The connection is promoted onto every row as a real attribution line.
    for (const row of screen.getAllByTestId('dataset-card')) {
      expect(within(row).getByText('prod-db')).toBeInTheDocument()
      expect(within(row).getByText('· 6 columns')).toBeInTheDocument()
    }

    // Row count is abbreviated and right-aligned; unknown counts render an em dash.
    expect(screen.getByText('42K')).toBeInTheDocument()
    expect(screen.getByText('—', { selector: 'td' })).toBeInTheDocument()

    // §03 status vocabulary: a ready dataset renders NO pill at all.
    expect(screen.queryByTestId('configurator-badge')).not.toBeInTheDocument()
    expect(screen.queryByTestId('drift-badge')).not.toBeInTheDocument()
    expect(screen.getByRole('table')).toBeInTheDocument()
    expect(screen.getAllByRole('columnheader').map((header) => header.textContent)).toEqual([
      'Dataset', 'Rows', 'Reports', 'Kept answers', 'Last opened', 'Actions',
    ])
  })

  it('defaults to a flat recent-first directory and labels separate zero counts', async () => {
    mockList([
      ds({ id: 'old', table_name: 'older', last_opened_at: '2026-01-01T00:00:00Z' }),
      ds({ id: 'new', table_name: 'newer', last_opened_at: '2026-10-25T00:00:00Z' }),
    ])
    renderPage()
    await rows()

    expect(screen.getByLabelText('Group datasets')).toHaveTextContent('Group: none')
    expect(screen.getByLabelText('Sort datasets')).toHaveTextContent('Last opened')
    expect(groupHeaders()).toEqual([])
    expect(rowNames()).toEqual(['public.newer', 'public.older'])
    expect(screen.getByText('Reports')).toBeInTheDocument()
    expect(screen.getByText('Kept answers')).toBeInTheDocument()
    for (const row of screen.getAllByTestId('dataset-card')) {
      const cells = row.closest('tr')?.querySelectorAll('td')
      expect(cells).toHaveLength(6)
      expect(cells?.[1]).toHaveTextContent('42K')
      expect(cells?.[2]).toHaveTextContent('0')
      expect(cells?.[3]).toHaveTextContent('0')
      expect(cells?.[4]).not.toBeEmptyDOMElement()
      expect(
        within(row.closest('tr') as HTMLElement).getByRole('button', {
          name: /more actions/i,
        }),
      ).toBeVisible()
    }
  })

  it('shows the page header with a mono count and a health subline', async () => {
    mockList([MOCK_DATASET, ds({ id: 'ds-2', connection_id: 'conn-2', connection_name: 'warehouse' })])
    renderPage()

    const heading = await screen.findByRole('heading', { name: /datasets/i })
    expect(heading.querySelector('.dsi-title-count')).toHaveTextContent('2')
    expect(screen.getByText('Across 2 connections · all healthy')).toBeInTheDocument()
  })

  // ─── Cycle 5: status pills ─────────────────────────────────────────────────

  it('shows drift badge when has_drift is true', async () => {
    mockList([ds({ has_drift: true }), ds({ id: 'ds-2', has_drift: false })])
    renderPage()

    await waitFor(() => {
      expect(screen.getAllByTestId('dataset-card')).toHaveLength(2)
    })

    expect(screen.getAllByTestId('drift-badge')).toHaveLength(1)
  })

  it('renders a configurator pill only for non-ready states', async () => {
    mockList([
      ds({ id: 'ready' }),
      ds({ id: 'clarifying', table_name: 'a', configurator_state: 'clarifying' }),
      ds({ id: 'failed', table_name: 'b', configurator_state: 'failed' }),
    ])
    renderPage()

    await waitFor(() => {
      expect(screen.getAllByTestId('dataset-card')).toHaveLength(3)
    })

    expect(screen.getAllByTestId('configurator-badge')).toHaveLength(2)
    expect(screen.getByText('Clarifying')).toBeInTheDocument()
    expect(screen.getByText('Failed')).toBeInTheDocument()
    expect(screen.queryByText('Ready')).not.toBeInTheDocument()
  })

  it('renders only the datasets returned by the filtered api response', async () => {
    mockList([ds({ table_name: 'orders' })])
    renderPage()

    await rows()
    expect(rowNames()).toEqual(['public.orders'])
  })

  // ─── Cycle 6: row click navigates to chat ──────────────────────────────────

  it('navigates to the dataset chat page when a card is clicked', async () => {
    mockList([MOCK_DATASET])
    renderPage()

    await waitFor(() => {
      expect(screen.getByTestId('dataset-card')).toBeInTheDocument()
    })

    await userEvent.click(screen.getByTestId('dataset-card'))

    await waitFor(() => {
      expect(screen.getByTestId('chat-page')).toBeInTheDocument()
    })
  })

  it('keeps the row linked to the dataset chat route', async () => {
    mockList([MOCK_DATASET])
    renderPage()
    const [row] = await rows()
    expect(row).toHaveAttribute('href', '/datasets/ds-1/conversations')
  })

  // ─── Cycle 7: New dataset CTA ──────────────────────────────────────────────

  it('has a "New dataset" CTA that links to /datasets/new', async () => {
    mockList([])
    renderPage()

    await waitFor(() => {
      expect(screen.getByTestId('datasets-empty-state')).toBeInTheDocument()
    })

    const newDatasetLinks = screen.getAllByRole('link', { name: /new dataset/i })
    expect(newDatasetLinks.length).toBeGreaterThanOrEqual(1)
    newDatasetLinks.forEach((link) => {
      expect(link).toHaveAttribute('href', '/datasets/new')
    })
  })

  it('shows shared dashboards when the user has no dataset access', async () => {
    vi.mocked(datasetsApi.listDatasets).mockResolvedValue([])
    vi.mocked(datasetsApi.listSharedDashboards).mockResolvedValue([MOCK_SHARED_DASHBOARD])
    renderPage()

    expect(await screen.findByRole('heading', { name: /shared with you/i })).toBeInTheDocument()
    expect(screen.getByText('Order performance overview')).toBeInTheDocument()
    expect(screen.getByText('From orders')).toBeInTheDocument()
    expect(screen.queryByTestId('datasets-empty-state')).not.toBeInTheDocument()
  })

  it('encodes both shared-dashboard path parameters exactly once', async () => {
    vi.mocked(datasetsApi.listDatasets).mockResolvedValue([])
    vi.mocked(datasetsApi.listSharedDashboards).mockResolvedValue([
      {
        ...MOCK_SHARED_DASHBOARD,
        dataset_id: 'shared /?#% dataset',
        id: 'dash /?#% value',
      },
    ])
    renderPage()

    expect(await screen.findByTestId('shared-dashboard-card')).toHaveAttribute(
      'href',
      '/datasets/shared%20%2F%3F%23%25%20dataset/reports/dash%20%2F%3F%23%25%20value',
    )
  })

  // ─── Redesign: search ──────────────────────────────────────────────────────

  it('narrows the index by table name and marks the match', async () => {
    mockList([MOCK_DATASET, ds({ id: 'ds-2', table_name: 'customers' })])
    const view = renderPage()
    await rows()

    await userEvent.type(screen.getByLabelText('Search datasets'), 'customers')

    await waitFor(() => {
      expect(screen.getAllByTestId('dataset-card')).toHaveLength(1)
    })
    expect(screen.getByText('1 / 2')).toBeInTheDocument()
    expect(view.container.querySelector('.dsi-mark')?.textContent).toBe('customers')
  })

  it('matches a profiled column name', async () => {
    mockList([
      MOCK_DATASET,
      ds({ id: 'ds-2', table_name: 'metrics', column_names: ['refund_rate'] }),
    ])
    renderPage()
    await rows()

    await userEvent.type(screen.getByLabelText('Search datasets'), 'refund_rate')

    await waitFor(() => {
      expect(screen.getAllByTestId('dataset-card')).toHaveLength(1)
    })
    expect(rowNames()).toContain('public.metrics')
  })

  it('shows a no-results state that clears search and filters', async () => {
    mockList([MOCK_DATASET])
    renderPage()
    await rows()

    await userEvent.type(screen.getByLabelText('Search datasets'), 'refund_rate')

    expect(await screen.findByTestId('datasets-no-results')).toBeInTheDocument()
    expect(screen.getByText('Nothing matches “refund_rate”')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /clear search & filters/i }))

    await waitFor(() => {
      expect(screen.getAllByTestId('dataset-card')).toHaveLength(1)
    })
    expect(screen.getByLabelText('Search datasets')).toHaveValue('')
  })

  // ─── Redesign: filter segments ─────────────────────────────────────────────

  it('filters to the datasets that need attention', async () => {
    mockList([MOCK_DATASET, ds({ id: 'ds-2', table_name: 'customers', has_drift: true })])
    renderPage()
    await rows()

    const segment = screen.getByRole('button', { name: /needs attention/i })
    expect(segment).toHaveTextContent('1')
    await userEvent.click(segment)

    await waitFor(() => {
      expect(screen.getAllByTestId('dataset-card')).toHaveLength(1)
    })
    expect(rowNames()).toContain('public.customers')
  })

  it('filters to samples and to recently opened datasets', async () => {
    const recent = new Date(Date.now() - 30 * 60_000).toISOString()
    mockList([
      MOCK_DATASET,
      ds({ id: 'ds-2', table_name: 'sample_orders', is_sample: true }),
      ds({ id: 'ds-3', table_name: 'fresh', last_opened_at: recent }),
    ])
    renderPage()
    await rows()

    await userEvent.click(screen.getByRole('button', { name: /^samples/i }))
    await waitFor(() => {
      expect(screen.getAllByTestId('dataset-card')).toHaveLength(1)
    })
    expect(rowNames()).toContain('public.sample_orders')

    await userEvent.click(screen.getByRole('button', { name: /^recent/i }))
    await waitFor(() => {
      expect(rowNames()).toEqual(['public.fresh'])
    })
    expect(screen.getAllByTestId('dataset-card')).toHaveLength(1)

    await userEvent.click(screen.getByRole('button', { name: /^all/i }))
    await waitFor(() => {
      expect(screen.getAllByTestId('dataset-card')).toHaveLength(3)
    })
  })

  // ─── Redesign: sorting ────────────────────────────────────────────────────

  it('keeps every sort mode available in the labeled sort control', async () => {
    mockList([
      ds({ id: 'small', table_name: 'a_small', row_count: 5 }),
      ds({ id: 'big', table_name: 'z_big', row_count: 900_000 }),
    ])
    renderPage()
    await rows()

    expect(rowNames()).toEqual(['public.a_small', 'public.z_big'])
    expect(screen.getByText('Reports')).toBeInTheDocument()
    expect(screen.getByText('Kept answers')).toBeInTheDocument()
    const sortSelect = screen.getByRole('combobox', { name: 'Sort datasets' })
    await userEvent.click(sortSelect)
    await userEvent.click(screen.getByRole('option', { name: 'Rows' }))

    await waitFor(() => {
      expect(rowNames()).toEqual(['public.z_big', 'public.a_small'])
    })
    expect(sortSelect).toHaveTextContent('Rows')
  })

  // ─── Redesign: grouping ───────────────────────────────────────────────────

  it('groups by connection and rolls every sample dataset into one group', async () => {
    localStorage.setItem('etchbi.datasets.grouping.ws-1', 'connection')
    mockList([
      ds({ id: 'real', table_name: 'daily', connection_id: 'c-real', connection_name: 'warehouse' }),
      ds({ id: 's1', table_name: 'orders', connection_id: 'c-s1', connection_name: 'Sample A', is_sample: true }),
      ds({ id: 's2', table_name: 'orders', connection_id: 'c-s2', connection_name: 'Sample B', is_sample: true }),
    ])
    renderPage()
    await rows()

    expect(groupHeaders()).toEqual([
      'warehouse1 dataset',
      'Sample connectionsAuto-provisioned2 datasets from 2 connections',
    ])
  })

  it('collapses a group and hides its rows', async () => {
    localStorage.setItem('etchbi.datasets.grouping.ws-1', 'connection')
    mockList([MOCK_DATASET, ds({ id: 'ds-2', table_name: 'customers' })])
    renderPage()
    await rows()

    const group = screen.getByTestId('dataset-group-header')
    expect(group).toHaveTextContent('prod-db')
    expect(group).toHaveAttribute('aria-expanded', 'true')

    await userEvent.click(group)

    await waitFor(() => {
      expect(screen.queryAllByTestId('dataset-card')).toHaveLength(0)
    })
    expect(screen.getByTestId('dataset-group-header')).toHaveAttribute(
      'aria-expanded',
      'false',
    )
  })

  it('switches to status grouping and to a flat list', async () => {
    mockList([MOCK_DATASET, ds({ id: 'ds-2', table_name: 'customers', has_drift: true })])
    renderPage()
    await rows()

    const groupingSelect = screen.getByRole('combobox', { name: 'Group datasets' })
    await userEvent.click(groupingSelect)
    await userEvent.click(screen.getByRole('option', { name: 'Group: status' }))
    await waitFor(() => {
      expect(groupHeaders()).toEqual(['Needs attention1 dataset', 'Ready1 dataset'])
    })

    await userEvent.click(groupingSelect)
    await userEvent.click(screen.getByRole('option', { name: 'Group: none' }))
    await waitFor(() => {
      expect(groupHeaders()).toEqual([])
    })
    expect(screen.getAllByTestId('dataset-card')).toHaveLength(2)
    expect(groupingSelect).toHaveTextContent('Group: none')
  })

  // ─── Redesign: attention strip ────────────────────────────────────────────

  it('rolls a single drifted dataset up into the attention strip and encodes its settings link', async () => {
    mockList([
      MOCK_DATASET,
      ds({
        id: 'drifted /?#% dataset',
        table_name: 'orders',
        connection_name: 'Sample Orders 771be2ad',
        connection_id: 'conn-2',
        has_drift: true,
        dashboard_count: 2,
        pin_count: 4,
      }),
    ])
    renderPage()
    await rows()

    const strip = screen.getByTestId('datasets-attention-strip')
    expect(strip).toHaveTextContent('1 dataset drifted')
    expect(strip).toHaveTextContent(
      'public.orders on Sample Orders 771be2ad changed shape since it was profiled. 2 dashboards and 4 pins depend on it.',
    )
    expect(within(strip).getByRole('link', { name: 'Review drift' })).toHaveAttribute(
      'href',
      '/datasets/drifted%20%2F%3F%23%25%20dataset/settings',
    )
  })

  it('sends a single clarifying dataset to continue configuration', async () => {
    mockList([
      ds({
        id: 'clarify /?#% dataset',
        table_name: 'daily_kpis',
        connection_name: 'Daily Conversion',
        configurator_state: 'clarifying',
      }),
    ])
    renderPage()
    await rows()

    const strip = screen.getByTestId('datasets-attention-strip')
    expect(strip).toHaveTextContent('1 dataset is waiting on answers')
    expect(within(strip).getByRole('link', { name: 'Continue configuration' })).toHaveAttribute(
      'href',
      '/datasets/clarify%20%2F%3F%23%25%20dataset/configure',
    )
  })

  it('keeps Review dataset on the attention strip for a viewer', async () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole('viewer'))
    mockList([ds({ configurator_state: 'clarifying' })])
    renderPage()
    await rows()

    const strip = screen.getByTestId('datasets-attention-strip')
    expect(within(strip).getByRole('link', { name: 'Review dataset' })).toHaveAttribute(
      'href',
      '/datasets/ds-1/settings',
    )
  })

  it('summarises several unhealthy datasets and filters to them', async () => {
    mockList([
      ds({ id: 'a', table_name: 'a', has_drift: true }),
      ds({ id: 'b', table_name: 'b', configurator_state: 'failed' }),
      ds({ id: 'c', table_name: 'c' }),
    ])
    renderPage()
    await rows()

    const strip = screen.getByTestId('datasets-attention-strip')
    expect(strip).toHaveTextContent('2 datasets need attention')
    expect(strip).toHaveTextContent('1 drifted, 1 failed to profile.')

    await userEvent.click(within(strip).getByRole('button', { name: 'Show them' }))

    await waitFor(() => {
      expect(screen.getAllByTestId('dataset-card')).toHaveLength(2)
    })
  })

  it('hides the attention strip when every dataset is healthy', async () => {
    mockList([MOCK_DATASET])
    renderPage()
    await rows()
    expect(screen.queryByTestId('datasets-attention-strip')).not.toBeInTheDocument()
  })

  it('dismisses the attention strip for the session', async () => {
    mockList([MOCK_DATASET, ds({ id: 'ds-2', has_drift: true })])
    const view = renderPage()
    await rows()

    await userEvent.click(screen.getByRole('button', { name: 'Dismiss attention summary' }))
    expect(screen.queryByTestId('datasets-attention-strip')).not.toBeInTheDocument()

    view.unmount()
    renderPage()
    await rows()
    expect(screen.queryByTestId('datasets-attention-strip')).not.toBeInTheDocument()
  })

  // ─── Redesign: view toggle + persistence ──────────────────────────────────

  it('toggles to card view and persists grouping and view per workspace', async () => {
    mockList([MOCK_DATASET])
    const view = renderPage()
    await rows()

    await userEvent.click(screen.getByRole('button', { name: 'Cards view' }))
    await waitFor(() => {
      expect(view.container.querySelector('.dsi-card')).not.toBeNull()
    })
    expect(screen.queryByRole('columnheader', { name: /dataset/i })).not.toBeInTheDocument()

    const groupingSelect = screen.getByRole('combobox', { name: 'Group datasets' })
    await userEvent.click(groupingSelect)
    await userEvent.click(screen.getByRole('option', { name: 'Group: status' }))
    await userEvent.click(groupingSelect)
    await userEvent.click(screen.getByRole('option', { name: 'Group: none' }))

    expect(localStorage.getItem('etchbi.datasets.view.ws-1')).toBe('cards')
    expect(localStorage.getItem('etchbi.datasets.grouping.ws-1')).toBe('none')

    view.unmount()
    const reopened = renderPage()
    await rows()
    expect(reopened.container.querySelector('.dsi-card')).not.toBeNull()
    expect(screen.getByLabelText('Group datasets')).toHaveTextContent('Group: none')
  })

  it('ignores a throwing localStorage and falls back to the defaults', async () => {
    const spy = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('denied')
    })
    mockList([MOCK_DATASET])
    renderPage()
    await rows()

    expect(screen.getByLabelText('Group datasets')).toHaveTextContent('Group: none')
    expect(screen.getByRole('button', { name: 'Rows view' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    spy.mockRestore()
  })

  // ─── Redesign: row actions ────────────────────────────────────────────────

  it('exposes four row verbs that do not fall through to chat', async () => {
    mockList([MOCK_DATASET])
    renderPage()
    await rows()

    expect(
      screen.getByRole('link', { name: 'Ask a question about public.orders' }),
    ).toHaveAttribute('href', '/datasets/ds-1/conversations')
    expect(
      screen.getByRole('link', { name: 'Reports for public.orders' }),
    ).toHaveAttribute('href', '/datasets/ds-1/reports')
    expect(screen.getByRole('button', { name: 'More actions for public.orders' })).toBeInTheDocument()

    await userEvent.click(screen.getByRole('link', { name: 'Settings for public.orders' }))

    expect(await screen.findByTestId('settings-page')).toBeInTheDocument()
    expect(screen.queryByTestId('chat-page')).not.toBeInTheDocument()
  })

  it('opens reports by default when the workspace has no model and retains the chat link', async () => {
    mockList([ds({
      engine: 'file', display_name: 'Sales', dashboard_count: 1, model_setup: 'workspace',
    })])
    renderPage()
    expect((await rows())[0]).toHaveAttribute('href', '/datasets/ds-1/reports')
    expect(screen.getByRole('link', { name: 'Conversations for Sales' })).toBeInTheDocument()
  })

  it('links a file to its own settings without exposing a connection action', async () => {
    mockList([ds({ engine: 'file', table_name: 'delivery_counts', display_name: 'Delivery counts' })])
    renderPage()
    await rows()
    expect(screen.getByText('1 file snapshot')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Settings for Delivery counts' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'More actions for Delivery counts' }))
    expect(within(screen.getByRole('menu')).queryByText('Open connection')).not.toBeInTheDocument()
  })

  it('opens the row menu with an encoded connection destination and typed pins destination', async () => {
    mockList([ds({ connection_id: 'conn /?#% value' })])
    renderPage()
    await rows()

    await userEvent.click(screen.getByRole('button', { name: 'More actions for public.orders' }))

    const menu = screen.getByRole('menu', { name: 'More actions for public.orders' })
    expect(within(menu).getByRole('menuitem', { name: 'Open connection' })).toHaveAttribute(
      'href',
      '/connections/conn%20%2F%3F%23%25%20value',
    )
    expect(within(menu).getByRole('menuitem', { name: 'View Kept Answers' })).toHaveAttribute(
      'href',
      '/datasets/ds-1/kept-answers',
    )
  })

  it('offers Continue configuration in the row menu for an unfinished dataset', async () => {
    mockList([ds({ configurator_state: 'clarifying' })])
    renderPage()
    await rows()

    await userEvent.click(screen.getByRole('button', { name: 'More actions for public.orders' }))
    const menu = screen.getByRole('menu', { name: 'More actions for public.orders' })
    expect(within(menu).getByRole('menuitem', { name: 'Continue configuration' })).toHaveAttribute(
      'href',
      '/datasets/ds-1/configure',
    )
  })

  it('hides Continue configuration in the row menu for a viewer', async () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole('viewer'))
    mockList([ds({ configurator_state: 'clarifying' })])
    renderPage()
    await rows()

    await userEvent.click(screen.getByRole('button', { name: 'More actions for public.orders' }))
    const menu = screen.getByRole('menu', { name: 'More actions for public.orders' })
    expect(
      within(menu).queryByRole('menuitem', { name: 'Continue configuration' }),
    ).not.toBeInTheDocument()
  })

  // ─── Redesign: keyboard map (§03) ─────────────────────────────────────────

  it('focuses search on "/" without typing the slash', async () => {
    mockList([MOCK_DATASET])
    renderPage()
    await rows()

    await userEvent.keyboard('/')

    const input = screen.getByLabelText('Search datasets')
    expect(input).toHaveFocus()
    expect(input).toHaveValue('')
  })

  it('moves a cursor with the arrows and opens chat, settings, or dashboards on enter', async () => {
    mockList([MOCK_DATASET, ds({ id: 'ds-2', table_name: 'customers' })])
    renderPage()
    await rows()

    await userEvent.keyboard('{ArrowDown}')
    await waitFor(() => {
      expect(screen.getAllByTestId('dataset-card')[0]).toHaveClass('is-cursor')
    })

    // ⇧↵ opens the dataset settings page.
    await userEvent.keyboard('{Shift>}{Enter}{/Shift}')
    expect(await screen.findByTestId('settings-page')).toBeInTheDocument()
  })

  it('opens chat on plain enter and the dashboards list on ⌥↵', async () => {
    mockList([MOCK_DATASET])
    const view = renderPage()
    await rows()

    await userEvent.keyboard('{ArrowDown}{Enter}')
    expect(await screen.findByTestId('chat-page')).toBeInTheDocument()

    view.unmount()
    renderPage()
    await rows()
    await userEvent.keyboard('{ArrowDown}')
    await userEvent.keyboard('{Alt>}{Enter}{/Alt}')
    expect(await screen.findByTestId('dashboards-page')).toBeInTheDocument()
  })

  it('uses encoded Settings and Dashboards push destinations for Shift and Alt Enter', async () => {
    const encodedDatasetId = 'ds%20%2F%3F%23%25%20value'
    mockList([ds({ id: 'ds /?#% value' })])
    const shiftView = renderPage({
      pathname: '/datasets',
      search: '?from=keyboard',
      hash: '#cursor',
      state: { source: 'keyboard' },
    })
    await rows()

    await userEvent.keyboard('{ArrowDown}{Shift>}{Enter}{/Shift}')
    expect(await screen.findByTestId('settings-page')).toBeInTheDocument()
    expect(screen.getByTestId('route-probe')).toHaveTextContent(
      JSON.stringify({
        pathname: `/datasets/${encodedDatasetId}/settings`,
        search: '',
        hash: '',
        state: null,
      }),
    )

    await userEvent.click(screen.getByRole('button', { name: 'Back' }))
    await waitFor(() => {
      expect(screen.getByTestId('route-probe')).toHaveTextContent(
        JSON.stringify({
          pathname: '/datasets',
          search: '?from=keyboard',
          hash: '#cursor',
          state: { source: 'keyboard' },
        }),
      )
    })

    shiftView.unmount()
    renderPage({
      pathname: '/datasets',
      search: '?from=keyboard',
      hash: '#cursor',
      state: { source: 'keyboard' },
    })
    await rows()

    await userEvent.keyboard('{ArrowDown}{Alt>}{Enter}{/Alt}')
    expect(await screen.findByTestId('dashboards-page')).toBeInTheDocument()
    expect(screen.getByTestId('route-probe')).toHaveTextContent(
      JSON.stringify({
        pathname: `/datasets/${encodedDatasetId}/reports`,
        search: '',
        hash: '',
        state: null,
      }),
    )

    await userEvent.click(screen.getByRole('button', { name: 'Back' }))
    await waitFor(() => {
      expect(screen.getByTestId('route-probe')).toHaveTextContent(
        JSON.stringify({
          pathname: '/datasets',
          search: '?from=keyboard',
          hash: '#cursor',
          state: { source: 'keyboard' },
        }),
      )
    })
  })

  it('cycles grouping with G and toggles the view with V', async () => {
    mockList([MOCK_DATASET])
    renderPage()
    await rows()

    expect(screen.getByLabelText('Group datasets')).toHaveTextContent('Group: none')
    await userEvent.keyboard('g')
    await waitFor(() => {
      expect(screen.getByLabelText('Group datasets')).toHaveTextContent('Group: status')
    })
    await userEvent.keyboard('g')
    await waitFor(() => {
      expect(screen.getByLabelText('Group datasets')).toHaveTextContent('Group: connection')
    })
    await userEvent.keyboard('g')
    await waitFor(() => {
      expect(screen.getByLabelText('Group datasets')).toHaveTextContent('Group: none')
    })

    await userEvent.keyboard('v')
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Cards view' })).toHaveAttribute(
        'aria-pressed',
        'true',
      )
    })
  })

  it('does not hijack g or v while the user is typing in search', async () => {
    mockList([MOCK_DATASET])
    renderPage()
    await rows()

    await userEvent.type(screen.getByLabelText('Search datasets'), 'gv')

    expect(screen.getByLabelText('Search datasets')).toHaveValue('gv')
    expect(screen.getByLabelText('Group datasets')).toHaveTextContent('Group: none')
    expect(screen.getByRole('button', { name: 'Rows view' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  })

  it('clears search and filters on escape', async () => {
    mockList([MOCK_DATASET, ds({ id: 'ds-2', table_name: 'customers', has_drift: true })])
    renderPage()
    await rows()

    await userEvent.click(screen.getByRole('button', { name: /needs attention/i }))
    await userEvent.type(screen.getByLabelText('Search datasets'), 'custom')
    await waitFor(() => {
      expect(screen.getAllByTestId('dataset-card')).toHaveLength(1)
    })

    await userEvent.keyboard('{Escape}')

    await waitFor(() => {
      expect(screen.getAllByTestId('dataset-card')).toHaveLength(2)
    })
    expect(screen.getByLabelText('Search datasets')).toHaveValue('')
    expect(screen.getByRole('button', { name: /^all/i })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  })

  // ─── UX-006 Slice C item 1: capability-derived primary destination ────────

  describe('capability-derived primary destination and actions', () => {
    it('an Admin and a Member row still target Chat', async () => {
      for (const role of ['admin', 'member'] as const) {
        vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole(role))
        mockList([MOCK_DATASET])
        const view = renderPage()
        const [row] = await rows()
        expect(row).toHaveAttribute('href', '/datasets/ds-1/conversations')
        expect(row).toHaveAttribute(
          'aria-label',
          'public.orders on prod-db — open conversations',
        )
        view.unmount()
      }
    })

    it('a Viewer row never targets Chat — it lands on Dashboards, and its accessible name says so', async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole('viewer'))
      mockList([MOCK_DATASET])
      renderPage()
      const [row] = await rows()

      expect(row).toHaveAttribute('href', '/datasets/ds-1/reports')
      expect(row).toHaveAttribute(
        'aria-label',
        'public.orders on prod-db — open reports',
      )
    })

    it('a Member with a view-only dataset grant never targets or exposes Chat', async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole('member'))
      mockList([ds({ can_chat: false })])
      renderPage()
      const [row] = await rows()

      expect(row).toHaveAttribute('href', '/datasets/ds-1/reports')
      expect(
        screen.queryByRole('link', { name: 'Ask a question about public.orders' }),
      ).not.toBeInTheDocument()

      await userEvent.keyboard('{ArrowDown}{Enter}')
      expect(await screen.findByTestId('dashboards-page')).toBeInTheDocument()
      expect(screen.queryByTestId('chat-page')).not.toBeInTheDocument()
    })

    it('a Viewer can activate the row from the keyboard and actually lands where the link points', async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole('viewer'))
      mockList([MOCK_DATASET])
      renderPage()
      await rows()

      await userEvent.keyboard('{ArrowDown}{Enter}')

      expect(await screen.findByTestId('dashboards-page')).toBeInTheDocument()
      expect(screen.queryByTestId('chat-page')).not.toBeInTheDocument()
    })

    it("a Viewer's row hides the Chat icon and the pins menu item, but keeps Dashboards/Settings/Open connection", async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole('viewer'))
      mockList([MOCK_DATASET])
      renderPage()
      await rows()

      expect(
        screen.queryByRole('link', { name: 'Ask a question about public.orders' }),
      ).not.toBeInTheDocument()
      expect(
        screen.getByRole('link', { name: 'Reports for public.orders' }),
      ).toBeInTheDocument()
      expect(
        screen.getByRole('link', { name: 'Settings for public.orders' }),
      ).toBeInTheDocument()

      await userEvent.click(screen.getByRole('button', { name: 'More actions for public.orders' }))
      const menu = screen.getByRole('menu', { name: 'More actions for public.orders' })
      expect(within(menu).getByRole('menuitem', { name: 'Open connection' })).toBeInTheDocument()
      expect(within(menu).queryByRole('menuitem', { name: 'View Kept Answers' })).not.toBeInTheDocument()
    })

    it.each(['admin', 'member', 'viewer'] as const)('offers the local viewer to a %s', async role => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole(role))
      mockList([MOCK_DATASET])
      renderPage()
      const download = await screen.findByRole('link', { name: 'Download offline viewer' })
      expect(download).toHaveAttribute('href', '/etchbi-report.html')
      expect(download).toHaveAttribute('download', 'etchbi-report.html')
    })

    it('hides New dataset for a Viewer (no run_configurator) but keeps Connections (view_connections is universal)', async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole('viewer'))
      mockList([MOCK_DATASET])
      renderPage()
      await rows()

      expect(screen.queryByRole('link', { name: /^new dataset$/i })).not.toBeInTheDocument()
      expect(screen.getByRole('link', { name: /^connections$/i })).toBeInTheDocument()
    })

    it('a Member sees Connections but not New dataset (view_connections without run_configurator)', async () => {
      // Member holds view_connections but NOT run_configurator per the
      // backend matrix — so Connections stays, New dataset does not. This
      // is the concrete "gate the New dataset / Connections actions"
      // requirement, proven for a role between Admin and Viewer.
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole('member'))
      mockList([MOCK_DATASET])
      renderPage()
      await rows()

      expect(screen.getByRole('link', { name: /^connections$/i })).toBeInTheDocument()
      expect(screen.queryByRole('link', { name: /^new dataset$/i })).not.toBeInTheDocument()
    })

    it('an Admin sees both New dataset and Connections', async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole('admin'))
      mockList([MOCK_DATASET])
      renderPage()
      await rows()

      expect(screen.getByRole('link', { name: /^connections$/i })).toBeInTheDocument()
      expect(screen.getByRole('link', { name: /^connections$/i })).toHaveAttribute(
        'href',
        '/connections',
      )
      expect(screen.getByRole('link', { name: /^new dataset$/i })).toHaveAttribute(
        'href',
        '/datasets/new',
      )
    })

    it('hides the sample-dataset empty-state CTA for a role without manage_datasets', async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole('viewer'))
      mockList([])
      renderPage()

      await waitFor(() => {
        expect(screen.getByTestId('datasets-empty-state')).toBeInTheDocument()
      })
      expect(
        screen.queryByRole('button', { name: /try the sample dataset/i }),
      ).not.toBeInTheDocument()
      expect(datasetsApi.provisionSampleDataset).not.toHaveBeenCalled()
    })

    it('explains admin setup to a non-admin in the first-use state', async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole('member'))
      mockList([])
      renderPage()

      expect(await screen.findByRole('heading', { name: 'No datasets shared yet' })).toBeInTheDocument()
      expect(screen.getByText(/Ask a workspace admin for dataset access/)).toBeInTheDocument()
      expect(screen.queryByRole('link', { name: 'Import a file' })).not.toBeInTheDocument()
      expect(screen.getByRole('link', { name: 'Download offline viewer' })).toHaveAttribute('download', 'etchbi-report.html')
      expect(screen.queryByRole('link', { name: /^new dataset$/i })).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /try the sample dataset/i })).not.toBeInTheDocument()
    })
  })
})
