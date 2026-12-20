import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'

import { ConnectionsPage } from '@/features/connections/ConnectionsPage'
import * as connectionsApi from '@/features/connections/api'
import type { ConnectionRemovalImpact, ConnectionSummary } from '@/features/connections/api'
import * as datasetsApi from '@/features/datasets/api'
import { getActiveWorkspaceId } from '@/lib/auth'
import { capabilitiesForRole, type CapabilityString } from '@/lib/capabilities'
import * as capabilityContext from '@/lib/useCapabilities'

vi.mock('@/features/connections/api', async () => {
  const actual = await vi.importActual<typeof import('@/features/connections/api')>(
    '@/features/connections/api',
  )
  return {
    ...actual,
    listConnections: vi.fn(),
    createConnection: vi.fn(),
    updateConnection: vi.fn(),
    deleteConnection: vi.fn(),
    testConnection: vi.fn(),
    testConnectionDraft: vi.fn(),
    fetchPrivilegeSnippet: vi.fn(),
    getConnectionRemovalImpact: vi.fn(),
  }
})

function removalImpact(overrides: Partial<ConnectionRemovalImpact> = {}): ConnectionRemovalImpact {
  return {
    connection_id: 'c1',
    dataset_count: 0,
    conversation_count: 0,
    pin_count: 0,
    dashboard_count: 0,
    active_job_count: 0,
    has_dependents: false,
    ...overrides,
  }
}

// Only the sample-data empty-state action reaches into the datasets feature —
// stub it so importing the module never fires a real request.
vi.mock('@/features/datasets/api', () => ({
  provisionSampleDataset: vi.fn(),
}))

vi.mock('@/lib/useCapabilities', () => ({
  useCapabilities: vi.fn(),
}))

/** Same pattern as DatasetsListPage.test.tsx: most tests here are about the
 * index's own search/filter/group/removal behaviour rather than the capability
 * policy, so the default grants everything and the dedicated describe block
 * below drives each role from one fixture mirroring
 * `backend/permissions/resolver.py`'s matrix. */
const allowAllCapabilities = { hasCapability: () => true, hasAnyCapability: () => true }

const ROLE_CAPABILITIES: Record<'admin' | 'member' | 'viewer', readonly CapabilityString[]> = {
  admin: capabilitiesForRole('admin'),
  member: capabilitiesForRole('member'),
  viewer: capabilitiesForRole('viewer'),
}

function allowCapabilities(granted: readonly CapabilityString[]) {
  return {
    hasCapability: (capability: CapabilityString) => granted.includes(capability),
    hasAnyCapability: (capabilities: readonly CapabilityString[]) =>
      capabilities.some((capability) => granted.includes(capability)),
  }
}

function allowRole(role: keyof typeof ROLE_CAPABILITIES) {
  return allowCapabilities(ROLE_CAPABILITIES[role])
}

const MOCK_CONNECTION: ConnectionSummary = {
  id: 'conn-1',
  workspace_id: 'ws-1',
  name: 'Warehouse',
  host: 'warehouse.internal',
  port: 5432,
  database_name: 'analytics',
  username: 'etchbi_ro',
  is_sample: false,
  dataset_count: 0,
  dashboard_count: 0,
  last_query_at: null,
  health: 'ok',
  latency_ms: 34,
  checked_at: null,
  server_version: '15.4',
  error_detail: null,
}

function connection(overrides: Partial<ConnectionSummary> = {}): ConnectionSummary {
  return { ...MOCK_CONNECTION, ...overrides }
}

function RouteProbe({ testId }: { testId: string }) {
  const location = useLocation()
  return <div data-testid={testId}>{`${location.pathname}${location.search}`}</div>
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/connections']}>
      <Routes>
        <Route path="/connections" element={<ConnectionsPage />} />
        <Route
          path="/connections/:connectionId"
          element={<RouteProbe testId="connection-detail-page" />}
        />
        <Route path="/datasets/new" element={<RouteProbe testId="configurator-page" />} />
        <Route
          path="/datasets/:datasetId/conversations"
          element={<RouteProbe testId="dataset-chat-page" />}
        />
      </Routes>
    </MemoryRouter>,
  )
}

/** Opens the rotate-credentials dialog from a row's "credentials" action —
 * the only way this dialog opens now that creating a connection is the full
 * `/connections/new` page instead. */
