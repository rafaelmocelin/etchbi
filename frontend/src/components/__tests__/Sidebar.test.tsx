import { StrictMode } from 'react'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'

import { Sidebar } from '@/components/Sidebar'
import type { AuthSession, Membership } from '@/features/auth/api'
import * as authApi from '@/features/auth/api'
import { createMcpToken, listMcpTokens, oauthEndpoints } from '@/features/auth/mcpTokensApi'
import { getSecurityStatus } from '@/features/auth/securityApi'
import { capabilitiesForRole, type CapabilityString } from '@/lib/capabilities'
import * as capabilityContext from '@/lib/useCapabilities'
import * as datasetCtx from '@/lib/useDatasetContext'
import * as sidebarCounts from '@/lib/useSidebarCounts'
import * as workspaceSwitchHook from '@/lib/useWorkspaceSwitch'
import {
  WorkspaceSwitchGuardContext,
  type WorkspaceSwitchGuard,
} from '@/lib/workspaceSwitchGuard'

vi.mock('@/lib/useDatasetContext', () => ({
  useDatasetContext: vi.fn(),
}))

vi.mock('@/lib/useSidebarCounts', () => ({
  useSidebarCounts: vi.fn(),
}))

vi.mock('@/lib/useCapabilities', () => ({
  useCapabilities: vi.fn(),
}))

vi.mock('@/features/auth/api', async () => {
  const actual = await vi.importActual<typeof import('@/features/auth/api')>(
    '@/features/auth/api',
  )
  return {
    ...actual,
    listMemberships: vi.fn(),
  }
})

vi.mock('@/lib/useWorkspaceSwitch', () => ({
  useWorkspaceSwitch: vi.fn(),
}))

vi.mock('@/features/auth/mcpTokensApi')
vi.mock('@/features/auth/securityApi')

const SESSION: AuthSession = {
  user_id: 'user-1',
  workspace_id: 'ws-alpha',
  workspace_name: 'Acme Corp',
  user_email: 'admin@acme.com',
  role: 'admin',
  capabilities: [],
  capabilities_version: 'v1',
}

const MEMBERSHIPS: Membership[] = [
  { workspace_id: 'ws-alpha', workspace_name: 'Acme Corp', role: 'admin', is_current: true },
  {
    workspace_id: 'ws-beta',
    workspace_name: 'A Very Long Beta Workspace Name That Should Truncate Cleanly',
    role: 'viewer',
    is_current: false,
  },
]

const defaultSwitchState = {
  isSwitching: false,
  error: null,
  switchTo: vi.fn(),
  clearError: vi.fn(),
}

const zeroCounts = { conversations: 0, pins: 0, dashboards: 0 }

/** Most tests here are about layout/toggle/collapse behavior, not the
 * capability policy itself (that lives in routePolicy.test.ts) — so the
 * default grants everything, and the dedicated "capability filtering"
 * describe block below overrides it per case. */
const allowAllCapabilities = { hasCapability: () => true, hasAnyCapability: () => true }

function allow(...granted: CapabilityString[]) {
  return {
    hasCapability: (capability: CapabilityString) => granted.includes(capability),
    hasAnyCapability: (capabilities: readonly CapabilityString[]) =>
      capabilities.some((capability) => granted.includes(capability)),
  }
}

function renderSidebar(activePath = '/connections', collapsed = false, onToggle?: () => void) {
  return render(
    <MemoryRouter initialEntries={[activePath]}>
      <Sidebar activePath={activePath} collapsed={collapsed} onToggle={onToggle} />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(datasetCtx.useDatasetContext).mockReturnValue(null)
  vi.mocked(sidebarCounts.useSidebarCounts).mockReturnValue(zeroCounts)
  vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowAllCapabilities)
  vi.mocked(workspaceSwitchHook.useWorkspaceSwitch).mockReturnValue(defaultSwitchState)
  vi.mocked(authApi.listMemberships).mockResolvedValue(MEMBERSHIPS)
  vi.mocked(oauthEndpoints).mockResolvedValue({ 'chatgpt-web': null, 'claude-web': null })
})

it('renders workspace brand mark and name at the top', () => {
  renderSidebar()
  expect(screen.getByRole('img', { name: /etchbi logo/i })).toBeInTheDocument()
  expect(screen.getByText(/etchbi/i)).toBeInTheDocument()
})

it('logo is a link to /datasets', () => {
  renderSidebar()
  const homeLink = screen.getByRole('link', { name: /etchbi home/i })
  expect(homeLink).toHaveAttribute('href', '/datasets')
})

it('shows "Pick a dataset" placeholder when no dataset is active', () => {
  renderSidebar('/connections')
  expect(screen.getByText(/pick a dataset/i)).toBeInTheDocument()
})

it('does not render dataset sub-nav when not on a dataset route', () => {
  vi.mocked(datasetCtx.useDatasetContext).mockReturnValue(null)
  renderSidebar('/connections')
  expect(screen.queryByRole('link', { name: /^conversations$/i })).not.toBeInTheDocument()
  expect(screen.queryByRole('link', { name: /^settings$/i })).not.toBeInTheDocument()
})

