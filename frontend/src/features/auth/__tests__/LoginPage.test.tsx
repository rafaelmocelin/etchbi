import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import { LoginPage } from '@/features/auth/LoginPage'
import { AuthApiError } from '@/features/auth/api'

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
  login: vi.fn(),
  listMemberships: vi.fn(),
  loadSession: vi.fn(),
  logout: vi.fn(),
  switchWorkspace: vi.fn(),
}))

vi.mock('@/features/rollout/api', () => ({
  loadRolloutFlags: vi.fn(),
}))

vi.mock('@/features/setup/api', () => ({
  getSetupStatus: vi.fn(),
}))

import * as authApi from '@/features/auth/api'
import * as rolloutApi from '@/features/rollout/api'
import * as setupApi from '@/features/setup/api'

const ALPHA_SESSION: authApi.AuthSession = {
  user_id: 'user-1',
  workspace_id: 'workspace-1',
  workspace_name: 'Alpha Workspace',
  user_email: 'member@example.com',
  role: 'member',
  capabilities: ['view_dataset', 'chat_dataset'],
  capabilities_version: 'v-alpha',
}

const BETA_SESSION: authApi.AuthSession = {
  ...ALPHA_SESSION,
  workspace_id: 'workspace-2',
  workspace_name: 'Beta Workspace',
  role: 'viewer',
  capabilities: ['view_dataset', 'dashboard_view'],
  capabilities_version: 'v-beta',
}

const MULTI_MEMBERSHIPS: authApi.Membership[] = [
  {
    workspace_id: 'workspace-1',
    workspace_name: 'Alpha Workspace',
    role: 'member',
    is_current: true,
  },
  {
    workspace_id: 'workspace-2',
    workspace_name: 'Beta Workspace',
    role: 'viewer',
    is_current: false,
  },
]

function configureMultiWorkspaceLogin() {
  vi.mocked(authApi.login).mockResolvedValue(ALPHA_SESSION)
  vi.mocked(rolloutApi.loadRolloutFlags).mockResolvedValue({
    destructive_lifecycle: false,
    public_share_resolution: false,
    active_workspace_switching: true,
    new_shell: false,
  })
  vi.mocked(authApi.listMemberships).mockResolvedValue(MULTI_MEMBERSHIPS)
  vi.mocked(authApi.switchWorkspace).mockResolvedValue(BETA_SESSION)
}

function renderPage(
  onLogin = vi.fn(),
  initialEntries: Array<string | { pathname: string; state?: unknown }> = ['/login'],
) {
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <Routes>
        <Route path="/login" element={<LoginPage onLogin={onLogin} />} />
        <Route path="/datasets" element={<div aria-label="Datasets page" />} />
        <Route path="/setup" element={<div aria-label="Setup page stub" />} />
        <Route
          path="/datasets/:datasetId/chat"
          element={<div aria-label="Chat page" />}
        />
      </Routes>
    </MemoryRouter>,
  )
}

