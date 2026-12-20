import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'

import { AddConnectionPage } from '@/features/connections/AddConnectionPage'
import * as connectionsApi from '@/features/connections/api'
import type { ConnectionSummary } from '@/features/connections/api'

vi.mock('@/features/connections/api', async () => {
  const actual = await vi.importActual<typeof import('@/features/connections/api')>(
    '@/features/connections/api',
  )
  return {
    ...actual,
    createConnection: vi.fn(),
    testConnectionDraft: vi.fn(),
    fetchPrivilegeSnippet: vi.fn(),
  }
})

const MOCK_CONNECTION: ConnectionSummary = {
  id: 'conn-2',
  workspace_id: 'ws-1',
  name: 'Warehouse',
  host: 'warehouse.internal',
  port: 5432,
  database_name: 'analytics',
  username: 'readonly',
  is_sample: false,
  dataset_count: 0,
  dashboard_count: 0,
  last_query_at: null,
  health: 'ok',
  latency_ms: 22,
  checked_at: null,
  server_version: '15.4',
  error_detail: null,
}

function RouteProbe({ testId }: { testId: string }) {
  const location = useLocation()
  return <div data-testid={testId}>{`${location.pathname}${location.search}`}</div>
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/connections/new']}>
      <Routes>
        <Route path="/connections/new" element={<AddConnectionPage />} />
        <Route path="/connections" element={<RouteProbe testId="connections-page" />} />
        <Route path="/datasets/new" element={<RouteProbe testId="dataset-new-page" />} />
      </Routes>
    </MemoryRouter>,
  )
}

function fillCredentialFields(values: {
  host: string
  port: string
  database: string
  name: string
  username: string
  password: string
}) {
  fireEvent.change(screen.getByLabelText('Host'), { target: { value: values.host } })
  fireEvent.change(screen.getByLabelText('Port'), { target: { value: values.port } })
  fireEvent.change(screen.getByLabelText('Database'), { target: { value: values.database } })
  fireEvent.change(screen.getByLabelText(/Connection name/), { target: { value: values.name } })
  fireEvent.change(screen.getByLabelText('Username'), { target: { value: values.username } })
  fireEvent.change(screen.getByLabelText(/Password \(if required\)/), {
    target: { value: values.password },
  })
}