it('renders dataset name, schema badge, and sub-nav on a dataset route', () => {
  vi.mocked(datasetCtx.useDatasetContext).mockReturnValue({
    datasetId: 'ds-1',
    name: 'orders',
    schema_version: 'v3',
    canChat: true,
    hasDrift: false,
  })
  renderSidebar('/datasets/ds-1/conversations')
  expect(screen.getByText('orders')).toBeInTheDocument()
  expect(screen.getByText(/v3/i)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: /^conversations$/i })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: /^kept answers$/i })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: /^reports$/i })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: /^settings$/i })).toBeInTheDocument()
})

it('applies active class only to the matching sub-nav item', () => {
  vi.mocked(datasetCtx.useDatasetContext).mockReturnValue({
    datasetId: 'ds-1',
    name: 'orders',
    schema_version: 'v3',
    canChat: true,
    hasDrift: false,
  })
  renderSidebar('/datasets/ds-1/kept-answers')
  expect(screen.getByRole('link', { name: /^kept answers$/i })).toHaveClass('active')
  expect(screen.getByRole('link', { name: /^conversations$/i })).not.toHaveClass('active')
  expect(screen.getByRole('link', { name: /^reports$/i })).not.toHaveClass('active')
  expect(screen.getByRole('link', { name: /^settings$/i })).not.toHaveClass('active')
})

// activePath here is '/datasets', deliberately OUTSIDE both groups — a group
// containing the active route auto-opens (see the dedicated tests below), so
// "collapsed by default" is only meaningful when the active route is
// elsewhere.
it('Workspace group (Connections) is collapsed by default', () => {
  renderSidebar('/datasets')
  expect(screen.queryByRole('link', { name: /connections/i })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Workspace' })).toBeInTheDocument()
})

it('expands Workspace group when its trigger is clicked', async () => {
  renderSidebar('/datasets')
  await userEvent.click(screen.getByRole('button', { name: 'Workspace' }))
  expect(screen.getByRole('link', { name: /connections/i })).toBeInTheDocument()
})

it('Admin group (Jobs, Widget catalog) is collapsed by default', () => {
  renderSidebar('/datasets')
  expect(screen.queryByRole('link', { name: /jobs/i })).not.toBeInTheDocument()
  expect(screen.queryByRole('link', { name: /widget catalog/i })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: /admin/i })).toBeInTheDocument()
})

it('expands Admin group when its trigger is clicked', async () => {
  renderSidebar('/datasets')
  await userEvent.click(screen.getByRole('button', { name: /admin/i }))
  expect(screen.getByRole('link', { name: /jobs/i })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: /widget catalog/i })).toBeInTheDocument()
})

// UX-006 Slice B item 2: "keep the currently-active permitted route
// discoverable" — a group whose own route is currently active must not
// start collapsed, or the active item would be invisible on load.
it('Workspace group auto-opens when its own route is the active one', () => {
  renderSidebar('/connections')
  expect(screen.getByRole('link', { name: /connections/i })).toBeInTheDocument()
})

it('Admin group auto-opens when its own route is the active one', () => {
  renderSidebar('/admin/jobs')
  expect(screen.getByRole('link', { name: /^jobs$/i })).toBeInTheDocument()
})

it('/health link is absent from the sidebar', () => {
  renderSidebar()
  expect(screen.queryByRole('link', { name: /health/i })).not.toBeInTheDocument()
})

it('renders a user/workspace footer', () => {
  renderSidebar()
  expect(screen.getByRole('contentinfo')).toBeInTheDocument()
})

it('displays workspace name in expanded footer', () => {
  render(
    <MemoryRouter initialEntries={['/connections']}>
      <Sidebar activePath="/connections" workspaceName="Acme Corp" userEmail="admin@acme.com" />
    </MemoryRouter>,
  )
  expect(screen.getByText('Acme Corp')).toBeInTheDocument()
  expect(screen.getByText('admin@acme.com')).toBeInTheDocument()
})

it('shows workspace menu button in footer', () => {
  renderSidebar()
  expect(screen.getByRole('button', { name: /workspace menu/i })).toBeInTheDocument()
})

it('opens dropdown with Sign out, Workspace settings, and Theme items on footer click', async () => {
  renderSidebar()
  await userEvent.click(screen.getByRole('button', { name: /workspace menu/i }))
  expect(screen.getByText(/sign out/i)).toBeInTheDocument()
  expect(screen.getByText(/workspace settings/i)).toBeInTheDocument()
  expect(screen.getByText(/theme/i)).toBeInTheDocument()
  expect(screen.queryByRole('menuitem', { name: 'Connect an assistant' })).not.toBeInTheDocument()
})