describe('LoginPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(rolloutApi.loadRolloutFlags).mockResolvedValue({
      destructive_lifecycle: false,
      public_share_resolution: false,
      active_workspace_switching: false,
      new_shell: false,
    })
    vi.mocked(authApi.listMemberships).mockResolvedValue([])
    vi.mocked(setupApi.getSetupStatus).mockResolvedValue({ needs_setup: false })
  })

  it('sends a fresh install to first-run setup', async () => {
    vi.mocked(setupApi.getSetupStatus).mockResolvedValue({ needs_setup: true })

    renderPage()

    expect(await screen.findByLabelText('Setup page stub')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Sign in' })).not.toBeInTheDocument()
  })

  it('stays on sign-in when setup is already done', async () => {
    vi.mocked(setupApi.getSetupStatus).mockResolvedValue({ needs_setup: false })

    renderPage()

    await waitFor(() => expect(setupApi.getSetupStatus).toHaveBeenCalledTimes(1))
    expect(screen.getByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(screen.queryByLabelText('Setup page stub')).not.toBeInTheDocument()
  })

  it('stays on sign-in without a message when the setup status check fails', async () => {
    vi.mocked(setupApi.getSetupStatus).mockRejectedValue(new Error('offline'))

    renderPage()

    await waitFor(() => expect(setupApi.getSetupStatus).toHaveBeenCalledTimes(1))
    expect(screen.getByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Setup page stub')).not.toBeInTheDocument()
  })

  it('waits for an explicit Workspace choice when the signed-in user has multiple memberships', async () => {
    const onLogin = vi.fn()
    configureMultiWorkspaceLogin()

    renderPage(onLogin)
    await userEvent.type(screen.getByLabelText(/email/i), 'member@example.com')
    await userEvent.type(screen.getByLabelText(/password/i), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }))

    expect(
      await screen.findByRole('heading', { name: /choose a workspace/i }),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /alpha workspace/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /beta workspace/i })).toBeInTheDocument()
    expect(onLogin).not.toHaveBeenCalled()
  })

  it('announces the blocking Workspace choice by moving focus to its heading', async () => {
    configureMultiWorkspaceLogin()
    renderPage()

    await userEvent.type(screen.getByLabelText(/email/i), 'member@example.com')
    await userEvent.type(screen.getByLabelText(/password/i), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }))

    expect(
      await screen.findByRole('heading', { name: /choose a workspace/i }),
    ).toHaveFocus()
  })

  it('switches to the selected Workspace before activating the authenticated app', async () => {
    const onLogin = vi.fn()
    configureMultiWorkspaceLogin()

    renderPage(onLogin)
    await userEvent.type(screen.getByLabelText(/email/i), 'member@example.com')
    await userEvent.type(screen.getByLabelText(/password/i), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }))
    await userEvent.click(
      await screen.findByRole('button', { name: /beta workspace/i }),
    )

    expect(authApi.switchWorkspace).toHaveBeenCalledWith('workspace-2')
    expect(onLogin).toHaveBeenCalledWith(BETA_SESSION, '/datasets')
    expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()
  })

  it('revalidates the row labelled current before activating it', async () => {
    const onLogin = vi.fn()
    configureMultiWorkspaceLogin()
    vi.mocked(authApi.switchWorkspace).mockResolvedValue(ALPHA_SESSION)
    renderPage(onLogin)

    await userEvent.type(screen.getByLabelText(/email/i), 'member@example.com')
    await userEvent.type(screen.getByLabelText(/password/i), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }))
    await userEvent.click(
      await screen.findByRole('button', { name: /alpha workspace/i }),
    )

    expect(authApi.switchWorkspace).toHaveBeenCalledWith('workspace-1')
    expect(onLogin).toHaveBeenCalledWith(ALPHA_SESSION, '/datasets')
  })

  it('falls back before mounting a protected destination the selected Workspace cannot use', async () => {
    const onLogin = vi.fn()
    configureMultiWorkspaceLogin()
    renderPage(onLogin, [
      { pathname: '/login', state: { redirectTo: '/datasets/dataset-1/chat#semantic' } },
    ])

    await userEvent.type(screen.getByLabelText(/email/i), 'member@example.com')
    await userEvent.type(screen.getByLabelText(/password/i), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }))
    await userEvent.click(
      await screen.findByRole('button', { name: /beta workspace/i }),
    )

    expect(onLogin).toHaveBeenCalledWith(BETA_SESSION, '/datasets')
    expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()
    expect(screen.queryByLabelText('Chat page')).not.toBeInTheDocument()
  })

  it('keeps the authenticated session pending and retries a failed membership load', async () => {
    const onLogin = vi.fn()
    configureMultiWorkspaceLogin()
    vi.mocked(authApi.listMemberships)
      .mockRejectedValueOnce(new TypeError('network down'))
      .mockResolvedValueOnce(MULTI_MEMBERSHIPS)
    renderPage(onLogin)

    await userEvent.type(screen.getByLabelText(/email/i), 'member@example.com')
    await userEvent.type(screen.getByLabelText(/password/i), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }))

    expect(
      await screen.findByRole('alert'),
    ).toHaveTextContent(/signed in.*couldn't load your workspaces/i)
    expect(onLogin).not.toHaveBeenCalled()

    await userEvent.click(screen.getByRole('button', { name: /retry/i }))

    expect(
      await screen.findByRole('heading', { name: /choose a workspace/i }),
    ).toBeInTheDocument()
    expect(authApi.listMemberships).toHaveBeenCalledTimes(2)
  })

  it('revalidates a sole current membership instead of activating a stale Login session', async () => {
    const onLogin = vi.fn()
    configureMultiWorkspaceLogin()
    vi.mocked(authApi.listMemberships)
      .mockRejectedValueOnce(new TypeError('network down'))
      .mockResolvedValueOnce([{ ...MULTI_MEMBERSHIPS[1], is_current: true }])
    renderPage(onLogin)

    await userEvent.type(screen.getByLabelText(/email/i), 'member@example.com')
    await userEvent.type(screen.getByLabelText(/password/i), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }))
    await userEvent.click(await screen.findByRole('button', { name: /retry/i }))

    expect(authApi.switchWorkspace).toHaveBeenCalledWith('workspace-2')
    expect(onLogin).toHaveBeenCalledWith(BETA_SESSION, '/datasets')
  })

  it('keeps the Workspace choices usable when the selected membership is rejected', async () => {
    const onLogin = vi.fn()
    configureMultiWorkspaceLogin()
    vi.mocked(authApi.switchWorkspace).mockRejectedValue(
      new AuthApiError(
        'membership_revoked',
        "You're no longer a member of that workspace.",
        403,
      ),
    )
    renderPage(onLogin)

    await userEvent.type(screen.getByLabelText(/email/i), 'member@example.com')
    await userEvent.type(screen.getByLabelText(/password/i), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }))
    await userEvent.click(
      await screen.findByRole('button', { name: /beta workspace/i }),
    )

    expect(await screen.findByRole('alert')).toHaveTextContent(
      /no longer a member of that workspace/i,
    )
    expect(screen.getByRole('button', { name: /alpha workspace/i })).toBeEnabled()
    expect(screen.getByRole('button', { name: /beta workspace/i })).toBeEnabled()
    expect(onLogin).not.toHaveBeenCalled()
  })

  it('resynchronizes when the selected Workspace rotated the cookie but its response body was unreadable', async () => {
    const onLogin = vi.fn()
    configureMultiWorkspaceLogin()
    vi.mocked(authApi.switchWorkspace).mockRejectedValue(
      new authApi.AuthResponseUnreadableError(200, new SyntaxError('empty body')),
    )
    vi.mocked(authApi.loadSession).mockResolvedValue(BETA_SESSION)
    renderPage(onLogin)

    await userEvent.type(screen.getByLabelText(/email/i), 'member@example.com')
    await userEvent.type(screen.getByLabelText(/password/i), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }))
    await userEvent.click(
      await screen.findByRole('button', { name: /beta workspace/i }),
    )

    expect(authApi.loadSession).toHaveBeenCalledTimes(1)
    expect(onLogin).toHaveBeenCalledWith(BETA_SESSION, '/datasets')
    expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()
  })

  it('resynchronizes when login succeeded but its response body was unreadable', async () => {
    const onLogin = vi.fn()
    vi.mocked(authApi.login).mockRejectedValue(
      new authApi.AuthResponseUnreadableError(200, new SyntaxError('empty body')),
    )
    vi.mocked(authApi.loadSession).mockResolvedValue(ALPHA_SESSION)
    renderPage(onLogin)

    await userEvent.type(screen.getByLabelText(/email/i), 'member@example.com')
    await userEvent.type(screen.getByLabelText(/password/i), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }))

    expect(authApi.loadSession).toHaveBeenCalledTimes(1)
    expect(onLogin).toHaveBeenCalledWith(ALPHA_SESSION, '/datasets')
    expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()
  })

  it('submits credentials and navigates to /datasets on success', async () => {
    const onLogin = vi.fn()
    vi.mocked(authApi.login).mockResolvedValue({
      user_id: 'user-1',
      workspace_id: 'workspace-1',
      workspace_name: 'Acme Corp',
      user_email: 'member@example.com',
      role: 'member',
      capabilities: ['view_dataset', 'chat_dataset'],
      capabilities_version: 'v-member',
    })
    renderPage(onLogin)

    await userEvent.type(screen.getByLabelText(/email/i), 'member@example.com')
    await userEvent.type(screen.getByLabelText(/password/i), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }))

    await waitFor(() =>
      expect(authApi.login).toHaveBeenCalledWith('member@example.com', 'correct-password'),
    )
    expect(onLogin).toHaveBeenCalledWith(
      {
        user_id: 'user-1',
        workspace_id: 'workspace-1',
        workspace_name: 'Acme Corp',
        user_email: 'member@example.com',
        role: 'member',
        capabilities: ['view_dataset', 'chat_dataset'],
        capabilities_version: 'v-member',
      },
      '/datasets',
    )
    expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()
  })

  // UX-016 item 6: after a revoked-session recovery, /login can carry the
  // sanitized path the user was on so they land back there post-login,
  // rather than always defaulting to /datasets.
  it('navigates to a sanitized redirectTo carried in router state on success', async () => {
    vi.mocked(authApi.login).mockResolvedValue({
      user_id: 'user-1',
      workspace_id: 'workspace-1',
      workspace_name: 'Acme Corp',
      user_email: 'member@example.com',
      role: 'member',
      capabilities: ['view_dataset', 'chat_dataset'],
      capabilities_version: 'v-member',
    })
    renderPage(vi.fn(), [
      { pathname: '/login', state: { redirectTo: '/datasets/abc/chat' } },
    ])

    await userEvent.type(screen.getByLabelText(/email/i), 'member@example.com')
    await userEvent.type(screen.getByLabelText(/password/i), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }))

    expect(await screen.findByLabelText('Chat page')).toBeInTheDocument()
  })

  it('falls back to /datasets when redirectTo is an absolute URL (open-redirect guard)', async () => {
    vi.mocked(authApi.login).mockResolvedValue({
      user_id: 'user-1',
      workspace_id: 'workspace-1',
      workspace_name: 'Acme Corp',
      user_email: 'member@example.com',
      role: 'member',
      capabilities: ['view_dataset', 'chat_dataset'],
      capabilities_version: 'v-member',
    })
    renderPage(vi.fn(), [
      { pathname: '/login', state: { redirectTo: 'https://evil.example.com/phish' } },
    ])

    await userEvent.type(screen.getByLabelText(/email/i), 'member@example.com')
    await userEvent.type(screen.getByLabelText(/password/i), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }))

    expect(await screen.findByLabelText('Datasets page')).toBeInTheDocument()
  })

  it('shows the backend error message when sign-in fails', async () => {
    vi.mocked(authApi.login).mockRejectedValue(
      new AuthApiError('invalid_credentials', 'Invalid email or password', 401),
    )
    renderPage()

    await userEvent.type(screen.getByLabelText(/email/i), 'member@example.com')
    await userEvent.type(screen.getByLabelText(/password/i), 'wrong-password')
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }))

    expect(await screen.findByText('Invalid email or password')).toBeInTheDocument()
  })
})
