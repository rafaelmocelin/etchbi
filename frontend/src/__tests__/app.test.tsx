import { act, render, screen, waitFor } from '@testing-library/react'
import { flushSync } from 'react-dom'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom'

import App, { appShellRoute, publicRoute, sessionDependentRoute } from '@/App'
import * as authApi from '@/features/auth/api'
import { ALL_CAPABILITIES } from '@/lib/capabilities'
import { getAuthEpoch } from '@/lib/auth'
import { getDatasetContextCache } from '@/lib/datasetContextCache'
import { acknowledgeAccountChange, announceAccountChange, getAccountChange } from '@/features/auth/accountChange'
import { reportSessionInvalid, resetSessionRecovery } from '@/lib/sessionRecovery'
import * as sessionRecoveryApi from '@/lib/sessionRecovery'
import * as configuratorApi from '@/features/configurator/api'
import * as connectionsApi from '@/features/connections/api'
import * as dashboardsApi from '@/features/dashboards/api'
import * as datasetSettingsApi from '@/features/dataset-settings/api'
import * as datasetsApi from '@/features/datasets/api'
import * as jobsApi from '@/features/jobs/api'
import * as rolloutApi from '@/features/rollout/api'
import * as widgetCatalogApi from '@/features/widget-catalog/api'
import * as workspaceSettingsApi from '@/features/workspace-settings/api'

vi.mock('@/features/configurator/api', () => ({
  listConnections: vi.fn(),
  listTables: vi.fn(),
  createDataset: vi.fn(),
  getDataset: vi.fn(),
  startConfigurator: vi.fn(),
  postAnswer: vi.fn(),
  finalizeConfigurator: vi.fn(),
  configuratorMessagesPath: vi.fn(),
  datasetApiPath: vi.fn(),
}))

vi.mock('@/features/auth/api', () => ({
  AuthApiError: class AuthApiError extends Error {
    code: string
    status: number

    constructor(code: string, message: string, status: number) {
      super(message)
      this.code = code
      this.status = status
    }
  },
  AuthResponseUnreadableError: class AuthResponseUnreadableError extends Error {
    status: number
    constructor(status: number, cause: unknown) {
      super('Successful auth response body could not be read.', { cause })
      this.name = 'AuthResponseUnreadableError'
      this.status = status
    }
  },
  acceptInvitation: vi.fn(),
  acceptInvitationAuthenticated: vi.fn(),
  getInvitation: vi.fn(),
  listMemberships: vi.fn().mockResolvedValue([]),
  loadSession: vi.fn(),
  revalidateSession: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
  switchWorkspace: vi.fn(),
}))

vi.mock('@/features/connections/api', () => ({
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
  ConnectionsApiError: class ConnectionsApiError extends Error {
    code: string
    constructor(code: string, message: string) {
      super(message)
      this.name = 'ConnectionsApiError'
      this.code = code
    }
  },
}))

vi.mock('@/features/dashboards/api', () => ({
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
  fetchTileData: vi.fn(),
  softDeleteDashboard: vi.fn(),
  restoreDashboard: vi.fn(),
  restoreReportVersion: vi.fn(),
  saveDashboard: vi.fn(),
  updateDashboard: vi.fn(),
  updateDashboardVisibility: vi.fn(),
  getDashboardShares: vi.fn(),
  grantDashboardViewer: vi.fn(),
  revokeDashboardViewer: vi.fn(),
  createDashboardShareLink: vi.fn(),
  revokeDashboardShareLink: vi.fn(),
}))

vi.mock('@/features/dataset-settings/api', () => ({
  getDatasetSettings: vi.fn(),
  patchSemanticLayer: vi.fn(),
}))

vi.mock('@/features/jobs/api', async () => {
  const actual = await vi.importActual<typeof import('@/features/jobs/api')>('@/features/jobs/api')

  return {
    ...actual,
    listJobs: vi.fn(),
    retryJob: vi.fn(),
  }
})

vi.mock('@/features/rollout/api', () => ({
  CLOSED_ROLLOUT_FLAGS: {
    destructive_lifecycle: false,
    public_share_resolution: false,
    active_workspace_switching: false,
    new_shell: false,
  },
  loadRolloutFlags: vi.fn(),
}))

vi.mock('@/features/datasets/api', () => ({
  listDatasets: vi.fn(),
  listSharedDashboards: vi.fn(),
}))

vi.mock('@/features/widget-catalog/api', async () => {
  const actual = await vi.importActual<typeof import('@/features/widget-catalog/api')>(
    '@/features/widget-catalog/api',
  )

  return {
    ...actual,
    getWidgetCatalogSamples: vi.fn(),
  }
})

vi.mock('@/features/workspace-settings/api', async () => {
  const actual = await vi.importActual<typeof import('@/features/workspace-settings/api')>(
    '@/features/workspace-settings/api',
  )

  return {
    ...actual,
    getWorkspaceSettings: vi.fn(),
  }
})

function DashboardRouteSwitcher() {
  const navigate = useNavigate()
  return (
    <button type="button" onClick={() => navigate('/datasets/dataset-1/dashboards/dash-2')}>
      Open Dashboard B
    </button>
  )
}

/** Renders the current pathname so a redirect's destination can be asserted
 * without depending on the destination page's own data loading. */
function LocationProbe() {
  const location = useLocation()
  return <div data-testid="location-probe">{location.pathname}</div>
}

function RedirectStateProbe() {
  const location = useLocation()
  const redirectTo =
    typeof location.state === 'object' && location.state !== null && 'redirectTo' in location.state
      ? location.state.redirectTo
      : null
  return <div data-testid="redirect-state-probe">{String(redirectTo)}</div>
}

describe('manifest registration adapters', () => {
  it('rejects routes mounted through an incompatible audience or shell adapter', () => {
    expect(() => publicRoute('datasets', <div />)).toThrow(/publicRoute/)
    expect(() => sessionDependentRoute('datasets', () => <div />)).toThrow(/sessionDependentRoute/)
    expect(() => appShellRoute('login', <div />)).toThrow(/appShellRoute/)
  })

  it('rejects an unknown route id even when a caller bypasses the TypeScript union', () => {
    expect(() => publicRoute('missingRoute' as never, <div />)).toThrow(/Unknown route id/)
  })
})