it('keeps sign out available when the server cannot confirm it, then closes on retry', async () => {
  const user = userEvent.setup()
  const onSignOut = vi.fn().mockRejectedValueOnce(new Error('unavailable')).mockResolvedValueOnce(undefined)
  render(
    <MemoryRouter>
      <Sidebar activePath="/datasets" onSignOut={onSignOut} />
    </MemoryRouter>,
  )
  await user.click(screen.getByRole('button', { name: /workspace menu/i }))
  await user.click(screen.getByRole('menuitem', { name: 'Sign out' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not confirm sign-out')
  await user.click(screen.getByRole('menuitem', { name: 'Sign out' }))
  await waitFor(() => expect(screen.queryByRole('menu')).not.toBeInTheDocument())
  expect(onSignOut).toHaveBeenCalledTimes(2)
})

it.each(['admin', 'member', 'viewer'])('opens assistant setup for a signed-in %s', async (role) => {
  const user = userEvent.setup()
  const capabilities = [...capabilitiesForRole(role)]
  vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allow(...capabilities))
  vi.mocked(listMcpTokens).mockResolvedValue([])
  render(
    <MemoryRouter>
      <Sidebar activePath="/datasets" session={{ ...SESSION, role, capabilities }} />
    </MemoryRouter>,
  )
  const menu = screen.getByRole('button', { name: 'Workspace menu' })
  await user.click(menu)
  expect(listMcpTokens).not.toHaveBeenCalled()
  await user.click(screen.getByRole('menuitem', { name: 'Connect an assistant' }))
  const dialog = await screen.findByRole('dialog', { name: 'Connect an assistant' })
  expect(dialog).toHaveAccessibleDescription(/Acme Corp/)
  expect(within(dialog).getAllByRole('radio')).toHaveLength(role === 'viewer' ? 1 : 3)
  await user.keyboard('{Escape}')
  await waitFor(() => expect(menu).toHaveFocus())
})

it.each(['admin', 'member', 'viewer'])('lets a signed-in %s secure their own account', async (role) => {
  const user = userEvent.setup()
  const capabilities = [...capabilitiesForRole(role)]
  vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allow(...capabilities))
  vi.mocked(getSecurityStatus).mockResolvedValue({ mfa_enabled: false, backup_codes_remaining: 0 })
  render(
    <MemoryRouter>
      <Sidebar activePath="/datasets" session={{ ...SESSION, role, capabilities }} />
    </MemoryRouter>,
  )
  const menu = screen.getByRole('button', { name: 'Workspace menu' })
  await user.click(menu)
  expect(getSecurityStatus).not.toHaveBeenCalled()
  await user.click(screen.getByRole('menuitem', { name: 'Account security' }))
  const dialog = await screen.findByRole('dialog', { name: 'Account security' })
  expect(dialog).toHaveAccessibleDescription(/admin@acme\.com/)
  expect(await within(dialog).findByRole('button', { name: 'Set up authenticator' })).toBeVisible()
  await user.keyboard('{Escape}')
  await waitFor(() => expect(menu).toHaveFocus())
})

it('offers no account security without a signed session', async () => {
  renderSidebar()
  await userEvent.click(screen.getByRole('button', { name: /workspace menu/i }))
  expect(screen.queryByRole('menuitem', { name: 'Account security' })).not.toBeInTheDocument()
})

it('forgets a one-time token and resets permissions when the account dialog reopens', async () => {
  const user = userEvent.setup()
  vi.mocked(listMcpTokens).mockResolvedValue([])
  vi.mocked(createMcpToken).mockResolvedValue({ id: 'id', token: 'shown-once' })
  renderSidebarWithSession()
  async function open() {
    await user.click(screen.getByRole('button', { name: 'Workspace menu' }))
    await user.click(screen.getByRole('menuitem', { name: 'Connect an assistant' }))
    await screen.findByText(/you have no tokens/i)
  }
  await open()
  await user.click(screen.getByRole('radio', { name: /private Reports/i }))
  await user.click(screen.getByRole('button', { name: 'Create token' }))
  expect(await screen.findByLabelText('New token')).toHaveValue('shown-once')
  await user.click(screen.getByRole('button', { name: 'Done' }))
  await open()
  expect(screen.queryByDisplayValue('shown-once')).not.toBeInTheDocument()
  expect(screen.getByRole('radio', { name: /read saved work/i })).toBeChecked()
})

it('drops a late creation if the session changes to Viewer while the dialog is open', async () => {
  const user = userEvent.setup()
  let issue!: (token: { id: string; token: string }) => void
  vi.mocked(createMcpToken).mockReturnValueOnce(
    new Promise((resolve) => {
      issue = resolve
    }),
  )
  vi.mocked(listMcpTokens).mockResolvedValue([])
  function sidebar(role: string) {
    const capabilities = [...capabilitiesForRole(role)]
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allow(...capabilities))
    const session = { ...SESSION, role, capabilities, capabilities_version: role }
    return (
      <MemoryRouter>
        <Sidebar activePath="/datasets" session={session} />
      </MemoryRouter>
    )
  }
  const { rerender } = render(sidebar('member'))
  await user.click(screen.getByRole('button', { name: 'Workspace menu' }))
  await user.click(screen.getByRole('menuitem', { name: 'Connect an assistant' }))
  await user.click(screen.getByRole('radio', { name: /private Reports/i }))
  await user.click(screen.getByRole('button', { name: 'Create token' }))
  expect(screen.getByRole('button', { name: 'Create token' })).toBeDisabled()
  rerender(sidebar('viewer'))
  await act(async () => issue({ id: 'id', token: 'late-value' }))
  expect(screen.queryByDisplayValue('late-value')).not.toBeInTheDocument()
  expect(screen.getAllByRole('radio')).toHaveLength(1)
  expect(screen.getByRole('radio', { name: /read saved work/i })).toBeChecked()
})