async function openCredentialsDialog(connectionName: string) {
  fireEvent.click(
    await screen.findByRole('button', {
      name: new RegExp(`update credentials for ${connectionName}`, 'i'),
    }),
  )
}

function fillCredentialFields(values: {
  host: string
  port: string
  database: string
  username: string
  password: string
}) {
  fireEvent.change(screen.getByLabelText('Host'), { target: { value: values.host } })
  fireEvent.change(screen.getByLabelText('Port'), { target: { value: values.port } })
  fireEvent.change(screen.getByLabelText('Database'), { target: { value: values.database } })
  fireEvent.change(screen.getByLabelText('Username'), { target: { value: values.username } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: values.password } })
}

describe('ConnectionsPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowAllCapabilities)
  })

  it('loads and renders the current workspace connections', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([
      connection({
        name: 'Warehouse',
        host: 'warehouse.internal',
        port: 5432,
        database_name: 'analytics',
        username: 'etchbi_ro',
      }),
    ])

    renderPage()

    // The DSN line replaces the old four labelled columns.
    const row = await screen.findByRole('link', { name: 'Warehouse' })
    expect(row).toHaveTextContent('etchbi_ro@warehouse.internal:5432/analytics')
  })

  it('changes the connection grouping from the editorial dropdown', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([connection()])
    const groupingKey = `etchbi.connections.grouping.${getActiveWorkspaceId()}`
    const previousGrouping = window.localStorage.getItem(groupingKey)

    try {
      renderPage()
      await screen.findByRole('link', { name: 'Warehouse' })

      const groupingSelect = screen.getByRole('combobox', { name: 'Group connections' })
      await userEvent.click(groupingSelect)
      await userEvent.click(screen.getByRole('option', { name: 'Group: host' }))

      expect(groupingSelect).toHaveTextContent('Group: host')
    } finally {
      if (previousGrouping === null) window.localStorage.removeItem(groupingKey)
      else window.localStorage.setItem(groupingKey, previousGrouping)
    }
  })

  // Creating a connection is now the full `/connections/new` page (comp
  // 1b/1c) — this header action is a typed-route Link, not a dialog opener.
  // The test-then-save happy path for that page lives in
  // AddConnectionPage.test.tsx.
  it('links "Add connection" to the add-connection page', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([connection()])

    renderPage()
    await screen.findByRole('link', { name: 'Warehouse' })

    expect(screen.getByRole('link', { name: /^add connection$/i })).toHaveAttribute(
      'href',
      '/connections/new',
    )
  })

  it('keeps the saved StarRocks CA until cleared and requires a new test', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([
      connection({ engine: 'starrocks', tls_mode: 'verify_identity', tls_ca_pem: 'saved CA' }),
    ])
    vi.mocked(connectionsApi.testConnectionDraft).mockResolvedValue({
      ok: true, health: 'ok', latency_ms: 22, server_version: '3.5',
      is_read_only: true, table_count: 12, readable_schemas: [],
      error_code: null, error_detail: null,
    })
    renderPage()
    await openCredentialsDialog('Warehouse')
    const ca = screen.getByLabelText(/Custom CA certificate/)
    expect(ca).toHaveValue('saved CA')
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'new' } })
    const test = screen.getByRole('button', { name: /test connection/i })
    const save = screen.getByRole('button', { name: /save connection/i })
    fireEvent.click(test)
    await waitFor(() => expect(save).toBeEnabled())
    expect(connectionsApi.testConnectionDraft).toHaveBeenLastCalledWith(
      expect.objectContaining({ tls_mode: 'verify_identity', tls_ca_pem: 'saved CA' }),
    )
    fireEvent.change(ca, { target: { value: '' } })
    expect(save).toBeDisabled()
    fireEvent.click(test)
    await waitFor(() => expect(save).toBeEnabled())
    expect(connectionsApi.testConnectionDraft).toHaveBeenLastCalledWith(
      expect.objectContaining({ tls_ca_pem: null }),
    )
  })

  it.each([true, false])('keeps verified TLS set to %s when rotating credentials', async (tls) => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([connection({ id: 'c1', tls })])
    vi.mocked(connectionsApi.testConnectionDraft).mockResolvedValue({
      ok: true,
      health: 'ok',
      latency_ms: 22,
      server_version: '15.4',
      is_read_only: true,
      table_count: 12,
      readable_schemas: [],
      error_code: null,
      error_detail: null,
    })
    vi.mocked(connectionsApi.updateConnection).mockResolvedValue(
      connection({
        id: 'c1',
        name: 'Warehouse',
        host: 'warehouse.internal',
        database_name: 'analytics',
        username: 'readonly',
      }),
    )

    renderPage()
    await screen.findByRole('link', { name: 'Warehouse' })
    await openCredentialsDialog('Warehouse')
    const check = screen.getByRole('checkbox', { name: 'Require verified TLS' })
    expect(check).toHaveProperty('checked', tls)
    fillCredentialFields({
      host: 'warehouse.internal',
      port: '5432',
      database: 'analytics',
      username: 'readonly',
      password: 'super-secret',
    })

    // Save is locked until a test has run.
    expect(screen.getByRole('button', { name: /save connection/i })).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: /test connection/i }))

    expect(await screen.findByText(/connected — 12 tables readable/i)).toBeInTheDocument()
    // `testConnectionDraft` needs a full `CreateConnectionInput`, so the
    // dialog fills in the connection's own (unchanged) name — rotating
    // credentials never edits the display name.
    expect(connectionsApi.testConnectionDraft).toHaveBeenCalledWith({
      name: 'Warehouse',
      tls,
      host: 'warehouse.internal',
      port: 5432,
      database_name: 'analytics',
      username: 'readonly',
      password: 'super-secret',
    })
    expect(screen.getByRole('button', { name: /save connection/i })).toBeEnabled()

    fireEvent.click(screen.getByRole('button', { name: /save connection/i }))

    await waitFor(() => {
      expect(connectionsApi.updateConnection).toHaveBeenCalledWith('c1', {
        tls,
        host: 'warehouse.internal',
        port: 5432,
        database_name: 'analytics',
        username: 'readonly',
        password: 'super-secret',
      })
    })
  })

  it('names a read-write test failure and offers the grant-SQL fix', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([connection({ id: 'c1' })])
    vi.mocked(connectionsApi.testConnectionDraft).mockResolvedValue({
      ok: true,
      health: 'read_write',
      latency_ms: 18,
      server_version: '15.4',
      is_read_only: false,
      table_count: 9,
      readable_schemas: [],
      error_code: null,
      error_detail: null,
    })
    vi.mocked(connectionsApi.fetchPrivilegeSnippet).mockResolvedValue(
      'GRANT SELECT ON ALL TABLES IN SCHEMA public TO "writer";',
    )
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.assign(navigator, { clipboard: { writeText } })

    renderPage()
    await screen.findByRole('link', { name: 'Warehouse' })
    await openCredentialsDialog('Warehouse')
    fillCredentialFields({
      host: 'warehouse.internal',
      port: '5432',
      database: 'analytics',
      username: 'writer',
      password: 'super-secret',
    })
    fireEvent.click(screen.getByRole('button', { name: /test connection/i }))

    expect(await screen.findByText(/this role can write — read-only required/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /save connection/i })).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: /copy grant sql/i }))

    await waitFor(() => {
      expect(connectionsApi.fetchPrivilegeSnippet).toHaveBeenCalledWith({
        databaseName: 'analytics',
        roleName: 'etchbi_readonly',
      })
      expect(writeText).toHaveBeenCalledWith(
        'GRANT SELECT ON ALL TABLES IN SCHEMA public TO "writer";',
      )
    })
  })

  it('navigates to the connection detail page from a healthy row', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([connection()])

    renderPage()
    await userEvent.click(await screen.findByRole('link', { name: 'Warehouse' }))
    expect(await screen.findByTestId('connection-detail-page')).toBeInTheDocument()
  })

  it('excludes file connections from database actions and bulk testing', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([
      connection(),
      connection({ id: 'file-1', engine: 'file', name: 'Imported sales' }),
    ])
    vi.mocked(connectionsApi.testConnection).mockResolvedValue({
      ok: true, health: 'ok', latency_ms: 10, server_version: null, is_read_only: true,
      table_count: null, readable_schemas: [], error_code: null, error_detail: null,
    })

    renderPage()
    expect(await screen.findByRole('link', { name: 'Imported sales' })).toHaveTextContent('File import')
    expect(screen.queryByRole('button', { name: /credentials for imported sales/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /test imported sales/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /remove imported sales/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /new dataset on imported sales/i })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Test all' }))
    await screen.findByText('Tested all connections.')
    expect(connectionsApi.testConnection).toHaveBeenCalledExactlyOnceWith('conn-1')
  })

  it('routes a missing SELECT reader to recovery without offering a new Dataset', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([
      connection({ health: 'missing_select' }),
    ])
    renderPage()
    const row = await screen.findByRole('link', { name: 'Warehouse' })
    expect(screen.queryByRole('link', { name: /new dataset on warehouse/i })).not.toBeInTheDocument()
    fireEvent.click(row)
    expect(await screen.findByText(/no readable tables or views\./i)).toBeInTheDocument()
    fireEvent.click(row)
    expect(await screen.findByText('/connections/conn-1')).toBeInTheDocument()
  })

  it('encodes connection destinations in row links and shortcuts', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([
      connection({ id: 'conn/primary' }),
    ])

    renderPage()

    const row = await screen.findByRole('link', { name: 'Warehouse' })
    expect(row).toHaveAttribute('href', '/connections/conn%2Fprimary')
    expect(screen.getByRole('link', { name: /new dataset on warehouse/i })).toHaveAttribute(
      'href',
      '/datasets/new?connection=conn%2Fprimary',
    )

    fireEvent.keyDown(document, { key: 'ArrowDown' })
    fireEvent.keyDown(document, { key: 'Enter', shiftKey: true })

    expect((await screen.findByTestId('configurator-page')).textContent).toBe(
      '/datasets/new?connection=conn%2Fprimary',
    )
  })

  it('opens the encoded detail destination from normal Enter', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([
      connection({ id: 'conn/primary' }),
    ])

    renderPage()

    await screen.findByRole('link', { name: 'Warehouse' })
    fireEvent.keyDown(document, { key: 'ArrowDown' })
    fireEvent.keyDown(document, { key: 'Enter' })

    expect((await screen.findByTestId('connection-detail-page')).textContent).toBe(
      '/connections/conn%2Fprimary',
    )
  })

  it('opens a provisioned sample dataset at its encoded chat destination', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([])
    vi.mocked(datasetsApi.provisionSampleDataset).mockResolvedValue({ dataset_id: 'sample/a' })

    renderPage()

    await userEvent.click(await screen.findByRole('button', { name: /try sample data instead/i }))

    expect((await screen.findByTestId('dataset-chat-page')).textContent).toBe(
      '/datasets/sample%2Fa/conversations',
    )
  })

  it('renders a quiet dot for healthy connections and a pill for failures', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([
      connection({ id: 'conn-ok', name: 'Warehouse', health: 'ok', latency_ms: 41 }),
      connection({
        id: 'conn-bad',
        name: 'Legacy DB',
        host: 'legacy.internal',
        health: 'unreachable',
        latency_ms: null,
        error_detail: 'connection refused',
      }),
    ])

    renderPage()

    expect(await screen.findByText('41 ms')).toBeInTheDocument()
    expect(screen.getByText('Unreachable')).toBeInTheDocument()
  })

  it('filters rows by search', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([
      connection({ id: 'c1', name: 'Warehouse' }),
      connection({ id: 'c2', name: 'Marketing DB', host: 'marketing.internal' }),
    ])

    renderPage()
    await screen.findByRole('link', { name: 'Warehouse' })

    await userEvent.type(
      screen.getByPlaceholderText(/search name, host, database, or user/i),
      'marketing',
    )

    // Query by accessible name (the row's `aria-label`, unaffected by the
    // in-row highlight markup) rather than `getByText`, since the matched
    // substring renders inside its own `<span>` and RTL's text matcher only
    // looks at an element's direct text-node children.
    expect(screen.queryByRole('link', { name: 'Warehouse' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Marketing DB' })).toBeInTheDocument()
  })

  it('filters rows via the needs-attention segment', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([
      connection({ id: 'c1', name: 'Warehouse', health: 'ok' }),
      connection({
        id: 'c2',
        name: 'Legacy DB',
        host: 'legacy.internal',
        health: 'auth_failed',
        error_detail: 'password authentication failed',
      }),
    ])

    renderPage()
    await screen.findByText('Warehouse')

    await userEvent.click(screen.getByRole('button', { name: /needs attention/i }))

    expect(screen.queryByText('Warehouse')).not.toBeInTheDocument()
    expect(screen.getByText('Legacy DB')).toBeInTheDocument()
  })

  // Comp 1a: the row states the cause in plain language, then its own blast
  // radius, and only then the verbatim driver error — never just the raw
  // driver string on its own.
  it("states a failing row's cause in plain language before the driver error, with this row's own blast radius", async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([
      connection({
        id: 'c1',
        name: 'Legacy DB',
        host: 'legacy.internal',
        health: 'auth_failed',
        error_detail: 'FATAL 28P01: password authentication failed for user "etchbi_ro"',
        username: 'etchbi_ro',
        database_name: 'gold',
        dataset_count: 1,
        dashboard_count: 0,
      }),
    ])

    renderPage()
    const row = await screen.findByRole('link', { name: 'Legacy DB' })
    await userEvent.click(row)

    // Scoped to the row's own explanation, not the (also-rendered) attention
    // strip above the list, which states the same underlying facts in its
    // own aggregate copy.
    const rowExplanation = within(row)
    expect(
      rowExplanation.getByText(/the host answered, but rejected these credentials/i),
    ).toBeInTheDocument()
    expect(rowExplanation.getByText(/1 dataset may be serving stale answers/i)).toBeInTheDocument()
    expect(
      rowExplanation.getByText('FATAL 28P01: password authentication failed for user "etchbi_ro"'),
    ).toBeInTheDocument()
  })

  it('blocks removal of a connection with dependents and shows the real server-derived counts', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([
      connection({ id: 'c1', name: 'Warehouse', dataset_count: 3, dashboard_count: 1 }),
    ])
    vi.mocked(connectionsApi.getConnectionRemovalImpact).mockResolvedValue(
      removalImpact({
        connection_id: 'c1',
        dataset_count: 3,
        conversation_count: 12,
        pin_count: 7,
        dashboard_count: 1,
        active_job_count: 2,
        has_dependents: true,
      }),
    )

    renderPage()
    await screen.findByText('Warehouse')

    await userEvent.click(screen.getByRole('button', { name: /remove warehouse/i }))

    const dialog = await screen.findByTestId('connection-removal-blocked')

    // Exact counts from the server, not a hand-written claim — this is the
    // defect: the old dialog said "only datasets" while the backend cascade
    // actually took conversations/pins/dashboards with it too.
    expect(dialog).toHaveTextContent(/(?<!\d\s)3 datasets/)
    expect(dialog).toHaveTextContent(/(?<!\d\s)12 conversations/)
    expect(dialog).toHaveTextContent(/(?<!\d\s)7 pins/)
    expect(dialog).toHaveTextContent(/(?<!\d\s)1 dashboard/)
    expect(dialog).toHaveTextContent(/(?<!\d\s)2 active jobs/)

    // Active jobs are the one row the cascade does NOT delete — `jobs` has no
    // foreign key to Connection/Dataset/Pin, so removal orphans them. Calling
    // that "deleted" would be the same class of inaccuracy, in the opposite
    // direction, as the old "only datasets" copy. Pin the distinction.
    expect(dialog).toHaveTextContent(/2 active jobs — left without a target/)

    // Never the developer-facing failure string, and never a destructive
    // action that is guaranteed to fail.
    expect(screen.queryByText(/request failed with status 409/i)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^remove connection$/i })).not.toBeInTheDocument()
    expect(connectionsApi.deleteConnection).not.toHaveBeenCalled()

    // Cancel leaves everything untouched.
    await userEvent.click(screen.getByRole('button', { name: /^cancel$/i }))
    expect(screen.getByText('Warehouse')).toBeInTheDocument()
  })

  it('removes a connection nothing depends on in one click, with no typing', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([
      connection({ id: 'c1', name: 'Scratch DB', dataset_count: 0, dashboard_count: 0 }),
    ])
    vi.mocked(connectionsApi.getConnectionRemovalImpact).mockResolvedValue(
      removalImpact({ connection_id: 'c1' }),
    )
    vi.mocked(connectionsApi.deleteConnection).mockResolvedValue(undefined)

    renderPage()
    await screen.findByText('Scratch DB')

    await userEvent.click(screen.getByRole('button', { name: /remove scratch db/i }))

    const removeButton = await screen.findByRole('button', { name: /^remove connection$/i })
    expect(removeButton).toBeEnabled()

    await userEvent.click(removeButton)

    await waitFor(() => {
      expect(connectionsApi.deleteConnection).toHaveBeenCalledWith('c1')
    })
    expect(screen.queryByText('Scratch DB')).not.toBeInTheDocument()
  })

  it('never renders fabricated zero counts when the impact fetch itself fails', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([
      connection({ id: 'c1', name: 'Warehouse', dataset_count: 3, dashboard_count: 1 }),
    ])
    vi.mocked(connectionsApi.getConnectionRemovalImpact).mockRejectedValue(
      new Error('Network error'),
    )

    renderPage()
    await screen.findByText('Warehouse')

    await userEvent.click(screen.getByRole('button', { name: /remove warehouse/i }))

    const errorPanel = await screen.findByTestId('connection-removal-impact-error')
    expect(errorPanel).toHaveTextContent('Network error')
    expect(screen.queryByTestId('connection-removal-blocked')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^remove connection$/i })).not.toBeInTheDocument()
    expect(connectionsApi.deleteConnection).not.toHaveBeenCalled()
  })

  it('surfaces the real reason and refreshes the impact when a dependency-free-looking removal turns out stale', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([
      connection({ id: 'c1', name: 'Scratch DB', dataset_count: 0, dashboard_count: 0 }),
    ])
    vi.mocked(connectionsApi.getConnectionRemovalImpact).mockResolvedValue(
      removalImpact({ connection_id: 'c1' }),
    )
    vi.mocked(connectionsApi.deleteConnection).mockRejectedValue(
      new connectionsApi.ConnectionsApiError(
        'ConnectionsApiError',
        'This connection has dependent Datasets, Conversations, Pins, Dashboards, or active jobs and cannot be removed.',
        409,
        {
          reason: 'connection_has_dependents',
          dependents: {
            dataset_count: 1,
            conversation_count: 4,
            pin_count: 0,
            dashboard_count: 0,
            active_job_count: 0,
          },
        },
      ),
    )

    renderPage()
    await screen.findByText('Scratch DB')

    await userEvent.click(screen.getByRole('button', { name: /remove scratch db/i }))

    const removeButton = await screen.findByRole('button', { name: /^remove connection$/i })
    await userEvent.click(removeButton)

    const dialog = await screen.findByTestId('connection-removal-blocked')
    expect(dialog).toHaveTextContent(/(?<!\d\s)1 dataset/)
    expect(dialog).toHaveTextContent(/(?<!\d\s)4 conversations/)
    expect(
      screen.getByText(
        'This connection has dependent Datasets, Conversations, Pins, Dashboards, or active jobs and cannot be removed.',
      ),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^remove connection$/i })).not.toBeInTheDocument()
    // Still connected — the failed DELETE deleted nothing.
    expect(screen.getByText('Scratch DB')).toBeInTheDocument()
  })

  // The sample roll-up's bulk cleanup is what stops the page rotting as people
  // re-run the sample flow, and it is the only path that renders the dialog's
  // bulk branch — untested, that branch can break without any suite noticing.
  it('bulk-removes only the unused sample connections from the sample group', async () => {
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([
      connection({ id: 'c1', name: 'Warehouse', is_sample: false, dataset_count: 2 }),
      connection({ id: 's1', name: 'Sample Orders a1', is_sample: true, dataset_count: 0 }),
      connection({ id: 's2', name: 'Sample Orders b2', is_sample: true, dataset_count: 0 }),
      connection({ id: 's3', name: 'Sample Orders c3', is_sample: true, dataset_count: 1 }),
    ])
    vi.mocked(connectionsApi.deleteConnection).mockResolvedValue(undefined)

    renderPage()
    await screen.findByText('Warehouse')

    // Anchored: the group header is itself a role="button" whose accessible
    // name contains this button's label, so an unanchored match is ambiguous.
    await userEvent.click(screen.getByRole('button', { name: /^Remove 2 unused$/ }))

    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent(/(?<!\d\s)2 unused sample connections will be removed\./)

    await userEvent.click(screen.getByRole('button', { name: /^remove 2 connections$/i }))

    await waitFor(() => {
      expect(connectionsApi.deleteConnection).toHaveBeenCalledWith('s1')
    })
    expect(connectionsApi.deleteConnection).toHaveBeenCalledWith('s2')
    // The sample that actually has a dataset on it is never touched.
    expect(connectionsApi.deleteConnection).not.toHaveBeenCalledWith('s3')
    expect(connectionsApi.deleteConnection).not.toHaveBeenCalledWith('c1')
  })

  // A capability can drop (role change, Workspace switch) or the route can
  // change while a management request is still in flight. Its follow-up read
  // must not run under the replacement session — the same lifetime rule Jobs,
  // Versions, and Workspace Settings already carry.
  it('does not refresh the connections list after the page unmounts mid-test', async () => {
    let settleTest: () => void = () => {}
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([
      connection({ id: 'c1', name: 'Warehouse' }),
    ])
    vi.mocked(connectionsApi.testConnection).mockImplementation(
      () =>
        new Promise((resolve) => {
          settleTest = () => resolve(undefined as never)
        }),
    )

    const view = renderPage()
    await screen.findByRole('link', { name: 'Warehouse' })
    expect(connectionsApi.listConnections).toHaveBeenCalledTimes(1)

    await userEvent.click(screen.getByRole('button', { name: /^Test Warehouse$/ }))
    view.unmount()
    settleTest()

    await waitFor(() => {
      expect(connectionsApi.testConnection).toHaveBeenCalledWith('c1')
    })
    expect(connectionsApi.listConnections).toHaveBeenCalledTimes(1)
  })

  // UX-006 Slice C.3/C.6 — every management affordance on this index maps to a
  // `manage_connections` (or `run_configurator` / `manage_datasets`) endpoint.
  // A Member or Viewer holds `view_connections` and therefore reaches the page,
  // so an ungated control here is a guaranteed surprise 403.
  describe('capability policy', () => {
    const BROKEN = connection({
      id: 'c1',
      name: 'Legacy DB',
      host: 'legacy.internal',
      health: 'auth_failed',
      latency_ms: null,
      error_detail: 'password authentication failed',
    })

    for (const role of ['member', 'viewer'] as const) {
      it(`hides every connection management action from a ${role}`, async () => {
        vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole(role))
        vi.mocked(connectionsApi.listConnections).mockResolvedValue([
          connection({ id: 'c1', name: 'Warehouse' }),
        ])

        renderPage()
        await screen.findByRole('link', { name: 'Warehouse' })

        expect(screen.queryByRole('link', { name: /add connection/i })).not.toBeInTheDocument()
        expect(screen.queryByRole('button', { name: /test all/i })).not.toBeInTheDocument()
        expect(screen.queryByRole('button', { name: /^Test Warehouse$/ })).not.toBeInTheDocument()
        expect(
          screen.queryByRole('button', { name: /update credentials for warehouse/i }),
        ).not.toBeInTheDocument()
        expect(screen.queryByRole('button', { name: /^Remove Warehouse$/ })).not.toBeInTheDocument()
      })
    }

    it('keeps the read-only index searchable and navigable without management capabilities', async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole('viewer'))
      vi.mocked(connectionsApi.listConnections).mockResolvedValue([
        connection({ id: 'c1', name: 'Warehouse' }),
        connection({ id: 'c2', name: 'Marketing DB', host: 'marketing.internal' }),
      ])

      renderPage()
      await screen.findByRole('link', { name: 'Warehouse' })

      await userEvent.type(
        screen.getByPlaceholderText(/search name, host, database, or user/i),
        'marketing',
      )
      expect(screen.queryByRole('link', { name: 'Warehouse' })).not.toBeInTheDocument()

      await userEvent.click(screen.getByRole('link', { name: 'Marketing DB' }))
      expect(await screen.findByTestId('connection-detail-page')).toBeInTheDocument()
    })

    it('omits the per-row New dataset action without run_configurator', async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(
        allowCapabilities(['view_connections', 'view_dataset', 'manage_connections']),
      )
      vi.mocked(connectionsApi.listConnections).mockResolvedValue([
        connection({ id: 'c1', name: 'Warehouse' }),
      ])

      renderPage()
      await screen.findByRole('link', { name: 'Warehouse' })

      expect(
        screen.queryByRole('link', { name: /new dataset on warehouse/i }),
      ).not.toBeInTheDocument()
      // The management actions this session *does* hold stay put.
      expect(screen.getByRole('button', { name: /^Test Warehouse$/ })).toBeInTheDocument()
    })

    it('hides the in-row remedy fix without manage_connections', async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole('viewer'))
      vi.mocked(connectionsApi.listConnections).mockResolvedValue([BROKEN])

      renderPage()
      const row = await screen.findByRole('link', { name: 'Legacy DB' })
      await userEvent.click(row)

      // The cause is still explained — only the privileged fix is withheld.
      expect(screen.getByText(/password authentication failed/i)).toBeInTheDocument()
      expect(screen.queryByTestId('connection-detail-page')).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /update credentials/i })).not.toBeInTheDocument()
    })

    it('does not run the test, remove, or configure shortcuts without their capabilities', async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole('viewer'))
      vi.mocked(connectionsApi.listConnections).mockResolvedValue([
        connection({ id: 'c1', name: 'Warehouse' }),
      ])

      renderPage()
      await screen.findByRole('link', { name: 'Warehouse' })

      fireEvent.keyDown(document, { key: 'ArrowDown' })
      fireEvent.keyDown(document, { key: 't' })
      fireEvent.keyDown(document, { key: 'Delete' })
      fireEvent.keyDown(document, { key: 'Enter', shiftKey: true })

      expect(connectionsApi.testConnection).not.toHaveBeenCalled()
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
      expect(screen.queryByTestId('configurator-page')).not.toBeInTheDocument()
      expect((await screen.findByTestId('connection-detail-page')).textContent).toBe(
        '/connections/c1',
      )
    })

    it('hides the sample-group bulk cleanup without manage_connections', async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole('member'))
      vi.mocked(connectionsApi.listConnections).mockResolvedValue([
        connection({ id: 'c1', name: 'Warehouse', is_sample: false, dataset_count: 2 }),
        connection({ id: 's1', name: 'Sample Orders a1', is_sample: true, dataset_count: 0 }),
        connection({ id: 's2', name: 'Sample Orders b2', is_sample: true, dataset_count: 0 }),
      ])

      renderPage()
      await screen.findByText('Warehouse')

      expect(screen.queryByRole('button', { name: /^Remove 2 unused$/ })).not.toBeInTheDocument()
    })

    it('closes an open management dialog when the capability is lost mid-session', async () => {
      vi.mocked(connectionsApi.listConnections).mockResolvedValue([
        connection({ id: 'c1', name: 'Warehouse' }),
      ])

      const view = renderPage()
      await screen.findByRole('link', { name: 'Warehouse' })
      await openCredentialsDialog('Warehouse')
      expect(await screen.findByRole('dialog')).toBeInTheDocument()

      // A role change or Workspace switch rehydrates the capability provider
      // under the same mounted page.
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole('viewer'))
      view.rerender(
        <MemoryRouter initialEntries={['/connections']}>
          <Routes>
            <Route path="/connections" element={<ConnectionsPage />} />
          </Routes>
        </MemoryRouter>,
      )

      await waitFor(() => {
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
      })
    })

    it('offers a named read-only empty state without management capabilities', async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowRole('viewer'))
      vi.mocked(connectionsApi.listConnections).mockResolvedValue([])

      renderPage()

      const empty = await screen.findByTestId('connections-empty-state')
      expect(screen.getByRole('heading', { name: /^Connections/ })).toBeInTheDocument()
      expect(empty).toHaveTextContent(/workspace admin/i)
      expect(screen.queryByRole('link', { name: /add a connection/i })).not.toBeInTheDocument()
      expect(
        screen.queryByRole('button', { name: /try sample data instead/i }),
      ).not.toBeInTheDocument()
    })

    it('gates the sample-data empty-state action on manage_datasets', async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue(
        allowCapabilities(['view_connections', 'view_dataset', 'manage_connections']),
      )
      vi.mocked(connectionsApi.listConnections).mockResolvedValue([])

      renderPage()

      await screen.findByTestId('connections-empty-state')
      expect(screen.getByRole('link', { name: /add a connection/i })).toHaveAttribute(
        'href',
        '/connections/new',
      )
      expect(
        screen.queryByRole('button', { name: /try sample data instead/i }),
      ).not.toBeInTheDocument()
      expect(datasetsApi.provisionSampleDataset).not.toHaveBeenCalled()
    })
  })
})
