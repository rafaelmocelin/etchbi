import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Link, MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'

import { ConnectionDetailPage } from '@/features/connections/ConnectionDetailPage'
import * as connectionsApi from '@/features/connections/api'
import type {
  ConnectionDatasetSummary,
  ConnectionDetail,
  ConnectionRemovalImpact,
  ConnectionSummary,
  RelationColumn,
  SchemaRelation,
} from '@/features/connections/api'
import { ConnectionsApiError } from '@/features/connections/api'
import type { CapabilityString } from '@/lib/capabilities'
import * as capabilityContext from '@/lib/useCapabilities'

vi.mock('@/lib/useCapabilities', () => ({
  useCapabilities: vi.fn(),
}))

const allowAllCapabilities = { hasCapability: () => true, hasAnyCapability: () => true }

/** Same fixture shape as Sidebar.test.tsx / DatasetsListPage.test.tsx —
 * mirrors backend/permissions/resolver.py's role x capability matrix. */
function allow(...granted: CapabilityString[]) {
  return {
    hasCapability: (capability: CapabilityString) => granted.includes(capability),
    hasAnyCapability: (capabilities: readonly CapabilityString[]) =>
      capabilities.some((capability) => granted.includes(capability)),
  }
}

// Only the network functions are stubbed. `ConnectionsApiError` comes from
// the real module: a hand-rolled copy of the class under test drifts from it
// silently — an earlier version of this mock dropped `status`, which is the
// field the page's 403/404/5xx branching depends on.
vi.mock('@/features/connections/api', async () => {
  const actual =
    await vi.importActual<typeof import('@/features/connections/api')>(
      '@/features/connections/api',
    )
  return {
    ConnectionsApiError: actual.ConnectionsApiError,
    listConnections: vi.fn(),
    createConnection: vi.fn(),
    updateConnection: vi.fn(),
    deleteConnection: vi.fn(),
    testConnection: vi.fn(),
    testConnectionDraft: vi.fn(),
    fetchPrivilegeSnippet: vi.fn(),
    getConnectionSchema: vi.fn(),
    getConnectionDetail: vi.fn(),
    getRelationColumns: vi.fn(),
    refreshConnectionPins: vi.fn(),
    getConnectionRemovalImpact: vi.fn(),
  }
})

function connection(overrides: Partial<ConnectionSummary> = {}): ConnectionSummary {
  return {
    id: 'conn-1',
    workspace_id: 'ws-1',
    name: 'warehouse',
    host: 'warehouse.internal',
    port: 5432,
    database_name: 'analytics',
    username: 'etchbi_ro',
    is_sample: false,
    dataset_count: 2,
    dashboard_count: 1,
    last_query_at: '2026-07-31T17:32:00.000Z',
    health: 'ok',
    latency_ms: 46,
    checked_at: '2026-07-31T17:33:00.000Z',
    server_version: '16.2',
    error_detail: null,
    ...overrides,
  }
}

function dataset(overrides: Partial<ConnectionDatasetSummary> = {}): ConnectionDatasetSummary {
  return {
    id: 'ds-1',
    schema_name: 'public',
    table_name: 'orders',
    kind: 'table',
    admin_only: false,
    has_semantic_layer: true,
    described_column_count: 12,
    row_estimate: 2_400_000,
    last_refreshed_at: '2026-07-31T17:00:00.000Z',
    drift_column_count: 0,
    drift_detected_at: null,
    dashboard_count: 1,
    pin_count: 2,
    failed_pin_count: 0,
    can_chat: true,
    ...overrides,
  }
}

function detail(overrides: Partial<ConnectionDetail> = {}): ConnectionDetail {
  return {
    connection: connection(),
    datasets: [dataset()],
    probes: {
      window_hours: 24,
      buckets: [],
      last_success_at: null,
      failing_since: null,
      consecutive_failures: 0,
      p50_latency_ms: null,
      total_probes: 0,
    },
    activity: [],
    blast_radius: {
      dataset_count: 1,
      dashboard_count: 1,
      pin_count: 2,
      failed_pin_refresh_count: 0,
    },
    credentials_updated_at: null,
    relation_count: null,
    ...overrides,
  }
}