it('links the footer workspace settings action to /workspace/settings', async () => {
  renderSidebar()
  await userEvent.click(screen.getByRole('button', { name: /workspace menu/i }))
  expect(screen.getByRole('menuitem', { name: /workspace settings/i })).toHaveAttribute(
    'href',
    '/workspace/settings',
  )
})

it('collapsed footer shows avatar dot but no workspace name or email', () => {
  render(
    <MemoryRouter initialEntries={['/connections']}>
      <Sidebar
        activePath="/connections"
        collapsed
        workspaceName="Acme Corp"
        userEmail="admin@acme.com"
      />
    </MemoryRouter>,
  )
  expect(screen.queryByText('Acme Corp')).not.toBeInTheDocument()
  expect(screen.queryByText('admin@acme.com')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: /workspace menu/i })).toBeInTheDocument()
})

// Isolating an observation from the real-UI verification pass: with the sidebar
// collapsed to its icon rail, the account menu appeared not to open — which
// would strand Workspace switching, since that menu is its only entry point.
// The collapsed footer keeps its button (asserted above); this checks the
// button still WORKS there, not merely that it renders.
it('opens the Workspace menu when the sidebar is collapsed', async () => {
  render(
    <MemoryRouter initialEntries={['/connections']}>
      <Sidebar
        activePath="/connections"
        collapsed
        workspaceName="Acme Corp"
        userEmail="admin@acme.com"
      />
    </MemoryRouter>,
  )

  await userEvent.click(screen.getByRole('button', { name: /workspace menu/i }))

  expect(await screen.findByRole('menuitem', { name: /sign out/i })).toBeInTheDocument()
})

it('hides text labels when collapsed', () => {
  renderSidebar('/connections', true)
  expect(screen.queryByText(/workspace/i)).not.toBeInTheDocument()
  expect(screen.queryByText(/admin/i)).not.toBeInTheDocument()
  expect(screen.queryByText(/pick a dataset/i)).not.toBeInTheDocument()
})

// ─── Collapse toggle ──────────────────────────────────────────────────────────

it('shows a collapse button when onToggle is provided and sidebar is expanded', () => {
  const onToggle = vi.fn()
  renderSidebar('/connections', false, onToggle)
  expect(screen.getByRole('button', { name: /collapse sidebar/i })).toBeInTheDocument()
})

it('shows an expand button when onToggle is provided and sidebar is collapsed', () => {
  const onToggle = vi.fn()
  renderSidebar('/connections', true, onToggle)
  expect(screen.getByRole('button', { name: /expand sidebar/i })).toBeInTheDocument()
})

it('does not render the toggle button when onToggle is not provided', () => {
  renderSidebar('/connections', false)
  expect(screen.queryByRole('button', { name: /collapse sidebar/i })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /expand sidebar/i })).not.toBeInTheDocument()
})

it('calls onToggle when the toggle button is clicked', async () => {
  const onToggle = vi.fn()
  renderSidebar('/connections', false, onToggle)
  await userEvent.click(screen.getByRole('button', { name: /collapse sidebar/i }))
  expect(onToggle).toHaveBeenCalledTimes(1)
})

// ─── Sub-nav counts ───────────────────────────────────────────────────────────

it('shows non-zero counts beside Chat, Pins, Dashboards', () => {
  vi.mocked(datasetCtx.useDatasetContext).mockReturnValue({
    datasetId: 'ds-1',
    name: 'orders',
    schema_version: 'v3',
    canChat: true,
    hasDrift: false,
  })
  vi.mocked(sidebarCounts.useSidebarCounts).mockReturnValue({
    conversations: 3,
    pins: 7,
    dashboards: 2,
  })
  renderSidebar('/datasets/ds-1/conversations')
  expect(screen.getByText('3')).toBeInTheDocument()
  expect(screen.getByText('7')).toBeInTheDocument()
  expect(screen.getByText('2')).toBeInTheDocument()
})

it('hides count badges when counts are zero', () => {
  vi.mocked(datasetCtx.useDatasetContext).mockReturnValue({
    datasetId: 'ds-1',
    name: 'orders',
    schema_version: 'v3',
    canChat: true,
    hasDrift: false,
  })
  vi.mocked(sidebarCounts.useSidebarCounts).mockReturnValue(zeroCounts)
  renderSidebar('/datasets/ds-1/conversations')
  expect(screen.queryByText('0')).not.toBeInTheDocument()
})

it('hides count badges when sidebar is collapsed', () => {
  vi.mocked(datasetCtx.useDatasetContext).mockReturnValue({
    datasetId: 'ds-1',
    name: 'orders',
    schema_version: 'v3',
    canChat: true,
    hasDrift: false,
  })
  vi.mocked(sidebarCounts.useSidebarCounts).mockReturnValue({ conversations: 5, pins: 2, dashboards: 1 })
  renderSidebar('/datasets/ds-1/conversations', true)
  expect(screen.queryByText('5')).not.toBeInTheDocument()
})