describe('AddConnectionPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
  })

  it('defaults to PostgreSQL and links to file import', () => {
    renderPage()

    expect(screen.getByRole('link', { name: 'Connections' })).toHaveAttribute(
      'href',
      '/connections',
    )
    expect(screen.getByText('Add connection')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Add a connection' })).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Database engine' })).toHaveTextContent('PostgreSQL')
    expect(screen.getByRole('link', { name: 'import a file' })).toHaveAttribute(
      'href',
      '/datasets/new?source=file',
    )
  })

  it('tests StarRocks over verified TLS by default and requires a retest after opting out', async () => {
    const user = userEvent.setup()
    vi.mocked(connectionsApi.testConnectionDraft).mockResolvedValue({
      ok: true,
      health: 'ok',
      latency_ms: 20,
      server_version: '4.0.1',
      is_read_only: true,
      table_count: 1,
      readable_schemas: ['gold'],
      error_code: null,
      error_detail: null,
    })
    vi.mocked(connectionsApi.createConnection).mockResolvedValue(MOCK_CONNECTION)
    renderPage()

    await user.click(screen.getByRole('combobox', { name: 'Database engine' }))
    await user.click(screen.getByRole('option', { name: 'StarRocks' }))
    expect(screen.getByRole('textbox', { name: 'Port' })).toHaveValue('9030')
    expect(screen.queryByLabelText(/connection string/i)).not.toBeInTheDocument()
    const tls = screen.getByRole('combobox', { name: 'TLS mode' })
    expect(tls).toHaveTextContent('Verify certificate')

    fillCredentialFields({
      host: 'db.internal', port: '9030', database: 'gold', name: '', username: 'reader', password: 'secret',
    })
    const testButton = screen.getByRole('button', { name: /test connection/i })
    const saveButton = screen.getByRole('button', { name: /^save connection$/i })
    await user.click(testButton)
    expect(await screen.findByText(/StarRocks 4\.0\.1/)).toBeInTheDocument()
    expect(connectionsApi.testConnectionDraft).toHaveBeenLastCalledWith(
      expect.objectContaining({ engine: 'starrocks', port: 9030, tls: true, tls_mode: 'verify_identity' }),
    )
    expect(saveButton).toBeEnabled()

    await user.type(screen.getByLabelText(/Custom CA certificate/), 'PEM')
    expect(saveButton).toBeDisabled()
    await user.click(screen.getByRole('button', { name: /test connection/i }))
    await screen.findByText('Connected · Read-only access verified')
    expect(saveButton).toBeEnabled()
    await user.click(tls)
    await user.click(screen.getByRole('option', { name: 'Encrypted (private network)' }))
    expect(screen.queryByLabelText(/Custom CA certificate/)).not.toBeInTheDocument()
    expect(screen.getByText(/trusted private network or VPN/)).toBeInTheDocument()
    expect(saveButton).toBeDisabled()
    await user.click(screen.getByRole('button', { name: /test connection/i }))
    await screen.findByText('Connected · Read-only access verified')
    expect(connectionsApi.testConnectionDraft).toHaveBeenLastCalledWith(
      expect.objectContaining({ engine: 'starrocks', port: 9030, tls: false, tls_mode: 'required', tls_ca_pem: null }),
    )
    await user.click(saveButton)
    expect(connectionsApi.createConnection).toHaveBeenCalledWith(
      expect.objectContaining({ engine: 'starrocks', port: 9030, tls: false, tls_mode: 'required', tls_ca_pem: null }),
    )
  })

  it('tests then saves a new connection, and Save stays locked until a read-only test passes', async () => {
    vi.mocked(connectionsApi.testConnectionDraft).mockResolvedValue({
      ok: true,
      health: 'ok',
      latency_ms: 118,
      server_version: '15.4',
      is_read_only: true,
      table_count: 39,
      readable_schemas: ['gold', 'public', 'silver'],
      error_code: null,
      error_detail: null,
    })
    vi.mocked(connectionsApi.createConnection).mockResolvedValue(MOCK_CONNECTION)

    renderPage()
    fillCredentialFields({
      host: 'warehouse.internal',
      port: '5432',
      database: 'analytics',
      name: 'Warehouse',
      username: 'readonly',
      password: 'super-secret',
    })

    expect(screen.getByRole('button', { name: /save connection/i })).toBeDisabled()
    expect(screen.getByRole('button', { name: /save and pick a table/i })).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: /test connection/i }))

    expect(await screen.findByText(/connected — 39 tables readable/i)).toBeInTheDocument()
    expect(screen.getByText(/gold, public, silver/i)).toBeInTheDocument()
    expect(connectionsApi.testConnectionDraft).toHaveBeenCalledWith({
      name: 'Warehouse',
      host: 'warehouse.internal',
      port: 5432,
      database_name: 'analytics',
      username: 'readonly',
      password: 'super-secret',
      engine: 'postgresql',
      tls: true,
    })
    expect(screen.getByRole('button', { name: /save connection/i })).toBeEnabled()

    fireEvent.click(screen.getByRole('button', { name: /^save connection$/i }))

    await waitFor(() => {
      expect(connectionsApi.createConnection).toHaveBeenCalledWith({
        name: 'Warehouse',
        host: 'warehouse.internal',
        port: 5432,
        database_name: 'analytics',
        username: 'readonly',
        password: 'super-secret',
        engine: 'postgresql',
        tls: true,
      })
    })
    expect((await screen.findByTestId('connections-page')).textContent).toBe('/connections')
  })

  it('"Save and pick a table" saves then navigates into the new-dataset flow with the connection preselected', async () => {
    vi.mocked(connectionsApi.testConnectionDraft).mockResolvedValue({
      ok: true,
      health: 'ok',
      latency_ms: 40,
      server_version: '15.4',
      is_read_only: true,
      table_count: 5,
      readable_schemas: [],
      error_code: null,
      error_detail: null,
    })
    vi.mocked(connectionsApi.createConnection).mockResolvedValue(MOCK_CONNECTION)

    renderPage()
    fillCredentialFields({
      host: 'warehouse.internal',
      port: '5432',
      database: 'analytics',
      name: 'Warehouse',
      username: 'readonly',
      password: 'super-secret',
    })
    fireEvent.click(screen.getByRole('button', { name: /test connection/i }))
    await screen.findByText('Connected · Read-only access verified')

    fireEvent.click(screen.getByRole('button', { name: /save and pick a table/i }))

    expect((await screen.findByTestId('dataset-new-page')).textContent).toBe(
      '/datasets/new?connection=conn-2',
    )
  })

  it('names an auth failure and lets "Re-enter password" clear and refocus the password field', async () => {
    vi.mocked(connectionsApi.testConnectionDraft).mockResolvedValue({
      ok: false,
      health: 'auth_failed',
      latency_ms: null,
      server_version: null,
      is_read_only: false,
      table_count: null,
      readable_schemas: [],
      error_code: 'auth_failed',
      error_detail: 'FATAL 28P01: password authentication failed for user "etchbi_ro"',
    })

    renderPage()
    fillCredentialFields({
      host: 'warehouse.internal',
      port: '5432',
      database: 'gold',
      name: 'Warehouse',
      username: 'etchbi_ro',
      password: 'wrong-password',
    })
    fireEvent.click(screen.getByRole('button', { name: /test connection/i }))

    expect(
      await screen.findByText(/the host answered, but rejected these credentials/i),
    ).toBeInTheDocument()
    expect(
      screen.getByText(/usually the password rotated, or etchbi_ro isn't granted on database gold/i),
    ).toBeInTheDocument()
    expect(
      screen.getByText('FATAL 28P01: password authentication failed for user "etchbi_ro"'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^save connection$/i })).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: /re-enter password/i }))

    expect(screen.getByLabelText(/Password \(if required\)/)).toHaveValue('')
    expect(screen.getByLabelText(/Password \(if required\)/)).toHaveFocus()
  })

  it('offers the grant-SQL fix for a read-write role', async () => {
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
    userEvent.setup()
    const writeText = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined)

    renderPage()
    fillCredentialFields({
      host: 'warehouse.internal',
      port: '5432',
      database: 'analytics',
      name: 'Warehouse',
      username: 'writer',
      password: 'super-secret',
    })
    fireEvent.click(screen.getByRole('button', { name: /test connection/i }))

    expect(await screen.findByText(/this role can write — read-only required/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^save connection$/i })).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: /copy grant sql/i }))

    await waitFor(() => {
      expect(connectionsApi.fetchPrivilegeSnippet).toHaveBeenCalledWith({
        databaseName: 'analytics',
        roleName: 'etchbi_readonly',
        engine: 'postgresql',
      })
      expect(writeText).toHaveBeenCalledWith(
        'GRANT SELECT ON ALL TABLES IN SCHEMA public TO "writer";',
      )
    })
  })

  it('requires verification again when pasting a different PostgreSQL target', () => {
    renderPage()
    const tls = screen.getByRole('checkbox', { name: 'Require verified TLS' })
    expect(tls).toBeChecked()
    fireEvent.click(tls)
    expect(tls).not.toBeChecked()
    fireEvent.change(screen.getByLabelText(/connection string/i), {
      target: { value: 'postgresql://reader@reports.example.test/sales?sslmode=disable' },
    })
    expect(tls).toBeChecked()
  })

  it('fills the form from a pasted connection string, without clobbering an optional connection name', () => {
    renderPage()

    fireEvent.change(screen.getByLabelText(/connection string/i), {
      target: { value: 'postgresql://etchbi_ro:s3cr3t@dwh.internal:5433/gold' },
    })

    expect(screen.getByLabelText('Host')).toHaveValue('dwh.internal')
    expect(screen.getByLabelText('Port')).toHaveValue('5433')
    expect(screen.getByLabelText('Database')).toHaveValue('gold')
    expect(screen.getByLabelText('Username')).toHaveValue('etchbi_ro')
    expect(screen.getByLabelText(/Password \(if required\)/)).toHaveValue('s3cr3t')
    // Derived because the name field was empty.
    expect(screen.getByLabelText(/Connection name/)).toHaveValue('gold')

    fireEvent.change(screen.getByLabelText(/Connection name/), {
      target: { value: 'My warehouse' },
    })
    fireEvent.change(screen.getByLabelText(/connection string/i), {
      target: { value: 'postgresql://etchbi_ro:s3cr3t@dwh.internal:5433/silver' },
    })

    // A name the admin already typed is never overwritten by a later paste.
    expect(screen.getByLabelText(/Connection name/)).toHaveValue('My warehouse')
    expect(screen.getByLabelText('Database')).toHaveValue('silver')
  })

  it('ignores an unrecognized paste rather than half-filling the form', async () => {
    renderPage()
    fireEvent.change(screen.getByLabelText('Host'), { target: { value: 'kept.internal' } })

    fireEvent.change(screen.getByLabelText(/connection string/i), {
      target: { value: 'not a connection string' },
    })

    expect(screen.getByLabelText('Host')).toHaveValue('kept.internal')
  })

  it('Cancel links back to the connections list', () => {
    renderPage()
    expect(screen.getByRole('link', { name: /^cancel$/i })).toHaveAttribute('href', '/connections')
  })

  it('resolves a blank connection name to the database name in test and save payloads, allowing an empty password', async () => {
    vi.mocked(connectionsApi.testConnectionDraft).mockResolvedValue({
      ok: true,
      health: 'ok',
      latency_ms: 1,
      server_version: null,
      is_read_only: true,
      table_count: 1,
      readable_schemas: [],
      error_code: null,
      error_detail: null,
    })
    vi.mocked(connectionsApi.createConnection).mockResolvedValue(MOCK_CONNECTION)
    renderPage()
    fillCredentialFields({
      host: 'db.internal',
      port: '5432',
      database: 'gold',
      name: '  ',
      username: 'reader',
      password: '',
    })
    fireEvent.click(screen.getByRole('button', { name: /test connection/i }))
    await screen.findByText('Connected · Read-only access verified')
    expect(connectionsApi.testConnectionDraft).toHaveBeenCalledWith({
      name: 'gold',
      host: 'db.internal',
      port: 5432,
      database_name: 'gold',
      username: 'reader',
      password: '',
      engine: 'postgresql',
      tls: true,
    })
    fireEvent.click(screen.getByRole('button', { name: /^save connection$/i }))
    await waitFor(() =>
      expect(connectionsApi.createConnection).toHaveBeenCalledWith({
        name: 'gold',
        host: 'db.internal',
        port: 5432,
        database_name: 'gold',
        username: 'reader',
        password: '',
        engine: 'postgresql',
        tls: true,
      }),
    )
  })

  it('shows required-field and port errors before any test request', () => {
    renderPage()
    fireEvent.click(screen.getByRole('button', { name: /test connection/i }))
    expect(screen.getByText('Enter the database host.')).toBeInTheDocument()
    expect(screen.getByLabelText('Host')).toHaveFocus()
    expect(connectionsApi.testConnectionDraft).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('Host'), { target: { value: 'db.internal' } })
    fireEvent.change(screen.getByLabelText('Port'), { target: { value: '65536' } })
    fireEvent.change(screen.getByLabelText('Database'), { target: { value: 'gold' } })
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'reader' } })
    fireEvent.click(screen.getByRole('button', { name: /test connection/i }))
    expect(screen.getByText('Enter a whole number from 1 to 65535.')).toBeInTheDocument()
    expect(connectionsApi.testConnectionDraft).not.toHaveBeenCalled()
  })

  it('does not accept a successful test response after credentials change in flight', async () => {
    let resolveTest!: (
      value: Awaited<ReturnType<typeof connectionsApi.testConnectionDraft>>,
    ) => void
    vi.mocked(connectionsApi.testConnectionDraft).mockReturnValue(
      new Promise((resolve) => {
        resolveTest = resolve
      }),
    )
    renderPage()
    fillCredentialFields({
      host: 'db.internal',
      port: '5432',
      database: 'gold',
      name: '',
      username: 'reader',
      password: '',
    })
    fireEvent.click(screen.getByRole('button', { name: /test connection/i }))
    expect(connectionsApi.testConnectionDraft).toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'other_reader' } })
    resolveTest({
      ok: true,
      health: 'ok',
      latency_ms: 1,
      server_version: null,
      is_read_only: true,
      table_count: 1,
      readable_schemas: [],
      error_code: null,
      error_detail: null,
    })
    await waitFor(() =>
      expect(screen.getByRole('button', { name: /save connection/i })).toBeDisabled(),
    )
    expect(screen.queryByText(/Connected · Read-only access verified/i)).not.toBeInTheDocument()
  })
})