function removalImpact(overrides: Partial<ConnectionRemovalImpact> = {}): ConnectionRemovalImpact {
  return {
    connection_id: 'conn-1',
    dataset_count: 0,
    conversation_count: 0,
    pin_count: 0,
    dashboard_count: 0,
    active_job_count: 0,
    has_dependents: false,
    ...overrides,
  }
}

function relation(overrides: Partial<SchemaRelation> = {}): SchemaRelation {
  return {
    schema_name: 'public',
    relation_name: 'shipments',
    kind: 'table',
    row_estimate: 1_988_430,
    ...overrides,
  }
}

/** Reads whatever the route resolved to so navigation assertions don't need
 * to mock react-router internals — the same pattern the sibling index tests
 * use (a real MemoryRouter + Routes, asserted by what actually rendered). */
function RouteProbe({ testId }: { testId: string }) {
  const location = useLocation()
  return (
    <div data-testid={testId}>
      {location.pathname}
      {location.search}
      {location.hash}
    </div>
  )
}

function renderPage(initialEntry = '/connections/conn-1') {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="/connections" element={<RouteProbe testId="connections-index" />} />
        <Route path="/connections/:connectionId" element={<ConnectionDetailPage />} />
        <Route
          path="/datasets/:datasetId/settings"
          element={<RouteProbe testId="dataset-settings-route" />}
        />
        <Route path="/datasets/:datasetId/conversations" element={<RouteProbe testId="dataset-chat-route" />} />
        <Route path="/datasets/new" element={<RouteProbe testId="configurator-route" />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('ConnectionDetailPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowAllCapabilities)
  })

  it('shows a file connection without database details or actions', async () => {
    const user = userEvent.setup()
    vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(
      detail({ connection: connection({ engine: 'file', name: 'Imported sales' }), datasets: [] }),
    )

    renderPage()
    expect(await screen.findByRole('heading', { name: 'Imported sales' })).toBeInTheDocument()
    expect(screen.getByText('File import')).toBeInTheDocument()
    expect(screen.queryByText('warehouse.internal')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Credentials' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Test now' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Remove Imported sales' })).not.toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: /tables/i })).not.toBeInTheDocument()

    await user.keyboard('t2/{Backspace}')
    expect(connectionsApi.testConnection).not.toHaveBeenCalled()
    expect(connectionsApi.getConnectionSchema).not.toHaveBeenCalled()
    expect(connectionsApi.getConnectionRemovalImpact).not.toHaveBeenCalled()
  })

  it('renders the driver error and the matching remedy for an unreachable connection', async () => {
    vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(
      detail({
        connection: connection({
          health: 'unreachable',
          error_detail: 'connect ETIMEDOUT 10.4.0.18:5432 — no response from warehouse.internal',
          checked_at: '2026-07-31T17:33:00.000Z',
        }),
      }),
    )

    renderPage()

    expect(await screen.findByTestId('connection-verdict')).toBeInTheDocument()
    expect(
      screen.getByText('connect ETIMEDOUT 10.4.0.18:5432 — no response from warehouse.internal'),
    ).toBeInTheDocument()
    // unreachable's remedy set (connectionDetail.ts VERDICT_ACTIONS): retry is
    // primary, update-credentials and copy-error are the other two.
    expect(screen.getByRole('button', { name: /retry connection/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /update credentials/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /copy error/i })).toBeInTheDocument()
  })

  it('refuses to navigate a blocked dataset row and points back at the verdict', async () => {
    const user = userEvent.setup()
    vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(
      detail({
        connection: connection({ health: 'unreachable', error_detail: 'connect ETIMEDOUT' }),
        datasets: [
          dataset({
            id: 'ds-blocked',
            has_semantic_layer: true,
            drift_column_count: 0,
          }),
        ],
      }),
    )

    renderPage()

    const row = await screen.findByTestId('connection-dataset-row')
    await user.click(row)

    // Still on the connection detail page — no dataset route rendered.
    expect(screen.queryByTestId('dataset-settings-route')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Connection detail page')).toBeInTheDocument()
    expect(
      await screen.findByText(/can't answer anything until the connection is back/i),
    ).toBeInTheDocument()
  })

  it('routes a drifted dataset to the semantic layer even while the connection is down', async () => {
    const user = userEvent.setup()
    vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(
      detail({
        connection: connection({ health: 'unreachable', error_detail: 'connect ETIMEDOUT' }),
        datasets: [
          dataset({
            id: 'ds/drift',
            has_semantic_layer: true,
            drift_column_count: 2,
          }),
        ],
      }),
    )

    renderPage()

    const row = await screen.findByTestId('connection-dataset-row')
    await user.click(row)

    expect((await screen.findByTestId('dataset-settings-route')).textContent).toBe(
      '/datasets/ds%2Fdrift/settings#semantic',
    )
  })

  it('routes a healthy dataset to its encoded schema tab', async () => {
    const user = userEvent.setup()
    vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(
      detail({ datasets: [dataset({ id: 'ds/healthy' })] }),
    )

    renderPage()

    await user.click(await screen.findByTestId('connection-dataset-row'))

    expect((await screen.findByTestId('dataset-settings-route')).textContent).toBe(
      '/datasets/ds%2Fhealthy/settings#schema',
    )
  })

  it('opens an encoded chat route from a down connection', async () => {
    const user = userEvent.setup()
    vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(
      detail({
        connection: connection({ health: 'unreachable', error_detail: 'connect ETIMEDOUT' }),
        datasets: [dataset({ id: 'ds/chat' })],
      }),
    )

    renderPage()

    await user.click(await screen.findByRole('button', { name: /open chat on public\.orders/i }))

    expect((await screen.findByTestId('dataset-chat-route')).textContent).toBe(
      '/datasets/ds%2Fchat/conversations',
    )
  })

  it('opens the semantic layer at an encoded hash destination', async () => {
    const user = userEvent.setup()
    vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(
      detail({ datasets: [dataset({ id: 'ds/semantic' })] }),
    )

    renderPage()

    await user.click(
      await screen.findByRole('button', { name: /semantic layer for public\.orders/i }),
    )

    expect((await screen.findByTestId('dataset-settings-route')).textContent).toBe(
      '/datasets/ds%2Fsemantic/settings#semantic',
    )
  })

  it('encodes configure-as-dataset query parameters', async () => {
    const user = userEvent.setup()
    vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(detail())
    vi.mocked(connectionsApi.getConnectionSchema).mockResolvedValue([
      relation({ schema_name: 'odd schema', relation_name: 'table/name' }),
    ])
    vi.mocked(connectionsApi.getRelationColumns).mockResolvedValue([])

    renderPage('/connections/conn%2Fprimary')

    await user.click(await screen.findByRole('tab', { name: /tables/i }))
    await user.click(await screen.findByTestId('connection-relation-row'))
    await user.click(await screen.findByRole('button', { name: /configure as dataset/i }))

    expect((await screen.findByTestId('configurator-route')).textContent).toBe(
      '/datasets/new?connection=conn%2Fprimary&schema=odd+schema&table=table%2Fname',
    )
  })

  it('renders a distinct message for a 403 (forbidden) load', async () => {
    vi.mocked(connectionsApi.getConnectionDetail).mockRejectedValue(
      new ConnectionsApiError(
        'PermissionDenied',
        'Missing capability: view_connections',
        403,
      ),
    )

    renderPage()

    expect(
      await screen.findByText(/you can see this connection exists, not its schema/i),
    ).toBeInTheDocument()
    expect(screen.queryByText(/this connection is gone/i)).not.toBeInTheDocument()
  })

  it('never offers the previous Connection address on a missing Connection route', async () => {
    const user = userEvent.setup()
    vi.mocked(connectionsApi.getConnectionDetail)
      .mockResolvedValueOnce(detail())
      .mockRejectedValueOnce(new ConnectionsApiError('Not found', 'Connection not found', 404))
    render(
      <MemoryRouter initialEntries={['/connections/conn-1']}>
        <Link to="/connections/missing">Open another Connection</Link>
        <Routes>
          <Route path="/connections/:connectionId" element={<ConnectionDetailPage />} />
        </Routes>
      </MemoryRouter>,
    )
    await screen.findByRole('button', { name: 'Test now' })
    await user.click(screen.getByRole('link', { name: 'Open another Connection' }))
    expect(await screen.findByText(/this connection is gone/i)).toBeInTheDocument()
    expect(screen.getByRole('alert')).not.toHaveTextContent('warehouse.internal')
    expect(screen.queryByRole('button', { name: 'copy' })).not.toBeInTheDocument()
  })

  it('retries a failed detail request and opens the tables of an empty database', async () => {
    const user = userEvent.setup()
    vi.mocked(connectionsApi.getConnectionDetail)
      .mockRejectedValueOnce(new Error('Temporary error'))
      .mockResolvedValueOnce(detail({ datasets: [] }))
    vi.mocked(connectionsApi.getConnectionSchema).mockResolvedValue([])
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Retry' }))
    expect(await screen.findByRole('tab', { name: /tables/i })).toHaveAttribute('aria-selected', 'true')
    expect(connectionsApi.getConnectionDetail).toHaveBeenCalledTimes(2)
  })

  it('renders a distinct message for a 404 (not found) load', async () => {
    vi.mocked(connectionsApi.getConnectionDetail).mockRejectedValue(
      // A bare 404 carries no typed `code` — the status is the only signal.
      new ConnectionsApiError(
        'ConnectionsApiError',
        'Connection not found for workspace',
        404,
      ),
    )

    renderPage()

    expect(await screen.findByText(/this connection is gone/i)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /back to connections/i })).toHaveAttribute(
      'href',
      '/connections',
    )
    expect(screen.queryByText(/you can see this connection exists/i)).not.toBeInTheDocument()
  })

  it('does not report a server error as a deleted connection', async () => {
    // The defect this page was rebuilt to kill: a 5xx once rendered as
    // "Connection not found.", telling the user their database was gone.
    vi.mocked(connectionsApi.getConnectionDetail).mockRejectedValue(
      new ConnectionsApiError('ConnectionsApiError', 'Request failed with status 503', 503),
    )

    renderPage()

    expect(await screen.findByText(/request failed with status 503/i)).toBeInTheDocument()
    expect(screen.queryByText(/this connection is gone/i)).not.toBeInTheDocument()
  })

  it('queues a real refresh and reports the job count, not a fake success', async () => {
    const user = userEvent.setup()
    vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(
      detail({ connection: connection({ health: 'ok' }) }),
    )
    vi.mocked(connectionsApi.refreshConnectionPins).mockResolvedValue({ queued: 4 })

    renderPage()
    await screen.findByTestId('connection-verdict')
    await user.click(screen.getByRole('button', { name: /refresh all/i }))

    // No dataset id: the whole connection.
    await waitFor(() => {
      expect(connectionsApi.refreshConnectionPins).toHaveBeenCalledWith('conn-1', undefined)
    })
    expect(await screen.findByText(/queued 4 pin refreshes/i)).toBeInTheDocument()
  })

  it('drops stale tables and columns on loss of SELECT and reloads on recovery', async () => {
    const user = userEvent.setup()
    const healthy = {
      ok: true, health: 'ok' as const, latency_ms: 20, server_version: '16.2',
      is_read_only: true, table_count: 1, readable_schemas: ['public'],
      error_code: null, error_detail: null,
    }
    vi.mocked(connectionsApi.getConnectionDetail)
      .mockResolvedValueOnce(detail({ datasets: [] }))
      .mockResolvedValueOnce(detail({ datasets: [], connection: connection({ health: 'missing_select' }) }))
      .mockResolvedValueOnce(detail({ datasets: [] }))
    vi.mocked(connectionsApi.testConnection)
      .mockResolvedValueOnce({ ...healthy, ok: false, health: 'missing_select', table_count: 0 })
      .mockResolvedValueOnce(healthy)
    vi.mocked(connectionsApi.getConnectionSchema).mockResolvedValue([relation()])
    vi.mocked(connectionsApi.getRelationColumns)
      .mockResolvedValueOnce([{ name: 'old_column', data_type: 'text', is_nullable: true }])
      .mockResolvedValueOnce([{ name: 'new_column', data_type: 'text', is_nullable: true }])

    renderPage()
    await user.click(await screen.findByTestId('connection-relation-row'))
    expect(await screen.findByText('old_column')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Test now' }))
    await waitFor(() => expect(screen.queryByTestId('connection-relation-row')).toBeNull())
    expect(screen.queryByText('old_column')).toBeNull()
    expect(screen.queryByRole('searchbox')).toBeNull()
    expect(screen.queryByText(/loading tables/i)).toBeNull()
    expect(connectionsApi.getConnectionSchema).toHaveBeenCalledTimes(1)

    await user.click(screen.getByRole('button', { name: 'Test now' }))
    await user.click(await screen.findByTestId('connection-relation-row'))
    expect(await screen.findByText('new_column')).toBeInTheDocument()
    expect(screen.queryByText('old_column')).toBeNull()
    expect(connectionsApi.getConnectionSchema).toHaveBeenCalledTimes(2)
  })

  it('does not accept late column names from the previous checked connection', async () => {
    const user = userEvent.setup()
    let resolveOld: (columns: RelationColumn[]) => void = () => {}
    const old = new Promise<RelationColumn[]>((resolve) => { resolveOld = resolve })
    vi.mocked(connectionsApi.getConnectionDetail)
      .mockResolvedValueOnce(detail({ datasets: [] }))
      .mockResolvedValueOnce(detail({ datasets: [], connection: connection({ username: 'new_role' }) }))
    vi.mocked(connectionsApi.testConnection).mockResolvedValue({
      ok: true, health: 'ok', latency_ms: 10, server_version: '16.2', table_count: 1,
      is_read_only: true, readable_schemas: ['public'], error_code: null, error_detail: null,
    })
    vi.mocked(connectionsApi.getConnectionSchema).mockResolvedValue([relation()])
    vi.mocked(connectionsApi.getRelationColumns)
      .mockReturnValueOnce(old)
      .mockResolvedValueOnce([{ name: 'new_amount', data_type: 'numeric', is_nullable: true }])

    renderPage()
    await user.click(await screen.findByTestId('connection-relation-row'))
    await user.click(screen.getByRole('button', { name: 'Test now' }))
    await waitFor(() => expect(connectionsApi.getConnectionSchema).toHaveBeenCalledTimes(2))
    await user.click(await screen.findByTestId('connection-relation-row'))
    expect(await screen.findByText('new_amount')).toBeInTheDocument()
    await act(async () => {
      resolveOld([{ name: 'old_amount', data_type: 'numeric', is_nullable: true }])
      await old
    })
    expect(screen.getByText('new_amount')).toBeInTheDocument()
    expect(screen.queryByText('old_amount')).toBeNull()
  })

  it('discards the old schema when a retest succeeds but the detail reload fails', async () => {
    const user = userEvent.setup()
    vi.mocked(connectionsApi.getConnectionDetail)
      .mockResolvedValueOnce(detail({ datasets: [] }))
      .mockRejectedValueOnce(new Error('Could not reload this connection'))
    vi.mocked(connectionsApi.testConnection).mockResolvedValue({
      ok: true, health: 'ok', latency_ms: 10, server_version: '16.2', table_count: 1,
      is_read_only: true, readable_schemas: ['public'], error_code: null, error_detail: null,
    })
    vi.mocked(connectionsApi.getConnectionSchema).mockResolvedValue([relation()])
    renderPage()
    await screen.findByTestId('connection-relation-row')
    await user.click(screen.getByRole('button', { name: 'Test now' }))
    await waitFor(() => expect(screen.queryByTestId('connection-relation-row')).toBeNull())
    expect(screen.getByText('Could not reload this connection')).toBeInTheDocument()
  })

  it('can retry a failed catalog load without leaving the Tables tab', async () => {
    const user = userEvent.setup()
    vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(detail({ datasets: [] }))
    vi.mocked(connectionsApi.getConnectionSchema)
      .mockRejectedValueOnce(new Error('Connection lost'))
      .mockResolvedValueOnce([relation()])

    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Retry' }))
    expect(await screen.findByTestId('connection-relation-row')).toBeInTheDocument()
    expect(connectionsApi.getConnectionSchema).toHaveBeenCalledTimes(2)
  })

  it('shows the schema error instead of hanging on "Loading tables…"', async () => {
    // Both halves of this were live bugs a green suite hid, because every
    // other test resolves getConnectionSchema. A failed fetch leaves
    // `relations` null, and the render checked null-ness before the error
    // status, so the one case that matters — a connection that is down —
    // could only ever render the loading state.
    const user = userEvent.setup()
    vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(detail())
    vi.mocked(connectionsApi.getConnectionSchema).mockRejectedValue(
      new Error('Unable to connect to database.'),
    )

    renderPage()
    await screen.findByTestId('connection-verdict')
    await user.click(screen.getByRole('tab', { name: /tables/i }))

    expect(
      await screen.findByText(/could not load the schema for this connection/i),
    ).toBeInTheDocument()
    expect(screen.getByText(/unable to connect to database/i)).toBeInTheDocument()
    expect(screen.queryByText(/loading tables/i)).not.toBeInTheDocument()
  })

  it('recovers when the tab is left before a slow schema fetch lands', async () => {
    // The once-per-connection guard and the effect's ignore-flag deadlock
    // each other: leaving the tab mid-request marks the only in-flight fetch
    // ignored, while the guard blocks a replacement — so coming back shows
    // "Loading tables…" forever. Opening a slow connection and clicking away
    // is an ordinary thing to do, and slow is exactly what an ailing
    // warehouse is.
    const user = userEvent.setup()
    let resolveSchema: (rows: SchemaRelation[]) => void = () => {}
    vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(detail())
    vi.mocked(connectionsApi.getConnectionSchema).mockReturnValue(
      new Promise<SchemaRelation[]>((resolve) => {
        resolveSchema = resolve
      }),
    )

    renderPage()
    await screen.findByTestId('connection-verdict')
    await user.click(screen.getByRole('tab', { name: /tables/i }))
    await user.click(screen.getByRole('tab', { name: /datasets/i }))

    // The abandoned request lands with nobody listening.
    resolveSchema([relation()])
    vi.mocked(connectionsApi.getConnectionSchema).mockResolvedValue([relation()])

    await user.click(screen.getByRole('tab', { name: /tables/i }))

    expect(await screen.findByText(relation().relation_name)).toBeInTheDocument()
    expect(screen.queryByText(/loading tables/i)).not.toBeInTheDocument()
  })

  it('does not fetch relations until the Tables tab is opened', async () => {
    const user = userEvent.setup()
    vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(detail())
    vi.mocked(connectionsApi.getConnectionSchema).mockResolvedValue([relation()])

    renderPage()

    await screen.findByTestId('connection-verdict')
    expect(connectionsApi.getConnectionSchema).not.toHaveBeenCalled()

    await user.click(screen.getByRole('tab', { name: /tables/i }))

    await waitFor(() => expect(connectionsApi.getConnectionSchema).toHaveBeenCalledTimes(1))
    expect(connectionsApi.getConnectionSchema).toHaveBeenCalledWith('conn-1')
  })

  it('loads the column peek when an unconfigured relation is expanded', async () => {
    const user = userEvent.setup()
    vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(detail())
    vi.mocked(connectionsApi.getConnectionSchema).mockResolvedValue([
      relation({ schema_name: 'public', relation_name: 'shipments', row_estimate: 1_988_430 }),
    ])
    const columns: RelationColumn[] = [
      { name: 'order_id', data_type: 'uuid', is_nullable: false },
      { name: 'carrier', data_type: 'text', is_nullable: true },
    ]
    vi.mocked(connectionsApi.getRelationColumns).mockResolvedValue(columns)

    renderPage()

    await user.click(await screen.findByRole('tab', { name: /tables/i }))
    const row = await screen.findByTestId('connection-relation-row')
    expect(connectionsApi.getRelationColumns).not.toHaveBeenCalled()

    await user.click(row)

    await waitFor(() =>
      expect(connectionsApi.getRelationColumns).toHaveBeenCalledWith(
        'conn-1',
        'public',
        'shipments',
      ),
    )
    expect(await screen.findByText('order_id')).toBeInTheDocument()
    expect(screen.getByText('carrier')).toBeInTheDocument()

    // Collapsing and re-expanding reuses the cache — no second fetch.
    await user.click(row)
    await user.click(row)
    expect(connectionsApi.getRelationColumns).toHaveBeenCalledTimes(1)
  })

  // Slice A item 4: the index page and the detail page must show identical,
  // server-derived removal impact — both go through the same
  // `getConnectionRemovalImpact` call, keyed only by connection id, never a
  // page-local blast-radius derivation.
  describe('remove connection', () => {
    it('shows the same server-derived blocked state as the index page, and never the raw 409 string', async () => {
      const user = userEvent.setup()
      vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(detail())
      vi.mocked(connectionsApi.getConnectionRemovalImpact).mockResolvedValue(
        removalImpact({
          dataset_count: 2,
          conversation_count: 9,
          pin_count: 4,
          dashboard_count: 1,
          active_job_count: 0,
          has_dependents: true,
        }),
      )

      renderPage()
      await screen.findByTestId('connection-verdict')

      const trigger = screen.getByRole('button', { name: /remove warehouse/i })
      await user.click(trigger)

      expect(connectionsApi.getConnectionRemovalImpact).toHaveBeenCalledWith('conn-1')

      const blocked = await screen.findByTestId('connection-removal-blocked')
      expect(blocked).toHaveTextContent(/(?<!\d\s)2 datasets/)
      expect(blocked).toHaveTextContent(/(?<!\d\s)9 conversations/)
      expect(blocked).toHaveTextContent(/(?<!\d\s)4 pins/)
      expect(blocked).toHaveTextContent(/(?<!\d\s)1 dashboard/)

      expect(screen.queryByText(/request failed with status 409/i)).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /^remove connection$/i })).not.toBeInTheDocument()
      expect(connectionsApi.deleteConnection).not.toHaveBeenCalled()

      // Cancel returns focus to the trigger that opened the dialog.
      await user.click(screen.getByRole('button', { name: /^cancel$/i }))
      await waitFor(() => expect(trigger).toHaveFocus())
    })

    it('deletes a dependency-free connection and navigates back to the index', async () => {
      const user = userEvent.setup()
      vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(
        detail({ connection: connection({ dataset_count: 0, dashboard_count: 0 }) }),
      )
      vi.mocked(connectionsApi.getConnectionRemovalImpact).mockResolvedValue(removalImpact())
      vi.mocked(connectionsApi.deleteConnection).mockResolvedValue(undefined)

      renderPage()
      await screen.findByTestId('connection-verdict')

      await user.click(screen.getByRole('button', { name: /remove warehouse/i }))
      const removeButton = await screen.findByRole('button', { name: /^remove connection$/i })
      await user.click(removeButton)

      await waitFor(() => expect(connectionsApi.deleteConnection).toHaveBeenCalledWith('conn-1'))
      expect((await screen.findByTestId('connections-index')).textContent).toBe('/connections')
    })

    it('returns focus to the trigger when the impact fetch fails, with no fabricated counts', async () => {
      const user = userEvent.setup()
      vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(detail())
      vi.mocked(connectionsApi.getConnectionRemovalImpact).mockRejectedValue(
        new Error('Network error'),
      )

      renderPage()
      await screen.findByTestId('connection-verdict')

      const trigger = screen.getByRole('button', { name: /remove warehouse/i })
      await user.click(trigger)

      const errorPanel = await screen.findByTestId('connection-removal-impact-error')
      expect(errorPanel).toHaveTextContent('Network error')
      expect(screen.queryByTestId('connection-removal-blocked')).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /^remove connection$/i })).not.toBeInTheDocument()

      await user.click(screen.getByRole('button', { name: /^cancel$/i }))
      await waitFor(() => expect(trigger).toHaveFocus())
    })
  })

  // ─── UX-006 Slice C item 3: management actions vs read-only detail ───────

  describe('a view_connections-only role sees the detail without management actions', () => {
    beforeEach(() => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(
        allow('view_connections', 'view_dataset', 'dashboard_view'),
      )
    })

    it('hides Test now, Credentials, and Remove from the header', async () => {
      vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(detail())
      renderPage()
      await screen.findByTestId('connection-verdict')

      expect(screen.queryByRole('button', { name: /test connection/i })).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /^credentials$/i })).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /remove warehouse/i })).not.toBeInTheDocument()
    })

    it('drops the verdict\'s management action but keeps the read-only verdict itself', async () => {
      vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(
        detail({ connection: connection({ health: 'unreachable', error_detail: 'connect ETIMEDOUT' }) }),
      )
      renderPage()

      expect(await screen.findByTestId('connection-verdict')).toBeInTheDocument()
      expect(screen.getByText(/connect ETIMEDOUT/i)).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /retry connection/i })).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /update credentials/i })).not.toBeInTheDocument()
      // copy-error is a clipboard-only read of the driver error already on
      // the page, with no backend request behind it — it stays.
      expect(screen.getByRole('button', { name: /copy error/i })).toBeInTheDocument()
    })

    it('hides "Refresh all" and the per-dataset refresh icon (pin_create, not held)', async () => {
      vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(detail())
      renderPage()
      await screen.findByTestId('connection-verdict')

      expect(screen.queryByRole('button', { name: /refresh all/i })).not.toBeInTheDocument()
      expect(
        screen.queryByRole('button', { name: /^refresh public\.orders$/i }),
      ).not.toBeInTheDocument()
    })

    it('hides the "Open chat" icon on a dataset row (chat_dataset not held)', async () => {
      vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(detail())
      renderPage()
      await screen.findByTestId('connection-verdict')

      expect(
        screen.queryByRole('button', { name: /open chat on public\.orders/i }),
      ).not.toBeInTheDocument()
    })

    it('renders "Used by" as plain text, not a link to the remove dialog', async () => {
      vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(detail())
      renderPage()
      await screen.findByTestId('connection-verdict')

      expect(screen.queryByRole('button', { name: /see blast radius/i })).not.toBeInTheDocument()
      expect(screen.getByText(/see blast radius/i)).toBeInTheDocument()
    })

    it('hides "Configure as dataset" on an unconfigured relation (run_configurator not held)', async () => {
      const user = userEvent.setup()
      vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(detail())
      vi.mocked(connectionsApi.getConnectionSchema).mockResolvedValue([relation()])
      vi.mocked(connectionsApi.getRelationColumns).mockResolvedValue([])

      renderPage()
      await user.click(await screen.findByRole('tab', { name: /tables/i }))
      await user.click(await screen.findByTestId('connection-relation-row'))

      expect(await screen.findByText(/0 columns/i)).toBeInTheDocument()
      expect(
        screen.queryByRole('button', { name: /configure as dataset/i }),
      ).not.toBeInTheDocument()
      expect(screen.getByRole('button', { name: /copy select/i })).toBeInTheDocument()
    })

    it('never issues a management request even from the keyboard shortcuts that used to fire them', async () => {
      const user = userEvent.setup()
      vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(detail())
      renderPage()
      await screen.findByTestId('connection-verdict')

      await user.keyboard('t')
      await user.keyboard('{Backspace}')

      expect(connectionsApi.testConnection).not.toHaveBeenCalled()
      expect(screen.queryByRole('heading', { name: /remove warehouse\?/i })).not.toBeInTheDocument()
    })

    it('does not preload the protected privilege snippet for a read-write connection', async () => {
      vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(
        detail({ connection: connection({ health: 'read_write' }) }),
      )

      renderPage()
      await screen.findByTestId('connection-verdict')

      expect(connectionsApi.fetchPrivilegeSnippet).not.toHaveBeenCalled()
      expect(screen.queryByText('Loading grant SQL…')).not.toBeInTheDocument()
    })
  })

  it('a Member with a view-only dataset grant has no Chat affordance', async () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(
      allow('view_connections', 'view_dataset', 'chat_dataset', 'dashboard_view'),
    )
    vi.mocked(connectionsApi.getConnectionDetail).mockResolvedValue(
      detail({ datasets: [dataset({ can_chat: false })] }),
    )

    renderPage()
    await screen.findByTestId('connection-verdict')

    expect(
      screen.queryByRole('button', { name: /open chat on public\.orders/i }),
    ).not.toBeInTheDocument()
  })
})