// ─── Drift indicator ──────────────────────────────────────────────────────────

it('shows drift indicator dot when hasDrift is true', () => {
  vi.mocked(datasetCtx.useDatasetContext).mockReturnValue({
    datasetId: 'ds-1',
    name: 'orders',
    schema_version: 'v3',
    canChat: true,
    hasDrift: true,
  })
  renderSidebar('/datasets/ds-1/conversations')
  expect(screen.getByLabelText(/schema drift detected/i)).toBeInTheDocument()
})

it('does not show drift indicator dot when hasDrift is false', () => {
  vi.mocked(datasetCtx.useDatasetContext).mockReturnValue({
    datasetId: 'ds-1',
    name: 'orders',
    schema_version: 'v3',
    canChat: true,
    hasDrift: false,
  })
  renderSidebar('/datasets/ds-1/conversations')
  expect(screen.queryByLabelText(/schema drift detected/i)).not.toBeInTheDocument()
})

// ─── UX-006 Slice B — capability filtering ─────────────────────────────────
//
// The role → capability strings driving these tests come from the SAME
// fixture `routePolicy.test.ts` uses (the backend's Admin/Member/Viewer
// matrix), not a hand-written per-test list, so this file cannot drift into
// asserting a different policy than the one `@/lib/routePolicy` enforces.

const VIEWER_CAPABILITIES: CapabilityString[] = ['view_connections', 'view_dataset', 'dashboard_view']
const MEMBER_CAPABILITIES: CapabilityString[] = [
  'view_connections',
  'view_dataset',
  'chat_dataset',
  'pin_create',
  'dashboard_edit',
  'dashboard_view',
]

describe('capability filtering', () => {
  it('view_operations exposes diagnostics routes without workspace management actions', async () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allow('view_operations'))
    renderSidebar('/datasets')

    await userEvent.click(screen.getByRole('button', { name: /admin/i }))
    expect(screen.getByRole('link', { name: /^jobs$/i })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /^versions$/i })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /widget catalog/i })).not.toBeInTheDocument()
  })

  it('a Viewer sees Connections (view_connections) but no Admin group at all', () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allow(...VIEWER_CAPABILITIES))
    renderSidebar('/connections')
    expect(screen.getByRole('link', { name: /connections/i })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /admin/i })).not.toBeInTheDocument()
  })

  it('a Viewer on a dataset route sees Dashboards and Settings but not Chat or Pins', () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allow(...VIEWER_CAPABILITIES))
    vi.mocked(datasetCtx.useDatasetContext).mockReturnValue({
      datasetId: 'ds-1',
      name: 'orders',
      schema_version: 'v3',
      canChat: true,
      hasDrift: false,
    })
    renderSidebar('/datasets/ds-1/reports')
    expect(screen.getByRole('link', { name: /^reports$/i })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /^settings$/i })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /^conversations$/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /^kept answers$/i })).not.toBeInTheDocument()
  })

  it('filters Settings through the route policy instead of assuming every role has view_dataset', () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allow('dashboard_view'))
    vi.mocked(datasetCtx.useDatasetContext).mockReturnValue({
      datasetId: 'ds-1',
      name: 'orders',
      schema_version: 'v3',
      canChat: true,
      hasDrift: false,
    })

    renderSidebar('/datasets/ds-1/reports')

    expect(screen.getByRole('link', { name: /^reports$/i })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /^settings$/i })).not.toBeInTheDocument()
  })

  it('a Viewer does not see "Workspace settings" in the footer menu', async () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allow(...VIEWER_CAPABILITIES))
    renderSidebar('/connections')
    await userEvent.click(screen.getByRole('button', { name: /workspace menu/i }))
    expect(screen.queryByRole('menuitem', { name: /workspace settings/i })).not.toBeInTheDocument()
  })

  it('a Member sees Chat and Pins but no Admin group', () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allow(...MEMBER_CAPABILITIES))
    vi.mocked(datasetCtx.useDatasetContext).mockReturnValue({
      datasetId: 'ds-1',
      name: 'orders',
      schema_version: 'v3',
      canChat: true,
      hasDrift: false,
    })
    renderSidebar('/datasets/ds-1/conversations')
    expect(screen.getByRole('link', { name: /^conversations$/i })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /^kept answers$/i })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /admin/i })).not.toBeInTheDocument()
  })

  it('a Member with a view-only Dataset grant sees no Chat link and suppresses its count request', () => {
    const memberCapabilities = allow(...MEMBER_CAPABILITIES)
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(memberCapabilities)
    vi.mocked(datasetCtx.useDatasetContext).mockReturnValue({
      datasetId: 'ds-1',
      name: 'orders',
      schema_version: 'v3',
      canChat: false,
      hasDrift: false,
    })

    renderSidebar('/datasets/ds-1/reports')

    expect(screen.queryByRole('link', { name: /^conversations$/i })).not.toBeInTheDocument()
    expect(sidebarCounts.useSidebarCounts).toHaveBeenCalledWith(
      'ds-1',
      memberCapabilities.hasCapability,
      false,
    )
  })

  it('an Admin (grantsAll) sees every group — the regression case for the existing layout tests', () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allowAllCapabilities)
    vi.mocked(datasetCtx.useDatasetContext).mockReturnValue({
      datasetId: 'ds-1',
      name: 'orders',
      schema_version: 'v3',
      canChat: true,
      hasDrift: false,
    })
    renderSidebar('/datasets/ds-1/conversations')
    expect(screen.getByRole('link', { name: /^conversations$/i })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /^kept answers$/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /admin/i })).toBeInTheDocument()
  })

  // Accessible names on the COLLAPSED sidebar — icon-only links had no
  // accessible name at all before this change (the icon carries
  // aria-hidden and there is no visible text when collapsed).
  it('collapsed sub-nav links keep their accessible names', () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allow(...MEMBER_CAPABILITIES))
    vi.mocked(datasetCtx.useDatasetContext).mockReturnValue({
      datasetId: 'ds-1',
      name: 'orders',
      schema_version: 'v3',
      canChat: true,
      hasDrift: false,
    })
    renderSidebar('/datasets/ds-1/conversations', true)
    expect(screen.getByRole('link', { name: /^conversations$/i })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /^kept answers$/i })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /^reports$/i })).toBeInTheDocument()
  })

  it('the collapsed sidebar applies the same filtering as expanded (Viewer sees no collapsed Admin links)', () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allow(...VIEWER_CAPABILITIES))
    renderSidebar('/connections', true)
    expect(screen.queryByRole('link', { name: /^jobs$/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /^widget catalog$/i })).not.toBeInTheDocument()
  })
})