describe('app routes', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(dashboardsApi.openReportConversation).mockRejectedValue(new Error('unavailable'))
    vi.unstubAllEnvs()
    vi.stubEnv('VITE_BOOTSTRAP_USER_ID', '')
    vi.stubEnv('VITE_BOOTSTRAP_WORKSPACE_ID', '')
    vi.mocked(authApi.listMemberships).mockResolvedValue([])
    vi.mocked(rolloutApi.loadRolloutFlags).mockResolvedValue({
      destructive_lifecycle: false,
      public_share_resolution: false,
      active_workspace_switching: true,
      new_shell: false,
    })
    vi.mocked(authApi.loadSession).mockResolvedValue({
      user_id: 'user-1',
      workspace_id: 'workspace-1',
      user_email: 'admin@acme.com',
      // UX-006 Slice B: the default session is an Admin holding every known
      // capability, so every existing route-rendering assertion in this file
      // continues to exercise "a permitted role reaches this route" — the
      // dedicated `capability-aware route gating` block below drives the
      // Member/Viewer denial cases from the SAME `ALL_CAPABILITIES` source
      // rather than a second hand-written list.
      role: 'admin',
      capabilities: [...ALL_CAPABILITIES],
      capabilities_version: 'v-admin-all',
      workspace_name: 'Acme Corp',
    })
    vi.mocked(authApi.revalidateSession).mockImplementation(() => authApi.loadSession())
    vi.mocked(authApi.getInvitation).mockResolvedValue({
      workspace_id: 'workspace-2',
      workspace_name: 'Acme Corp',
      email: 'invitee@example.com',
      role: 'member',
      expires_at: '2026-06-03T10:00:00Z',
      account_exists: false,
    })
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([])
    vi.mocked(connectionsApi.listConnections).mockResolvedValue([])
    vi.mocked(connectionsApi.getConnectionSchema).mockResolvedValue([])
    vi.mocked(datasetSettingsApi.getDatasetSettings).mockResolvedValue({
      dataset: {
        id: 'dataset-1',
        workspace_id: 'workspace-1',
        connection_id: 'connection-1',
        schema_name: 'sales',
        table_name: 'orders',
        kind: 'table',
        profiling: {},
        semantic_layer: {
          version: 1,
          table: {},
          columns: [],
          glossary: {},
        },
        quality_score: null,
        starter_questions: null,
        schema_version: 'v1',
        configurator_state: 'ready',
        can_view_trace: true,
        can_edit_semantic_layer: true,
        can_chat: true,
        can_manage_access: true,
        dataset_refresh_paused: false,
      },
      etag: '"v1:etag-1"',
    })
    vi.mocked(widgetCatalogApi.getWidgetCatalogSamples).mockResolvedValue([])
    vi.mocked(jobsApi.listJobs).mockResolvedValue([])
    vi.mocked(datasetsApi.listDatasets).mockResolvedValue([])
    vi.mocked(datasetsApi.listSharedDashboards).mockResolvedValue([])
    vi.mocked(dashboardsApi.getDashboard).mockResolvedValue({
      id: 'dash-1',
      workspace_id: 'workspace-1',
      dataset_id: 'dataset-1',
      title: 'Q1 Revenue',
      visibility: 'dataset',
      layout: [],
      version: 1,
      soft_deleted_at: null,
      created_at: '2026-05-18T10:00:00Z',
      created_by: 'user-1',
      can_edit: true,
      can_manage_sharing: true,
    })
    vi.mocked(dashboardsApi.getDashboardDataset).mockResolvedValue({
      table_name: 'Orders',
      semantic_layer: { columns: [] },
    })
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [
        {
          id: 'user-1',
          email: 'admin@acme.com',
          display_name: 'Admin User',
          role: 'admin',
          joined_at: '2026-05-18T10:00:00Z',
        },
      ],
    })
  })

  afterEach(() => {
    vi.unstubAllEnvs()
    resetSessionRecovery()
    acknowledgeAccountChange()
    getDatasetContextCache().clear()
  })

  it('redirects / to /datasets', async () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()
  })

  // UX-007's headline evidence: the authenticated route set has an outer '/*'
  // that mounts AppShell, but the INNER <Routes> had no catch-all — so an
  // unknown path rendered chrome around an empty main, with nothing to read
  // and nothing to click. Confirmed still live by driving the real UI.
  it('renders Not Found for an unknown authenticated path, never a blank shell', async () => {
    render(
      <MemoryRouter initialEntries={['/datasets/ds-1/nonsense']}>
        <App />
      </MemoryRouter>,
    )

    const main = await screen.findByRole('main', { name: 'Not found' })
    expect(main).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: "We couldn't find that page" })).toBeInTheDocument()
    // A terminal state must offer a safe way on.
    expect(screen.getByRole('link', { name: /go to datasets/i })).toHaveAttribute(
      'href',
      '/datasets',
    )
  })

  // UX-007 Slice B, the Dataset destination policy. A bare '/datasets/:id' is
  // a plausible bookmark and was one of the generated links the audit caught,
  // but it is not a declared route — so with the catch-all in place it would
  // now 404. It should instead land on the actor's first permitted Dataset
  // route, which `resolveDatasetPrimaryDestination` already decides.
  it('resolves a bare dataset deep link to the primary permitted destination', async () => {
    render(
      <MemoryRouter initialEntries={['/datasets/ds-1']}>
        <App />
        <LocationProbe />
      </MemoryRouter>,
    )

    // Full capabilities in this harness, so Chat is the primary destination.
    // Asserted on the resolved path rather than the destination page's own
    // render, which this suite deliberately does not mock.
    await waitFor(() => {
      expect(screen.getByTestId('location-probe')).toHaveTextContent('/datasets/ds-1/conversations')
    })
    expect(screen.queryByRole('main', { name: 'Not found' })).not.toBeInTheDocument()
  })

  it('keeps Not Found distinct from a forbidden route', async () => {
    render(
      <MemoryRouter initialEntries={['/totally/unknown/path']}>
        <App />
      </MemoryRouter>,
    )

    await screen.findByRole('main', { name: 'Not found' })
    // "Not part of your role" is the forbidden state; an unknown path is a
    // different thing and must not borrow its copy.
    expect(screen.queryByText('Not part of your role')).not.toBeInTheDocument()
  })

  it('renders the datasets list page at /datasets', async () => {
    render(
      <MemoryRouter initialEntries={['/datasets']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()
  })

  it('redirects protected routes to /login when no session or bootstrap fallback is available', async () => {
    vi.mocked(authApi.loadSession).mockResolvedValue(null)

    render(
      <MemoryRouter initialEntries={['/datasets']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Login page')).toBeInTheDocument()
  })

  it('preserves a safe protected return-to when redirecting to login', async () => {
    vi.mocked(authApi.loadSession).mockResolvedValue(null)

    render(
      <MemoryRouter initialEntries={['/datasets/ds-1/chat?tab=history#message-3']}>
        <App />
        <RedirectStateProbe />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Login page')).toBeInTheDocument()
    expect(screen.getByTestId('redirect-state-probe')).toHaveTextContent(
      '/datasets/ds-1/chat?tab=history#message-3',
    )
  })

  it('preserves an unknown signed-out location for post-login Not Found recovery', async () => {
    vi.mocked(authApi.loadSession).mockResolvedValue(null)

    render(
      <MemoryRouter initialEntries={['/totally/unknown/path?tab=history#message-3']}>
        <App />
        <RedirectStateProbe />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Login page')).toBeInTheDocument()
    expect(screen.getByTestId('redirect-state-probe')).toHaveTextContent(
      '/totally/unknown/path?tab=history#message-3',
    )
  })

  it('keeps bootstrap fallback for protected routes when configured', async () => {
    vi.mocked(authApi.loadSession).mockResolvedValue(null)
    vi.stubEnv('VITE_BOOTSTRAP_USER_ID', 'user-123')
    vi.stubEnv('VITE_BOOTSTRAP_WORKSPACE_ID', 'workspace-456')

    render(
      <MemoryRouter initialEntries={['/datasets']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()
  })

  it('sends a signed-out share link to sign-in and keeps the link to return to', async () => {
    vi.mocked(authApi.loadSession).mockResolvedValue(null)

    render(
      <MemoryRouter initialEntries={['/datasets/dataset-1/dashboards/dash-1?share_token=abc123']}>
        <App />
        <RedirectStateProbe />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Login page')).toBeInTheDocument()
    // The legacy link shape (what a created link uses) lands on the canonical
    // report route first; the token survives both hops.
    expect(screen.getByTestId('redirect-state-probe')).toHaveTextContent(
      '/datasets/dataset-1/reports/dash-1?share_token=abc123',
    )
    // Nothing about the report is requested without a session.
    expect(dashboardsApi.getDashboard).not.toHaveBeenCalled()
  })

  it('opens a share link for a signed-in member, consumption-only, inside the Workspace shell', async () => {
    render(
      <MemoryRouter initialEntries={['/datasets/dataset-1/dashboards/dash-1?share_token=abc123']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Q1 Revenue')).toBeInTheDocument()
    expect(screen.queryByLabelText('Login page')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Workspace sidebar')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^edit$/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /refresh tiles/i })).not.toBeInTheDocument()
    expect(dashboardsApi.getDashboard).toHaveBeenCalledWith('workspace-1', 'dash-1', {
      shareToken: 'abc123',
    })
    expect(dashboardsApi.getDashboardDataset).not.toHaveBeenCalled()
  })

  it('opens a case-variant share URL the same way', async () => {
    render(
      <MemoryRouter initialEntries={['/DATASETS/dataset-1/DASHBOARDS/dash-1?share_token=abc123']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Q1 Revenue')).toBeInTheDocument()
    expect(screen.getByLabelText('Workspace sidebar')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^edit$/i })).not.toBeInTheDocument()
  })

  it('shows the unavailable state for a share link the server does not admit this member to', async () => {
    // A bad or revoked token and a signed-in non-member both answer 404.
    vi.mocked(dashboardsApi.getDashboard).mockRejectedValue(
      Object.assign(new Error('getDashboard: 404'), { status: 404 }),
    )

    render(
      <MemoryRouter initialEntries={['/datasets/dataset-1/reports/dash-1?share_token=abc123']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Shared report unavailable')).toBeInTheDocument()
    expect(screen.queryByText('Q1 Revenue')).not.toBeInTheDocument()
  })

  it('rejects duplicate share tokens without falling through to a private dashboard request', async () => {
    render(
      <MemoryRouter
        initialEntries={['/datasets/dataset-1/dashboards/dash-1?share_token=&share_token=abc123']}
      >
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Shared report unavailable')).toBeInTheDocument()
    expect(dashboardsApi.getDashboard).not.toHaveBeenCalled()
  })

  it('rehydrates a same-Workspace role change and retires stale Dashboard actions', async () => {
    const capabilities = [
      'view_dataset',
      'chat_dataset',
      'pin_create',
      'dashboard_edit',
      'dashboard_view',
    ]
    let serverSession: authApi.AuthSession = {
      user_id: 'user-1',
      workspace_id: 'workspace-1',
      workspace_name: 'Acme Corp',
      user_email: 'member@acme.com',
      role: 'admin',
      capabilities,
      capabilities_version: 'role-admin-v1',
    }
    vi.mocked(authApi.loadSession).mockImplementation(() => Promise.resolve(serverSession))

    render(
      <MemoryRouter initialEntries={['/datasets/dataset-1/dashboards/dash-1']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByRole('button', { name: /^edit$/i })).toBeInTheDocument()

    serverSession = {
      ...serverSession,
      role: 'member',
      capabilities_version: 'role-member-v2',
    }
    vi.mocked(dashboardsApi.getDashboard).mockResolvedValue({
      id: 'dash-1',
      workspace_id: 'workspace-1',
      dataset_id: 'dataset-1',
      title: 'Q1 Revenue',
      visibility: 'dataset',
      layout: [],
      version: 1,
      soft_deleted_at: null,
      created_at: '2026-05-18T10:00:00Z',
      created_by: 'user-1',
      can_edit: false,
      can_manage_sharing: false,
    })

    act(() => {
      window.dispatchEvent(new Event('focus'))
    })

    await waitFor(() => expect(authApi.loadSession).toHaveBeenCalledTimes(2))
    expect(await screen.findByText('Read-only viewer')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^edit$/i })).not.toBeInTheDocument()
  })

  describe('session changes in another tab', () => {
    const channel = Object.assign(new EventTarget(), { postMessage: vi.fn(), close: vi.fn() })

    beforeEach(() => {
      vi.stubGlobal('BroadcastChannel', vi.fn(function () { return channel }))
    })

    afterEach(() => { vi.unstubAllGlobals() })

    it('checks the server again even if the previous session check is still running', async () => {
      let complete!: (value: authApi.AuthSession | null) => void
      const delayed = new Promise<authApi.AuthSession | null>((resolve) => { complete = resolve })
      vi.mocked(authApi.revalidateSession).mockReturnValueOnce(delayed)
      const current = await authApi.loadSession()
      const { unmount } = render(
        <MemoryRouter initialEntries={['/datasets/dataset-1/reports/dash-1']}>
          <App />
        </MemoryRouter>,
      )
      expect(await screen.findByText('Q1 Revenue')).toBeVisible()
      act(() => { window.dispatchEvent(new Event('focus')) })
      expect(authApi.revalidateSession).toHaveBeenCalledTimes(1)
      vi.mocked(authApi.revalidateSession).mockImplementationOnce(async () => {
        reportSessionInvalid({ code: 'session_invalid' })
        return null
      })
      act(() => { channel.dispatchEvent(new MessageEvent('message', { data: null })) })
      expect(await screen.findByRole('heading', { name: 'Your session has ended' })).toBeVisible()
      expect(screen.queryByText('Q1 Revenue')).toBeNull()
      await act(async () => { complete(current) })
      expect(screen.getByLabelText('Session recovery page')).toBeVisible()
      expect(channel.postMessage).not.toHaveBeenCalled()
      unmount()
      expect(channel.close).toHaveBeenCalled()
    })

    it('sends only a signal, and only after a confirmed sign-out', async () => {
      vi.mocked(authApi.logout).mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce()
      render(
        <MemoryRouter initialEntries={['/datasets']}>
          <App />
        </MemoryRouter>,
      )
      await userEvent.click(await screen.findByRole('button', { name: 'Workspace menu' }))
      const signOut = await screen.findByRole('menuitem', { name: /sign out/i })
      await userEvent.click(signOut)
      expect(await screen.findByText(/could not confirm sign-out/i)).toBeVisible()
      expect(channel.postMessage).not.toHaveBeenCalled()
      await userEvent.click(signOut)
      await waitFor(() => expect(channel.postMessage).toHaveBeenCalledWith(null))
      expect(channel.postMessage).toHaveBeenCalledTimes(1)
    })
  })

  it('uses a safe destination when background rehydration observes another Workspace', async () => {
    let serverSession: authApi.AuthSession = {
      user_id: 'user-1',
      workspace_id: 'workspace-1',
      workspace_name: 'Acme Corp',
      user_email: 'admin@acme.com',
      role: 'admin',
      capabilities: [...ALL_CAPABILITIES],
      capabilities_version: 'workspace-1-v1',
    }
    vi.mocked(authApi.loadSession).mockImplementation(() => Promise.resolve(serverSession))

    render(
      <MemoryRouter initialEntries={['/datasets/dataset-1/dashboards/dash-1']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Q1 Revenue')).toBeInTheDocument()
    serverSession = {
      ...serverSession,
      workspace_id: 'workspace-2',
      workspace_name: 'Beta Corp',
      capabilities_version: 'workspace-2-v1',
    }

    act(() => {
      window.dispatchEvent(new Event('focus'))
    })

    expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()
    expect(screen.queryByText('Q1 Revenue')).not.toBeInTheDocument()
    expect(dashboardsApi.getDashboard).not.toHaveBeenCalledWith('workspace-2', 'dash-1')
  })

  it('shows named recovery when background session revalidation finds revocation', async () => {
    vi.mocked(authApi.revalidateSession).mockImplementation(async () => {
      reportSessionInvalid({ code: 'membership_revoked', other_workspaces: [] })
      return null
    })

    render(
      <MemoryRouter initialEntries={['/datasets']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()
    act(() => {
      window.dispatchEvent(new Event('focus'))
    })

    expect(await screen.findByRole('heading', { name: 'Access revoked' })).toBeInTheDocument()
  })

  it('retires Dashboard A immediately while Dashboard B is still loading', async () => {
    const dashboardA = {
      id: 'dash-1',
      workspace_id: 'workspace-1',
      dataset_id: 'dataset-1',
      title: 'Dashboard A',
      visibility: 'dataset' as const,
      layout: [],
      version: 1,
      soft_deleted_at: null,
      created_at: '2026-05-18T10:00:00Z',
      created_by: 'user-1',
      can_edit: true,
      can_manage_sharing: true,
    }
    let resolveDashboardB!: (
      dashboard: Awaited<ReturnType<typeof dashboardsApi.getDashboard>>,
    ) => void
    const dashboardB = new Promise<Awaited<ReturnType<typeof dashboardsApi.getDashboard>>>(
      (resolve) => {
        resolveDashboardB = resolve
      },
    )
    vi.mocked(dashboardsApi.getDashboard).mockImplementation((_workspaceId, dashboardId) =>
      dashboardId === 'dash-2' ? dashboardB : Promise.resolve(dashboardA),
    )

    render(
      <MemoryRouter initialEntries={['/datasets/dataset-1/dashboards/dash-1']}>
        <DashboardRouteSwitcher />
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Dashboard A')).toBeInTheDocument()
    const sidebar = () => screen.getByLabelText('Workspace sidebar')
    await waitFor(() => expect(sidebar()).toHaveTextContent('Orders'))
    expect(dashboardsApi.getDashboardDataset).toHaveBeenCalledTimes(1)
    await userEvent.click(screen.getByRole('button', { name: 'Open Dashboard B' }))

    expect(screen.queryByText('Dashboard A')).not.toBeInTheDocument()
    expect(sidebar()).not.toHaveTextContent('Orders')
    expect(dashboardsApi.getDashboardDataset).toHaveBeenCalledTimes(1)
    vi.mocked(dashboardsApi.getDashboardDataset).mockResolvedValue({
      display_name: 'Updated orders', table_name: 'Orders', semantic_layer: {}, can_chat: false,
    })

    await act(async () => {
      resolveDashboardB({ ...dashboardA, id: 'dash-2', title: 'Dashboard B' })
    })
    expect(await screen.findByText('Dashboard B')).toBeInTheDocument()
    await waitFor(() => expect(sidebar()).toHaveTextContent('Updated orders'))
    expect(dashboardsApi.getDashboardDataset).toHaveBeenCalledTimes(2)
  })

  // UX-016 items 6-8: one central recovery transition, workspace-scoped
  // state cleared before other content renders, and a share view recovering
  // like any other page (a share link opens for signed-in members only).
  describe('session recovery', () => {
    it('replaces the app with the terminal Access revoked state on a reported membership_revoked', async () => {
      render(
        <MemoryRouter initialEntries={['/datasets']}>
          <App />
        </MemoryRouter>,
      )

      expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()

      reportSessionInvalid({ code: 'membership_revoked', other_workspaces: [] })

      expect(await screen.findByRole('heading', { name: 'Access revoked' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Sign in again' })).toBeInTheDocument()
      expect(screen.queryByLabelText('Datasets page')).not.toBeInTheDocument()
    })

    it('clears the Workspace-scoped dataset-context cache before the recovery screen (or anything else) renders', async () => {
      render(
        <MemoryRouter initialEntries={['/datasets']}>
          <App />
        </MemoryRouter>,
      )
      await screen.findByLabelText('Datasets page')

      getDatasetContextCache().set('dataset-1', {
        name: 'orders',
        schema_version: 'v1',
        canChat: true,
      })
      expect(getDatasetContextCache().size).toBe(1)

      reportSessionInvalid({ code: 'membership_revoked', other_workspaces: [] })

      expect(getDatasetContextCache().size).toBe(0)
      expect(await screen.findByRole('heading', { name: 'Access revoked' })).toBeInTheDocument()
    })

    it('recovers a dead session on a share view like any other page', async () => {
      render(
        <MemoryRouter initialEntries={['/datasets/dataset-1/dashboards/dash-1?share_token=abc123']}>
          <App />
        </MemoryRouter>,
      )

      expect(await screen.findByText('Q1 Revenue')).toBeInTheDocument()

      act(() => {
        reportSessionInvalid({ code: 'session_invalid', other_workspaces: [] })
      })

      expect(await screen.findByLabelText('Session recovery page')).toBeInTheDocument()
    })

    it('does not let an unrelated share_token query suppress session recovery', async () => {
      render(
        <MemoryRouter initialEntries={['/datasets?share_token=abc123']}>
          <App />
        </MemoryRouter>,
      )

      expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()

      act(() => {
        reportSessionInvalid({ code: 'session_invalid', other_workspaces: [] })
      })

      expect(await screen.findByLabelText('Session recovery page')).toBeInTheDocument()
    })

    it('keeps one-time backup codes on screen when the ended session is discovered', async () => {
      render(
        <MemoryRouter initialEntries={['/datasets']}>
          <App />
        </MemoryRouter>,
      )
      expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()

      act(() => {
        announceAccountChange({
          kind: 'authenticator_enabled',
          backupCodes: ['aaaa-1111', 'bbbb-2222'],
        })
      })
      expect(await screen.findByRole('heading', { name: 'Save your backup codes' })).toBeVisible()
      expect(screen.queryByLabelText('Datasets page')).toBeNull()

      // The next request fails with a 401: recovery would normally replace the page.
      act(() => {
        reportSessionInvalid({ code: 'session_invalid', other_workspaces: [] })
      })
      expect(screen.queryByLabelText('Session recovery page')).toBeNull()
      expect(screen.getByRole('list', { name: 'Backup codes' })).toHaveTextContent('aaaa-1111')
      expect(screen.getByRole('list', { name: 'Backup codes' })).toHaveTextContent('bbbb-2222')

      // Leaving needs the confirmation, then lands on sign-in with no logout request.
      const proceed = screen.getByRole('button', { name: 'Continue to sign in' })
      expect(proceed).toBeDisabled()
      await userEvent.click(screen.getByRole('checkbox', { name: /saved these backup codes/i }))
      // The server has ended the session, so the next check finds none.
      vi.mocked(authApi.loadSession).mockResolvedValue(null)
      await userEvent.click(proceed)

      expect(await screen.findByLabelText('Login page')).toBeInTheDocument()
      expect(authApi.logout).not.toHaveBeenCalled()
      expect(screen.queryByRole('list', { name: 'Backup codes' })).toBeNull()
      expect(getAccountChange()).toBeNull()
    })

    it('announces a password change over recovery and returns to sign-in', async () => {
      render(
        <MemoryRouter initialEntries={['/datasets']}>
          <App />
        </MemoryRouter>,
      )
      expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()

      act(() => {
        announceAccountChange({ kind: 'password_changed' })
        reportSessionInvalid({ code: 'session_invalid', other_workspaces: [] })
      })

      expect(await screen.findByRole('heading', { name: 'Password changed' })).toBeVisible()
      expect(screen.queryByLabelText('Session recovery page')).toBeNull()
      vi.mocked(authApi.loadSession).mockResolvedValue(null)
      await userEvent.click(screen.getByRole('button', { name: 'Continue to sign in' }))
      expect(await screen.findByLabelText('Login page')).toBeInTheDocument()
    })

    it('does not replay an expired Report address for an already signed-in teammate', async () => {
      const previous = await authApi.loadSession()
      const path = '/datasets/dataset-1/reports/dash-1'
      render(
        <MemoryRouter initialEntries={[path]}>
          <App />
        </MemoryRouter>,
      )
      expect(await screen.findByText('Q1 Revenue')).toBeVisible()
      act(() => { reportSessionInvalid({ code: 'session_invalid' }, path) })
      vi.mocked(authApi.loadSession).mockResolvedValue({
        ...previous!,
        user_id: 'user-2',
        workspace_id: 'workspace-2',
        workspace_name: 'Beta Inc',
        user_email: 'another@example.test',
      })

      await userEvent.click(await screen.findByRole('button', { name: 'Sign in again' }))

      expect(await screen.findByLabelText('Datasets page')).toBeVisible()
      expect(dashboardsApi.getDashboard).not.toHaveBeenCalledWith('workspace-2', 'dash-1')
      expect(authApi.logout).not.toHaveBeenCalled()
    })

    it('leaves recovery before clearing it so a protected request cannot re-arm over login', async () => {
      const realResetSessionRecovery = sessionRecoveryApi.resetSessionRecovery
      vi.spyOn(sessionRecoveryApi, 'resetSessionRecovery').mockImplementation(() => {
        // A browser external-store notification can commit synchronously. Force
        // that boundary here so the protected subtree's mount effect runs
        // before the handler continues to its next auth-state update.
        flushSync(() => realResetSessionRecovery())
      })
      let serverSession: authApi.AuthSession | null = {
        user_id: 'user-1',
        workspace_id: 'workspace-1',
        workspace_name: 'Acme Corp',
        user_email: 'admin@acme.com',
        role: 'admin',
        capabilities: [...ALL_CAPABILITIES],
        capabilities_version: 'v-admin-all',
      }
      vi.mocked(authApi.loadSession).mockImplementation(() => Promise.resolve(serverSession))
      let datasetLoads = 0
      vi.mocked(datasetsApi.listDatasets).mockImplementation(async () => {
        datasetLoads += 1
        if (!serverSession) {
          // Model the typed 401 a protected page would receive if it were
          // briefly remounted while the recovery screen is being cleared.
          reportSessionInvalid({ code: 'session_invalid', other_workspaces: [] })
        }
        return []
      })

      render(
        <MemoryRouter initialEntries={['/datasets']}>
          <App />
        </MemoryRouter>,
      )
      await screen.findByLabelText('Datasets page')
      await waitFor(() => expect(datasetLoads).toBe(1))
      serverSession = null

      act(() => {
        reportSessionInvalid({ code: 'session_invalid', other_workspaces: [] })
      })
      expect(await screen.findByLabelText('Session recovery page')).toBeInTheDocument()

      await userEvent.click(screen.getByRole('button', { name: 'Sign in again' }))
      expect(await screen.findByLabelText('Login page')).toBeInTheDocument()
      await act(async () => {
        await Promise.resolve()
        await Promise.resolve()
      })

      expect(datasetLoads).toBe(1)
      expect(authApi.logout).not.toHaveBeenCalled()
      expect(screen.queryByLabelText('Session recovery page')).not.toBeInTheDocument()
      expect(screen.getByLabelText('Login page')).toBeInTheDocument()
    })

    it('retires a revoked session locally and leaves the old Report behind after login', async () => {
      let serverSession: authApi.AuthSession | null = {
        user_id: 'user-1',
        workspace_id: 'workspace-1',
        workspace_name: 'Acme Corp',
        user_email: 'admin@acme.com',
        role: 'admin',
        capabilities: [...ALL_CAPABILITIES],
        capabilities_version: 'v-admin-all',
      }
      vi.mocked(authApi.loadSession).mockImplementation(() => Promise.resolve(serverSession))
      vi.mocked(authApi.login).mockImplementation(async () => {
        const freshSession: authApi.AuthSession = {
          user_id: 'user-2',
          workspace_id: 'workspace-2',
          workspace_name: 'Beta Inc',
          user_email: 'someone-else@example.com',
          role: 'admin',
          capabilities: [...ALL_CAPABILITIES],
          capabilities_version: 'v-admin-all',
        }
        serverSession = freshSession
        return freshSession
      })

      render(
        <MemoryRouter initialEntries={['/datasets']}>
          <App />
        </MemoryRouter>,
      )
      await screen.findByLabelText('Datasets page')
      const baselineEpoch = getAuthEpoch()
      serverSession = null
      reportSessionInvalid(
        { code: 'membership_revoked', other_workspaces: [] },
        '/datasets/dataset-1/reports/dash-1',
      )
      await screen.findByRole('heading', { name: 'Access revoked' })

      await userEvent.click(screen.getByRole('button', { name: 'Sign in again' }))
      await screen.findByLabelText('Login page')
      expect(authApi.logout).not.toHaveBeenCalled()
      expect(getAuthEpoch()).toBe(baselineEpoch + 1)

      await userEvent.type(screen.getByLabelText('Email'), 'someone-else@example.com')
      await userEvent.type(screen.getByLabelText('Password'), 'correct-password')
      await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))

      await screen.findByLabelText('Datasets page')
      expect(getAuthEpoch()).toBe(baselineEpoch + 2)
    })
  })

  it('renders the accept invitation page for unauthenticated invite links', async () => {
    vi.mocked(authApi.loadSession).mockResolvedValue(null)

    render(
      <MemoryRouter initialEntries={['/accept-invite?token=abc123']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Accept invitation page')).toBeInTheDocument()
    expect(await screen.findByDisplayValue('invitee@example.com')).toBeInTheDocument()
  })

  // UX-004 item 1: the blanket `isAuthenticated ? <Navigate to="/datasets"/>`
  // redirect on `/accept-invite` is gone — an authenticated visitor renders
  // the page's own signed-in state instead. The default session
  // (admin@acme.com) does not match the default invitation fixture
  // (invitee@example.com), so this also exercises the mismatched-account
  // state end to end through real routing, not just the component test.
  it('renders the accept invitation page while authenticated instead of redirecting to /datasets (UX-004)', async () => {
    render(
      <MemoryRouter initialEntries={['/accept-invite?token=abc123']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Accept invitation page')).toBeInTheDocument()
    expect(screen.queryByLabelText('Datasets page')).not.toBeInTheDocument()
    expect(
      await screen.findByText(
        /signed in as admin@acme\.com.*invitation is for invitee@example\.com/i,
      ),
    ).toBeInTheDocument()
  })

  it('keeps Workspace switching and authenticated invitation acceptance hidden when rollout is off', async () => {
    vi.mocked(rolloutApi.loadRolloutFlags).mockResolvedValue({
      destructive_lifecycle: false,
      public_share_resolution: false,
      active_workspace_switching: false,
      new_shell: false,
    })

    const first = render(
      <MemoryRouter initialEntries={['/accept-invite?token=abc123']}>
        <App />
      </MemoryRouter>,
    )
    expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()
    expect(screen.queryByLabelText('Accept invitation page')).not.toBeInTheDocument()
    first.unmount()

    render(
      <MemoryRouter initialEntries={['/datasets']}>
        <App />
      </MemoryRouter>,
    )
    await userEvent.click(await screen.findByRole('button', { name: /workspace menu/i }))
    expect(screen.queryByRole('group', { name: /switch workspace/i })).not.toBeInTheDocument()
    expect(authApi.listMemberships).not.toHaveBeenCalled()
  })

  it('fails closed when rollout flags cannot be loaded', async () => {
    vi.mocked(rolloutApi.loadRolloutFlags).mockRejectedValue(new TypeError('network down'))

    render(
      <MemoryRouter initialEntries={['/accept-invite?token=abc123']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()
    expect(screen.queryByLabelText('Accept invitation page')).not.toBeInTheDocument()
  })

  it('signed-in acceptance clears Workspace-scoped state before activating the invited session', async () => {
    let serverSession: authApi.AuthSession = {
      user_id: 'user-1',
      workspace_id: 'workspace-1',
      workspace_name: 'Current Co',
      user_email: 'invitee@example.com',
      role: 'member',
      capabilities: ['view_dataset', 'chat_dataset', 'dashboard_view'],
      capabilities_version: 'v-current',
    }
    vi.mocked(authApi.loadSession).mockImplementation(() => Promise.resolve(serverSession))
    vi.mocked(authApi.acceptInvitationAuthenticated).mockImplementation(async () => {
      serverSession = {
        ...serverSession,
        workspace_id: 'workspace-2',
        workspace_name: 'Acme Corp',
        capabilities_version: 'v-invited',
      }
      return serverSession
    })
    getDatasetContextCache().set('old-dataset', {
      name: 'Foreign orders',
      schema_version: 'v1',
      canChat: true,
    })

    render(
      <MemoryRouter initialEntries={['/accept-invite?token=abc123']}>
        <App />
      </MemoryRouter>,
    )

    await userEvent.click(await screen.findByRole('button', { name: /join acme corp/i }))

    expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()
    expect(getDatasetContextCache().size).toBe(0)
    expect(screen.getByRole('button', { name: /workspace menu/i })).toHaveAttribute(
      'title',
      'Acme Corp',
    )
  })

  // UX-004 item 6: a protected deep link visited while signed out must
  // survive Login, not silently collapse to /datasets — the gap this fixes
  // is in the bare `<Navigate to="/login" replace />` that used to guard
  // every route, which carried no memory of where the visitor was headed.
  it('preserves a protected deep link through Login and lands back on it after signing in (UX-004 item 6)', async () => {
    // Stateful, like the epoch test above: App's bootstrap effect re-runs
    // `loadSession()` on every /login <-> non-/login transition (including
    // the one navigating AWAY from /login right after a successful login),
    // so a single fixed `mockResolvedValue(null)` would spuriously revert
    // the just-authenticated state back to unauthenticated on that second
    // fetch.
    let serverSession: authApi.AuthSession | null = null
    vi.mocked(authApi.loadSession).mockImplementation(() => Promise.resolve(serverSession))
    vi.mocked(authApi.login).mockImplementation(async () => {
      serverSession = {
        user_id: 'user-1',
        workspace_id: 'workspace-1',
        user_email: 'admin@acme.com',
        role: 'admin',
        capabilities: [...ALL_CAPABILITIES],
        capabilities_version: 'v-admin-all',
        workspace_name: 'Acme Corp',
      }
      return serverSession
    })
    vi.mocked(authApi.listMemberships).mockResolvedValue([
      {
        workspace_id: 'workspace-1',
        workspace_name: 'Acme Corp',
        role: 'admin',
        is_current: true,
      },
    ])
    vi.mocked(authApi.switchWorkspace).mockImplementation(async () => serverSession!)
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue({ ok: true } as Response)

    render(
      <MemoryRouter initialEntries={['/connections/connection-1']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Login page')).toBeInTheDocument()

    await userEvent.type(screen.getByLabelText('Email'), 'admin@acme.com')
    await userEvent.type(screen.getByLabelText('Password'), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByLabelText('Connection detail page')).toBeInTheDocument()
    fetchSpy.mockRestore()
  })

  it('authorizes a signed-out deep link against the chosen Workspace before mounting it', async () => {
    const alphaSession: authApi.AuthSession = {
      user_id: 'user-1',
      workspace_id: 'workspace-1',
      user_email: 'admin@acme.com',
      role: 'admin',
      capabilities: [...ALL_CAPABILITIES],
      capabilities_version: 'v-admin-all',
      workspace_name: 'Acme Corp',
    }
    const betaSession: authApi.AuthSession = {
      user_id: 'user-1',
      workspace_id: 'workspace-2',
      workspace_name: 'Beta Inc',
      user_email: 'admin@acme.com',
      role: 'viewer',
      capabilities: ['view_dataset', 'dashboard_view'],
      capabilities_version: 'v-beta-viewer',
    }
    let serverSession: authApi.AuthSession | null = null
    vi.mocked(authApi.loadSession).mockImplementation(() => Promise.resolve(serverSession))
    vi.mocked(authApi.login).mockImplementation(async () => {
      serverSession = alphaSession
      return alphaSession
    })
    vi.mocked(authApi.listMemberships).mockResolvedValue([
      { workspace_id: 'workspace-1', workspace_name: 'Acme Corp', role: 'admin', is_current: true },
      {
        workspace_id: 'workspace-2',
        workspace_name: 'Beta Inc',
        role: 'viewer',
        is_current: false,
      },
    ])
    vi.mocked(authApi.switchWorkspace).mockImplementation(async () => {
      serverSession = betaSession
      return betaSession
    })

    render(
      <MemoryRouter initialEntries={['/admin/jobs']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Login page')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Email'), 'admin@acme.com')
    await userEvent.type(screen.getByLabelText('Password'), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await userEvent.click(await screen.findByRole('button', { name: /beta inc/i }))

    expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()
    expect(screen.queryByLabelText('Jobs page')).not.toBeInTheDocument()
    expect(jobsApi.listJobs).not.toHaveBeenCalled()
  })

  // UX-004 items 4/5: authorize the current URL against the target session
  // before that session can render. An Admin-only URL must fall back to the
  // safe Datasets index when the target membership is a Viewer.
  it('switching Workspace falls back before rendering a destination the target session cannot use', async () => {
    vi.mocked(authApi.listMemberships).mockResolvedValue([
      { workspace_id: 'workspace-1', workspace_name: 'Acme Corp', role: 'admin', is_current: true },
      {
        workspace_id: 'workspace-2',
        workspace_name: 'Beta Inc',
        role: 'viewer',
        is_current: false,
      },
    ])
    vi.mocked(authApi.switchWorkspace).mockResolvedValue({
      user_id: 'user-1',
      workspace_id: 'workspace-2',
      workspace_name: 'Beta Inc',
      user_email: 'admin@acme.com',
      role: 'viewer',
      capabilities: ['view_dataset', 'dashboard_view'],
      capabilities_version: 'v-beta-viewer',
    })

    render(
      <MemoryRouter initialEntries={['/admin/jobs']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Jobs page')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /workspace menu/i }))
    const target = await screen.findByRole('menuitem', { name: /beta inc/i })
    await userEvent.click(target)

    expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()
    expect(screen.queryByLabelText('Forbidden route')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Jobs page')).not.toBeInTheDocument()
  })

  it('renders the login page even when bootstrap fallback is configured', async () => {
    vi.mocked(authApi.loadSession).mockResolvedValue(null)
    vi.stubEnv('VITE_BOOTSTRAP_USER_ID', 'user-123')
    vi.stubEnv('VITE_BOOTSTRAP_WORKSPACE_ID', 'workspace-456')

    render(
      <MemoryRouter initialEntries={['/login']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Login page')).toBeInTheDocument()
  })

  it('renders the accept invitation page even when bootstrap fallback is configured', async () => {
    vi.mocked(authApi.loadSession).mockResolvedValue(null)
    vi.stubEnv('VITE_BOOTSTRAP_USER_ID', 'user-123')
    vi.stubEnv('VITE_BOOTSTRAP_WORKSPACE_ID', 'workspace-456')

    render(
      <MemoryRouter initialEntries={['/accept-invite?token=abc123']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Accept invitation page')).toBeInTheDocument()
    expect(await screen.findByDisplayValue('invitee@example.com')).toBeInTheDocument()
  })

  it('renders the connections page at /connections', async () => {
    render(
      <MemoryRouter initialEntries={['/connections']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Connections page')).toBeInTheDocument()
  })

  it('renders the connection detail page at /connections/:id', async () => {
    render(
      <MemoryRouter initialEntries={['/connections/connection-1']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Connection detail page')).toBeInTheDocument()
  })

  it('renders the health page at /health', async () => {
    render(
      <MemoryRouter initialEntries={['/health']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Health page')).toBeInTheDocument()
  })

  it('renders the configurator page at /datasets/new', async () => {
    render(
      <MemoryRouter initialEntries={['/datasets/new']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Configurator page')).toBeInTheDocument()
  })

  it('renders the dataset settings page at /datasets/:id/settings', async () => {
    render(
      <MemoryRouter initialEntries={['/datasets/dataset-1/settings']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Dataset settings page')).toBeInTheDocument()
  })

  it('renders the widget catalog page at /admin/widget-catalog', async () => {
    render(
      <MemoryRouter initialEntries={['/admin/widget-catalog']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Widget catalog page')).toBeInTheDocument()
  })

  it('renders the jobs page at /admin/jobs', async () => {
    render(
      <MemoryRouter initialEntries={['/admin/jobs']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Jobs page')).toBeInTheDocument()
  })

  it('renders the workspace settings page at /workspace/settings', async () => {
    render(
      <MemoryRouter initialEntries={['/workspace/settings']}>
        <App />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Workspace settings page')).toBeInTheDocument()
  })

  it('shows the workspace sidebar on regular routes', async () => {
    render(
      <MemoryRouter initialEntries={['/connections']}>
        <App />
      </MemoryRouter>,
    )

    expect(
      await screen.findByRole('complementary', { name: /workspace sidebar/i }),
    ).toBeInTheDocument()
  })

  it('shows the workspace sidebar on /datasets/new so Configure never ejects you from the app', async () => {
    render(
      <MemoryRouter initialEntries={['/datasets/new']}>
        <App />
      </MemoryRouter>,
    )

    await screen.findByLabelText('Configurator page')
    expect(
      await screen.findByRole('complementary', { name: /workspace sidebar/i }),
    ).toBeInTheDocument()
  })

  // UX-006 Slice B: route and shell policy. Member/Viewer fixtures below
  // carry exactly the capability strings the backend's role matrix grants
  // them (see `backend/permissions/resolver.py`'s `_MATRIX`) — this is the
  // "one parameterized role × route contract" the test plan asks for, not a
  // second hand-written per-test list.
  describe('capability-aware route gating', () => {
    const MEMBER_SESSION: authApi.AuthSession = {
      user_id: 'user-2',
      workspace_id: 'workspace-1',
      user_email: 'member@acme.com',
      role: 'member',
      capabilities: [
        'view_connections',
        'view_dataset',
        'chat_dataset',
        'pin_create',
        'dashboard_edit',
        'dashboard_view',
      ],
      capabilities_version: 'v-member',
      workspace_name: 'Acme Corp',
    }

    const VIEWER_SESSION: authApi.AuthSession = {
      user_id: 'user-3',
      workspace_id: 'workspace-1',
      user_email: 'viewer@acme.com',
      role: 'viewer',
      capabilities: ['view_connections', 'view_dataset', 'dashboard_view'],
      capabilities_version: 'v-viewer',
      workspace_name: 'Acme Corp',
    }

    it('a Viewer session denied at /workspace/settings sees the named forbidden state, not the page', async () => {
      vi.mocked(authApi.loadSession).mockResolvedValue(VIEWER_SESSION)

      render(
        <MemoryRouter initialEntries={['/workspace/settings']}>
          <App />
        </MemoryRouter>,
      )

      expect(await screen.findByLabelText('Forbidden route')).toBeInTheDocument()
      expect(screen.queryByLabelText('Workspace settings page')).not.toBeInTheDocument()
    })

    it('the forbidden state at /workspace/settings never calls getWorkspaceSettings — the surprise-403 request is never sent', async () => {
      vi.mocked(authApi.loadSession).mockResolvedValue(MEMBER_SESSION)

      render(
        <MemoryRouter initialEntries={['/workspace/settings']}>
          <App />
        </MemoryRouter>,
      )

      await screen.findByLabelText('Forbidden route')
      expect(workspaceSettingsApi.getWorkspaceSettings).not.toHaveBeenCalled()
    })

    it('a Member session denied at /admin/jobs never calls listJobs', async () => {
      vi.mocked(authApi.loadSession).mockResolvedValue(MEMBER_SESSION)

      render(
        <MemoryRouter initialEntries={['/admin/jobs']}>
          <App />
        </MemoryRouter>,
      )

      expect(await screen.findByLabelText('Forbidden route')).toBeInTheDocument()
      expect(screen.queryByLabelText('Jobs page')).not.toBeInTheDocument()
      expect(jobsApi.listJobs).not.toHaveBeenCalled()
    })

    it('a Member session denied at /datasets/new never calls the configurator API', async () => {
      vi.mocked(authApi.loadSession).mockResolvedValue(MEMBER_SESSION)

      render(
        <MemoryRouter initialEntries={['/datasets/new']}>
          <App />
        </MemoryRouter>,
      )

      expect(await screen.findByLabelText('Forbidden route')).toBeInTheDocument()
      expect(screen.queryByLabelText('Configurator page')).not.toBeInTheDocument()
      expect(configuratorApi.listConnections).not.toHaveBeenCalled()
    })

    it('a Viewer session is still allowed at /connections (view_connections) — denial is per-route, not per-session', async () => {
      vi.mocked(authApi.loadSession).mockResolvedValue(VIEWER_SESSION)

      render(
        <MemoryRouter initialEntries={['/connections']}>
          <App />
        </MemoryRouter>,
      )

      expect(await screen.findByLabelText('Connections page')).toBeInTheDocument()
      expect(screen.queryByLabelText('Forbidden route')).not.toBeInTheDocument()
    })

    it('the forbidden screen at /admin/widget-catalog offers a working link back to a route the Member can reach', async () => {
      vi.mocked(authApi.loadSession).mockResolvedValue(MEMBER_SESSION)

      render(
        <MemoryRouter initialEntries={['/admin/widget-catalog']}>
          <App />
        </MemoryRouter>,
      )

      await screen.findByLabelText('Forbidden route')
      const link = screen.getByRole('link', { name: /go to datasets/i })
      expect(link).toHaveAttribute('href', '/datasets')

      await userEvent.click(link)
      expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()
    })
  })
})