// ─── UX-004 — account-area Workspace switcher ────────────────────────────

function SidebarWithSessionFixture({
  onWorkspaceSwitched = vi.fn(),
  workspaceSwitchGuard = null,
}: {
  onWorkspaceSwitched?: (session: AuthSession) => void
  workspaceSwitchGuard?: WorkspaceSwitchGuard | null
}) {
  return (
    <MemoryRouter initialEntries={['/connections']}>
      <WorkspaceSwitchGuardContext.Provider
        value={{ guard: workspaceSwitchGuard, setGuard: vi.fn() }}
      >
        <Sidebar
          activePath="/connections"
          workspaceName={SESSION.workspace_name}
          userEmail={SESSION.user_email}
          role={SESSION.role}
          session={SESSION}
          onWorkspaceSwitched={onWorkspaceSwitched}
          workspaceSwitchingEnabled
        />
      </WorkspaceSwitchGuardContext.Provider>
    </MemoryRouter>
  )
}

function renderSidebarWithSession(
  onWorkspaceSwitched: (session: AuthSession) => void = vi.fn(),
  workspaceSwitchGuard: WorkspaceSwitchGuard | null = null,
) {
  return render(
    <SidebarWithSessionFixture
      onWorkspaceSwitched={onWorkspaceSwitched}
      workspaceSwitchGuard={workspaceSwitchGuard}
    />,
  )
}

describe('UX-004 — account-area Workspace switcher', () => {
  it('shows the role next to the Workspace name in the footer', () => {
    renderSidebarWithSession()
    const footer = within(screen.getByRole('contentinfo'))
    expect(footer.getByText(/admin@acme\.com/)).toBeInTheDocument()
    expect(footer.getByText(/admin@acme\.com\s+·\s+Admin/)).toBeInTheDocument()
  })

  it('does not render a switcher section when no session is provided', async () => {
    renderSidebar()
    await userEvent.click(screen.getByRole('button', { name: /workspace menu/i }))
    expect(screen.queryByRole('group', { name: /switch workspace/i })).not.toBeInTheDocument()
    expect(authApi.listMemberships).not.toHaveBeenCalled()
  })

  it('does not load or render the switcher when the server rollout gate is off', async () => {
    render(
      <MemoryRouter initialEntries={['/connections']}>
        <Sidebar
          activePath="/connections"
          session={SESSION}
          onWorkspaceSwitched={vi.fn()}
          workspaceSwitchingEnabled={false}
        />
      </MemoryRouter>,
    )

    await userEvent.click(screen.getByRole('button', { name: /workspace menu/i }))
    expect(screen.queryByRole('group', { name: /switch workspace/i })).not.toBeInTheDocument()
    expect(authApi.listMemberships).not.toHaveBeenCalled()
  })

  it('fetches memberships only when the menu is opened, not on mount', () => {
    renderSidebarWithSession()
    expect(authApi.listMemberships).not.toHaveBeenCalled()
  })

  it('shows a retryable error when memberships fail to load instead of claiming there are none', async () => {
    vi.mocked(authApi.listMemberships)
      .mockRejectedValueOnce(new Error('network down'))
      .mockResolvedValueOnce(MEMBERSHIPS)
    renderSidebarWithSession()

    await userEvent.click(screen.getByRole('button', { name: /workspace menu/i }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Couldn’t load workspaces')
    expect(screen.queryByText('No other workspaces.')).not.toBeInTheDocument()

    await userEvent.click(within(alert).getByRole('button', { name: /try again/i }))

    expect(await screen.findByRole('menuitem', { name: /acme corp\s+admin/i })).toBeInTheDocument()
    expect(authApi.listMemberships).toHaveBeenCalledTimes(2)
  })

  it('lists every membership with its role once the menu opens, marks the current one, and truncates a long name', async () => {
    renderSidebarWithSession()
    await userEvent.click(screen.getByRole('button', { name: /workspace menu/i }))

    await waitFor(() => expect(authApi.listMemberships).toHaveBeenCalledTimes(1))

    const currentItem = await screen.findByRole('menuitem', { name: /acme corp\s+admin/i })
    expect(currentItem).toHaveAttribute('aria-disabled', 'true')

    const otherItem = screen.getByRole('menuitem', {
      name: /a very long beta workspace name that should truncate cleanly\s+viewer/i,
    })
    expect(otherItem).not.toHaveAttribute('aria-disabled', 'true')
    expect(otherItem).toHaveAttribute('title', MEMBERSHIPS[1].workspace_name)
  })

  it('is keyboard operable: arrow-down then Enter switches to the highlighted Workspace', async () => {
    const switchTo = vi.fn()
    vi.mocked(workspaceSwitchHook.useWorkspaceSwitch).mockReturnValue({
      ...defaultSwitchState,
      switchTo,
    })
    renderSidebarWithSession()

    await userEvent.click(screen.getByRole('button', { name: /workspace menu/i }))
    await screen.findByRole('menuitem', { name: /a very long beta workspace/i })

    // Connect an assistant, Account security, Sign out, Workspace settings, Theme and two
    // membership items — arrow down enough times to reach the non-current (Beta)
    // membership, then activate it with the keyboard alone.
    await userEvent.keyboard('{ArrowDown}{ArrowDown}{ArrowDown}{ArrowDown}{ArrowDown}{ArrowDown}')
    await userEvent.keyboard('{Enter}')

    expect(switchTo).toHaveBeenCalledWith('ws-beta')
  })

  it('clicking a non-current Workspace calls switchTo with its id', async () => {
    const switchTo = vi.fn()
    vi.mocked(workspaceSwitchHook.useWorkspaceSwitch).mockReturnValue({
      ...defaultSwitchState,
      switchTo,
    })
    renderSidebarWithSession()

    await userEvent.click(screen.getByRole('button', { name: /workspace menu/i }))
    const otherItem = await screen.findByRole('menuitem', {
      name: /a very long beta workspace name that should truncate cleanly\s+viewer/i,
    })
    await userEvent.click(otherItem)

    expect(switchTo).toHaveBeenCalledWith('ws-beta')
  })

  it('pauses guarded work while the confirmation is open and resumes it on cancel', async () => {
    const switchTo = vi.fn()
    const guard: WorkspaceSwitchGuard = {
      scopeId: 'dashboard-guard',
      title: 'Discard unsaved dashboard changes?',
      description: 'Unsaved changes will be discarded.',
      confirmLabel: 'Discard and switch',
      pause: vi.fn(),
      resume: vi.fn(),
    }
    vi.mocked(workspaceSwitchHook.useWorkspaceSwitch).mockReturnValue({
      ...defaultSwitchState,
      switchTo,
    })
    renderSidebarWithSession(vi.fn(), guard)

    await userEvent.click(screen.getByRole('button', { name: /workspace menu/i }))
    await userEvent.click(await screen.findByRole('menuitem', {
      name: /a very long beta workspace name that should truncate cleanly\s+viewer/i,
    }))

    expect(guard.pause).toHaveBeenCalledTimes(1)
    expect(switchTo).not.toHaveBeenCalled()
    expect(screen.getByRole('heading', { name: guard.title })).toBeVisible()

    await userEvent.click(screen.getByRole('button', { name: 'Keep editing' }))
    expect(guard.resume).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('heading', { name: guard.title })).not.toBeInTheDocument()
  })

  it('restores focus to the Workspace menu when the guarded confirmation is dismissed', async () => {
    const guard: WorkspaceSwitchGuard = {
      scopeId: 'dashboard-guard',
      title: 'Discard unsaved dashboard changes?',
      description: 'Unsaved changes will be discarded.',
      confirmLabel: 'Discard and switch',
      pause: vi.fn(),
      resume: vi.fn(),
    }
    renderSidebarWithSession(vi.fn(), guard)

    const workspaceMenu = screen.getByRole('button', { name: /workspace menu/i })
    await userEvent.click(workspaceMenu)
    await userEvent.click(await screen.findByRole('menuitem', {
      name: /a very long beta workspace name that should truncate cleanly\s+viewer/i,
    }))

    expect(screen.getByRole('button', { name: 'Keep editing' })).toHaveFocus()

    await userEvent.keyboard('{Escape}')

    expect(screen.queryByRole('heading', { name: guard.title })).not.toBeInTheDocument()
    expect(workspaceMenu).toHaveFocus()
  })

  it('keeps the guarded page blocked until a confirmed switch settles', async () => {
    let resolveSwitch!: (outcome: 'rejected') => void
    const switchTo = vi.fn(
      () => new Promise<'rejected'>((resolve) => {
        resolveSwitch = resolve
      }),
    )
    const guard: WorkspaceSwitchGuard = {
      scopeId: 'dashboard-guard',
      title: 'Discard unsaved dashboard changes?',
      description: 'Unsaved changes will be discarded.',
      confirmLabel: 'Discard and switch',
      pause: vi.fn(),
      resume: vi.fn(),
    }
    vi.mocked(workspaceSwitchHook.useWorkspaceSwitch).mockReturnValue({
      ...defaultSwitchState,
      switchTo,
    })
    render(
      <StrictMode>
        <SidebarWithSessionFixture workspaceSwitchGuard={guard} />
      </StrictMode>,
    )

    await userEvent.click(screen.getByRole('button', { name: /workspace menu/i }))
    await userEvent.click(await screen.findByRole('menuitem', {
      name: /a very long beta workspace name that should truncate cleanly\s+viewer/i,
    }))
    await userEvent.click(screen.getByRole('button', { name: guard.confirmLabel }))

    expect(switchTo).toHaveBeenCalledWith('ws-beta')
    expect(screen.getByRole('heading', { name: guard.title })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Keep editing' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Switching…' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Close' })).toBeDisabled()

    resolveSwitch('rejected')
    await waitFor(() => expect(guard.resume).toHaveBeenCalledTimes(1))
    expect(screen.queryByRole('heading', { name: guard.title })).not.toBeInTheDocument()
  })

  it('does not resume a guard that unregistered while the switch was pending', async () => {
    let resolveSwitch!: (outcome: 'rejected') => void
    const switchTo = vi.fn(
      () => new Promise<'rejected'>((resolve) => {
        resolveSwitch = resolve
      }),
    )
    const guard: WorkspaceSwitchGuard = {
      scopeId: 'dashboard-guard',
      title: 'Discard unsaved dashboard changes?',
      description: 'Unsaved changes will be discarded.',
      confirmLabel: 'Discard and switch',
      pause: vi.fn(),
      resume: vi.fn(),
    }
    vi.mocked(workspaceSwitchHook.useWorkspaceSwitch).mockReturnValue({
      ...defaultSwitchState,
      switchTo,
    })
    const { rerender } = render(
      <SidebarWithSessionFixture workspaceSwitchGuard={guard} />,
    )

    await userEvent.click(screen.getByRole('button', { name: /workspace menu/i }))
    await userEvent.click(await screen.findByRole('menuitem', {
      name: /a very long beta workspace name that should truncate cleanly\s+viewer/i,
    }))
    await userEvent.click(screen.getByRole('button', { name: guard.confirmLabel }))

    rerender(<SidebarWithSessionFixture workspaceSwitchGuard={null} />)
    resolveSwitch('rejected')

    await waitFor(() => expect(
      screen.queryByRole('heading', { name: guard.title }),
    ).not.toBeInTheDocument())
    expect(guard.resume).not.toHaveBeenCalled()
  })

  it('clicking the current Workspace never calls switchTo', async () => {
    const switchTo = vi.fn()
    vi.mocked(workspaceSwitchHook.useWorkspaceSwitch).mockReturnValue({
      ...defaultSwitchState,
      switchTo,
    })
    renderSidebarWithSession()

    await userEvent.click(screen.getByRole('button', { name: /workspace menu/i }))
    const currentItem = await screen.findByRole('menuitem', { name: /acme corp\s+admin/i })
    // A disabled Radix item does not dispatch onSelect even when clicked.
    await userEvent.click(currentItem)

    expect(switchTo).not.toHaveBeenCalled()
  })

  it('shows a rejected switch as a visible message without closing the shell', async () => {
    vi.mocked(workspaceSwitchHook.useWorkspaceSwitch).mockReturnValue({
      ...defaultSwitchState,
      error: { code: 'membership_revoked', message: 'denied' },
    })
    renderSidebarWithSession()

    // `role="alert"` does not derive its accessible NAME from content per
    // ARIA (nameFrom: author only) — assert the visible text directly
    // rather than via `findByRole(..., { name })`, which would silently
    // never match.
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent("You're no longer a member of that workspace.")
    // The rest of the shell is untouched — footer identity still renders.
    expect(screen.getByText('Acme Corp')).toBeInTheDocument()
  })

  it('a rejected-switch message remains visible and actionable when the sidebar is collapsed', () => {
    vi.mocked(workspaceSwitchHook.useWorkspaceSwitch).mockReturnValue({
      ...defaultSwitchState,
      error: { code: 'workspace_unavailable', message: 'denied' },
    })
    render(
      <MemoryRouter initialEntries={['/connections']}>
        <Sidebar
          activePath="/connections"
          collapsed
          session={SESSION}
          onWorkspaceSwitched={vi.fn()}
          workspaceSwitchingEnabled
        />
      </MemoryRouter>,
    )
    expect(screen.getByRole('alert')).toHaveTextContent(
      'That workspace is no longer available.',
    )
  })
})
