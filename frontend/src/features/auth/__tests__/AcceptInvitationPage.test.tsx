import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, MemoryRouter, Route, RouterProvider, Routes } from 'react-router-dom'

import { AcceptInvitationPage } from '@/features/auth/AcceptInvitationPage'
import { AuthApiError, AuthResponseUnreadableError, type AuthSession } from '@/features/auth/api'

const navigate = vi.fn()

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return {
    ...actual,
    useNavigate: () => navigate,
  }
})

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
  loadSession: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
  switchWorkspace: vi.fn(),
}))

import * as authApi from '@/features/auth/api'

const MEMBER_SESSION: AuthSession = {
  user_id: 'user-1',
  workspace_id: 'workspace-1',
  workspace_name: 'Current Co',
  user_email: 'invitee@example.com',
  role: 'member',
  capabilities: [],
  capabilities_version: 'v1',
}

function renderPage(
  {
    session = null,
    onLogin = vi.fn(),
    onWorkspaceActivated = vi.fn(),
    onSignOut = vi.fn(),
  }: {
    session?: AuthSession | null
    onLogin?: (session: AuthSession) => void
    onWorkspaceActivated?: (session: AuthSession) => void
    onSignOut?: () => void | Promise<void>
  } = {},
  initialEntry = '/accept-invite?token=abc123',
) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route
          path="/accept-invite"
          element={
            <AcceptInvitationPage
              session={session}
              onLogin={onLogin}
              onWorkspaceActivated={onWorkspaceActivated}
              onSignOut={onSignOut}
            />
          }
        />
        <Route path="/datasets" element={<div aria-label="Datasets page" />} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.resetAllMocks()
  navigate.mockReset()
})

describe('AcceptInvitationPage — signed out', () => {
  it('loads the invitation and creates an account on success', async () => {
    const onLogin = vi.fn()
    vi.mocked(authApi.getInvitation).mockResolvedValue({
      workspace_id: 'workspace-1',
      workspace_name: 'Acme Corp',
      email: 'invitee@example.com',
      role: 'member',
      expires_at: '2026-06-03T10:00:00Z',
      account_exists: false,
    })
    vi.mocked(authApi.acceptInvitation).mockResolvedValue({
      user_id: 'user-1',
      workspace_id: 'workspace-1',
      workspace_name: 'Acme Corp',
      user_email: 'invitee@example.com',
      role: 'member',
      capabilities: ['view_dataset', 'chat_dataset'],
      capabilities_version: 'v-member',
    })

    renderPage({ onLogin })

    expect(await screen.findByDisplayValue('invitee@example.com')).toBeInTheDocument()
    expect(screen.getByText(/invitation expires/i)).toHaveAttribute(
      'datetime',
      '2026-06-03T10:00:00Z',
    )
    await userEvent.type(screen.getByLabelText(/display name/i), 'Invited User')
    await userEvent.type(screen.getByLabelText(/^password$/i), 'correct-password')
    await userEvent.click(
      screen.getByRole('button', { name: /create account and join workspace/i }),
    )

    await waitFor(() => {
      expect(authApi.getInvitation).toHaveBeenCalledWith('abc123')
      expect(authApi.acceptInvitation).toHaveBeenCalledWith('abc123', {
        displayName: 'Invited User',
        password: 'correct-password',
      })
    })
    expect(onLogin).toHaveBeenCalledWith({
      user_id: 'user-1',
      workspace_id: 'workspace-1',
      workspace_name: 'Acme Corp',
      user_email: 'invitee@example.com',
      role: 'member',
      capabilities: ['view_dataset', 'chat_dataset'],
      capabilities_version: 'v-member',
    })
    // UX-004 item 2: the token is not retained in back navigation.
    expect(navigate).toHaveBeenCalledWith('/datasets', { replace: true })
  })

  it('loads the invitation and signs an existing account into the invited workspace', async () => {
    const onLogin = vi.fn()
    vi.mocked(authApi.getInvitation).mockResolvedValue({
      workspace_id: 'workspace-2',
      workspace_name: 'Acme Corp',
      email: 'member@example.com',
      role: 'viewer',
      expires_at: '2026-06-03T10:00:00Z',
      account_exists: true,
    })
    vi.mocked(authApi.acceptInvitation).mockResolvedValue({
      user_id: 'user-1',
      workspace_id: 'workspace-1',
      workspace_name: 'Acme Corp',
      user_email: 'member@example.com',
      role: 'viewer',
      capabilities: ['view_dataset', 'dashboard_view'],
      capabilities_version: 'v-viewer',
    })

    renderPage({ onLogin })

    expect(await screen.findByDisplayValue('member@example.com')).toBeInTheDocument()
    expect(screen.queryByLabelText(/display name/i)).not.toBeInTheDocument()
    await userEvent.type(screen.getByLabelText(/^password$/i), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: /sign in and join workspace/i }))

    await waitFor(() => {
      expect(authApi.acceptInvitation).toHaveBeenCalledWith('abc123', {
        existingAccount: true,
        password: 'correct-password',
      })
    })
    expect(onLogin).toHaveBeenCalledWith({
      user_id: 'user-1',
      workspace_id: 'workspace-1',
      workspace_name: 'Acme Corp',
      user_email: 'member@example.com',
      role: 'viewer',
      capabilities: ['view_dataset', 'dashboard_view'],
      capabilities_version: 'v-viewer',
    })
  })

  it('recovers a successful signed-out accept whose response body was unreadable', async () => {
    const onLogin = vi.fn()
    vi.mocked(authApi.getInvitation).mockResolvedValue({
      workspace_id: 'workspace-2',
      workspace_name: 'Acme Corp',
      email: 'member@example.com',
      role: 'viewer',
      expires_at: '2026-06-03T10:00:00Z',
      account_exists: true,
    })
    vi.mocked(authApi.acceptInvitation).mockRejectedValue(
      new AuthResponseUnreadableError(200, new SyntaxError('empty body')),
    )
    vi.mocked(authApi.loadSession).mockResolvedValue({
      ...MEMBER_SESSION,
      workspace_id: 'workspace-2',
      workspace_name: 'Acme Corp',
      role: 'viewer',
    })

    renderPage({ onLogin })

    expect(await screen.findByDisplayValue('member@example.com')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText(/^password$/i), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: /sign in and join workspace/i }))

    await waitFor(() => expect(authApi.loadSession).toHaveBeenCalledTimes(1))
    expect(onLogin).toHaveBeenCalledWith(expect.objectContaining({ workspace_id: 'workspace-2' }))
    expect(navigate).toHaveBeenCalledWith('/datasets', { replace: true })
    expect(
      screen.queryByText('Unable to accept this invitation right now.'),
    ).not.toBeInTheDocument()
  })

  it('maps the invitation load failure to code-driven copy, never raw backend text', async () => {
    vi.mocked(authApi.getInvitation).mockRejectedValue(
      new AuthApiError('InvalidInvitationToken', 'some backend-specific wire text', 404),
    )

    renderPage()

    expect(await screen.findByText('This invitation link is not valid.')).toBeInTheDocument()
    expect(screen.queryByText('some backend-specific wire text')).not.toBeInTheDocument()
    expect(screen.queryByLabelText(/display name/i)).not.toBeInTheDocument()
    expect(screen.getByText('Ask a Workspace admin for a new invitation.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Go to sign in' }))
    expect(navigate).toHaveBeenCalledWith('/login', { replace: true })
  })

  it('maps InvitationExpired/InvitationRevoked/InvitationAlreadyAccepted to their own copy', async () => {
    vi.mocked(authApi.getInvitation).mockRejectedValueOnce(
      new AuthApiError('InvitationExpired', 'x', 410),
    )
    const { unmount } = renderPage()
    expect(await screen.findByText('This invitation has expired.')).toBeInTheDocument()
    unmount()

    vi.mocked(authApi.getInvitation).mockRejectedValueOnce(
      new AuthApiError('InvitationRevoked', 'x', 409),
    )
    const second = renderPage()
    expect(await screen.findByText('This invitation has been revoked.')).toBeInTheDocument()
    second.unmount()

    vi.mocked(authApi.getInvitation).mockRejectedValueOnce(
      new AuthApiError('InvitationAlreadyAccepted', 'x', 409),
    )
    renderPage()
    expect(
      await screen.findByText('This invitation has already been accepted.'),
    ).toBeInTheDocument()
  })

  it('shows the backend error message when existing-account acceptance rejects the password', async () => {
    vi.mocked(authApi.getInvitation).mockResolvedValue({
      workspace_id: 'workspace-1',
      workspace_name: 'Acme Corp',
      email: 'member@example.com',
      role: 'member',
      expires_at: '2026-06-03T10:00:00Z',
      account_exists: true,
    })
    vi.mocked(authApi.acceptInvitation).mockRejectedValue(
      new AuthApiError('AUTH_API_ERROR', 'Invalid email or password', 401),
    )

    renderPage()

    expect(await screen.findByDisplayValue('member@example.com')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText(/^password$/i), 'wrong-password')
    await userEvent.click(screen.getByRole('button', { name: /sign in and join workspace/i }))

    expect(await screen.findByText('Invalid email or password')).toBeInTheDocument()
  })

  it('maps a terminal accept failure to stable recovery copy and removes the token on exit', async () => {
    vi.mocked(authApi.getInvitation).mockResolvedValue({
      workspace_id: 'workspace-1',
      workspace_name: 'Acme Corp',
      email: 'member@example.com',
      role: 'member',
      expires_at: '2026-06-03T10:00:00Z',
      account_exists: true,
    })
    vi.mocked(authApi.acceptInvitation).mockRejectedValue(
      new AuthApiError('InvitationExpired', 'wire detail that must not render', 410),
    )

    renderPage()

    expect(await screen.findByDisplayValue('member@example.com')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText(/^password$/i), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: /sign in and join workspace/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent('This invitation has expired.')
    expect(screen.queryByText('wire detail that must not render')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Go to sign in' }))
    expect(navigate).toHaveBeenCalledWith('/login', { replace: true })
  })

  it('shows an invalid-link message when the token is missing', async () => {
    renderPage({}, '/accept-invite')

    expect(await screen.findByText('This invitation link is not valid.')).toBeInTheDocument()
    expect(screen.getByText('Ask a Workspace admin for a new invitation.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Go to sign in' }))
    expect(navigate).toHaveBeenCalledWith('/login', { replace: true })
    expect(authApi.getInvitation).not.toHaveBeenCalled()
  })

  it('clears the prior invitation and credentials when the mounted route changes token', async () => {
    vi.mocked(authApi.getInvitation)
      .mockResolvedValueOnce({
        workspace_id: 'workspace-1',
        workspace_name: 'First Corp',
        email: 'first@example.com',
        role: 'member',
        expires_at: '2099-01-01T00:00:00Z',
        account_exists: false,
      })
      .mockResolvedValueOnce({
        workspace_id: 'workspace-2',
        workspace_name: 'Second Corp',
        email: 'second@example.com',
        role: 'viewer',
        expires_at: '2099-02-01T00:00:00Z',
        account_exists: false,
      })
    const router = createMemoryRouter(
      [
        {
          path: '/accept-invite',
          element: (
            <AcceptInvitationPage
              session={null}
              onLogin={vi.fn()}
              onWorkspaceActivated={vi.fn()}
              onSignOut={vi.fn()}
            />
          ),
        },
      ],
      { initialEntries: ['/accept-invite?token=first'] },
    )
    render(<RouterProvider router={router} />)

    expect(await screen.findByDisplayValue('first@example.com')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Display name'), 'First Invitee')
    await userEvent.type(screen.getByLabelText('Password'), 'first-secret')

    await act(async () => {
      await router.navigate('/accept-invite?token=second')
    })

    expect(await screen.findByDisplayValue('second@example.com')).toBeInTheDocument()
    expect(screen.queryByDisplayValue('first@example.com')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Display name')).toHaveValue('')
    expect(screen.getByLabelText('Password')).toHaveValue('')
  })
})

describe('AcceptInvitationPage — signed in (UX-004)', () => {
  beforeEach(() => {
    vi.mocked(authApi.getInvitation).mockResolvedValue({
      workspace_id: 'workspace-2',
      workspace_name: 'Acme Corp',
      email: 'invitee@example.com',
      role: 'member',
      expires_at: '2026-06-03T10:00:00Z',
      account_exists: true,
    })
  })

  it('renders while authenticated instead of redirecting away — the blanket redirect is gone', async () => {
    renderPage({ session: MEMBER_SESSION })
    expect(await screen.findByLabelText('Accept invitation page')).toBeInTheDocument()
    expect(screen.queryByLabelText('Datasets page')).not.toBeInTheDocument()
  })

  it('a matching signed-in account can accept without re-entering credentials, and history is replaced', async () => {
    const onLogin = vi.fn()
    const onWorkspaceActivated = vi.fn()
    vi.mocked(authApi.acceptInvitationAuthenticated).mockResolvedValue({
      ...MEMBER_SESSION,
      workspace_id: 'workspace-2',
      workspace_name: 'Acme Corp',
      role: 'member',
    })

    renderPage({ session: MEMBER_SESSION, onLogin, onWorkspaceActivated })

    const joinButton = await screen.findByRole('button', { name: /join acme corp/i })
    // No password/display-name fields at all on the signed-in path.
    expect(screen.queryByLabelText(/password/i)).not.toBeInTheDocument()
    await userEvent.click(joinButton)

    await waitFor(() => {
      expect(authApi.acceptInvitationAuthenticated).toHaveBeenCalledWith('abc123')
    })
    expect(onWorkspaceActivated).toHaveBeenCalledWith(
      expect.objectContaining({ workspace_id: 'workspace-2' }),
    )
    expect(onLogin).not.toHaveBeenCalled()
    expect(navigate).toHaveBeenCalledWith('/datasets', { replace: true })
  })

  it('a mismatched signed-in account sees a named recovery state, never a raw error string', async () => {
    renderPage({
      session: { ...MEMBER_SESSION, user_email: 'someone-else@example.com' },
    })

    expect(
      await screen.findByText(
        /signed in as someone-else@example\.com.*invitation is for invitee@example\.com/i,
      ),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: /sign out and use invited account/i }),
    ).toBeInTheDocument()
    expect(authApi.acceptInvitationAuthenticated).not.toHaveBeenCalled()
  })

  it('mismatched account: signing out hands control back to the signed-out form for the same token', async () => {
    const onSignOut = vi.fn().mockResolvedValue(undefined)
    const { rerender } = render(
      <MemoryRouter initialEntries={['/accept-invite?token=abc123']}>
        <Routes>
          <Route
            path="/accept-invite"
            element={
              <AcceptInvitationPage
                session={{ ...MEMBER_SESSION, user_email: 'someone-else@example.com' }}
                onLogin={vi.fn()}
                onWorkspaceActivated={vi.fn()}
                onSignOut={onSignOut}
              />
            }
          />
        </Routes>
      </MemoryRouter>,
    )

    await userEvent.click(
      await screen.findByRole('button', { name: /sign out and use invited account/i }),
    )
    expect(onSignOut).toHaveBeenCalledTimes(1)

    // Simulate the parent re-rendering with `session=null` after sign-out —
    // the SAME token stays in the URL, and the signed-out form appears.
    rerender(
      <MemoryRouter initialEntries={['/accept-invite?token=abc123']}>
        <Routes>
          <Route
            path="/accept-invite"
            element={
              <AcceptInvitationPage
                session={null}
                onLogin={vi.fn()}
                onWorkspaceActivated={vi.fn()}
                onSignOut={onSignOut}
              />
            }
          />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByDisplayValue('invitee@example.com')).toBeInTheDocument()
  })

  it('already-member recovery switches to the invited Workspace before opening Datasets', async () => {
    const onWorkspaceActivated = vi.fn()
    vi.mocked(authApi.acceptInvitationAuthenticated).mockRejectedValue(
      new AuthApiError(
        'InvitationAlreadyMember',
        'This account already belongs to this Workspace.',
        409,
      ),
    )
    vi.mocked(authApi.switchWorkspace).mockResolvedValue({
      ...MEMBER_SESSION,
      workspace_id: 'workspace-2',
      workspace_name: 'Acme Corp',
    })

    renderPage({ session: MEMBER_SESSION, onWorkspaceActivated })

    const joinButton = await screen.findByRole('button', { name: /join acme corp/i })
    await userEvent.click(joinButton)

    expect(await screen.findByText(/already a member of acme corp/i)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /switch to acme corp/i }))

    expect(authApi.switchWorkspace).toHaveBeenCalledWith('workspace-2')
    expect(onWorkspaceActivated).toHaveBeenCalledWith(
      expect.objectContaining({ workspace_id: 'workspace-2' }),
    )
    expect(navigate).toHaveBeenCalledWith('/datasets', { replace: true })
  })

  it('recovers a successful accept whose response body was unreadable from the live session', async () => {
    const onWorkspaceActivated = vi.fn()
    vi.mocked(authApi.acceptInvitationAuthenticated).mockRejectedValue(
      new AuthResponseUnreadableError(200, new SyntaxError('empty body')),
    )
    vi.mocked(authApi.loadSession).mockResolvedValue({
      ...MEMBER_SESSION,
      workspace_id: 'workspace-2',
      workspace_name: 'Acme Corp',
    })

    renderPage({ session: MEMBER_SESSION, onWorkspaceActivated })
    await userEvent.click(await screen.findByRole('button', { name: /join acme corp/i }))

    await waitFor(() => expect(authApi.loadSession).toHaveBeenCalledTimes(1))
    expect(onWorkspaceActivated).toHaveBeenCalledWith(
      expect.objectContaining({ workspace_id: 'workspace-2' }),
    )
    expect(navigate).toHaveBeenCalledWith('/datasets', { replace: true })
    expect(screen.queryByRole('button', { name: /try again/i })).not.toBeInTheDocument()
  })

  it('maps InvitationEmailMismatch to account-switch recovery', async () => {
    vi.mocked(authApi.acceptInvitationAuthenticated).mockRejectedValue(
      new AuthApiError('InvitationEmailMismatch', 'wire detail', 403),
    )

    renderPage({ session: MEMBER_SESSION })
    await userEvent.click(await screen.findByRole('button', { name: /join acme corp/i }))

    expect(
      await screen.findByRole('button', { name: /sign out and use invited account/i }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /try again/i })).not.toBeInTheDocument()
  })

  it('an invitation that became invalid between load and accept (e.g. expired) shows the shared invitation-error copy', async () => {
    vi.mocked(authApi.acceptInvitationAuthenticated).mockRejectedValue(
      new AuthApiError('InvitationExpired', 'Invitation has expired.', 410),
    )

    renderPage({ session: MEMBER_SESSION })

    const joinButton = await screen.findByRole('button', { name: /join acme corp/i })
    await userEvent.click(joinButton)

    expect(await screen.findByText('This invitation has expired.')).toBeInTheDocument()
    expect(screen.getByText('Ask a Workspace admin for a new invitation.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Return to datasets' }))
    expect(navigate).toHaveBeenCalledWith('/datasets', { replace: true })
  })

  it('an unrecognized failure offers a retry rather than a dead end', async () => {
    vi.mocked(authApi.acceptInvitationAuthenticated).mockRejectedValueOnce(
      new Error('network down'),
    )
    vi.mocked(authApi.acceptInvitationAuthenticated).mockResolvedValueOnce({
      ...MEMBER_SESSION,
    })

    renderPage({ session: MEMBER_SESSION })

    const joinButton = await screen.findByRole('button', { name: /join acme corp/i })
    await userEvent.click(joinButton)

    const retryButton = await screen.findByRole('button', { name: /try again/i })
    await userEvent.click(retryButton)

    await waitFor(() => {
      expect(authApi.acceptInvitationAuthenticated).toHaveBeenCalledTimes(2)
    })
    expect(navigate).toHaveBeenCalledWith('/datasets', { replace: true })
  })

  it('clears a terminal accept outcome when the mounted route changes token', async () => {
    vi.mocked(authApi.getInvitation)
      .mockResolvedValueOnce({
        workspace_id: 'workspace-2',
        workspace_name: 'First Corp',
        email: 'invitee@example.com',
        role: 'member',
        expires_at: '2099-01-01T00:00:00Z',
        account_exists: true,
      })
      .mockResolvedValueOnce({
        workspace_id: 'workspace-3',
        workspace_name: 'Second Corp',
        email: 'invitee@example.com',
        role: 'viewer',
        expires_at: '2099-02-01T00:00:00Z',
        account_exists: true,
      })
    vi.mocked(authApi.acceptInvitationAuthenticated).mockRejectedValue(
      new AuthApiError('InvitationExpired', 'Invitation has expired.', 410),
    )
    const router = createMemoryRouter(
      [
        {
          path: '/accept-invite',
          element: (
            <AcceptInvitationPage
              session={MEMBER_SESSION}
              onLogin={vi.fn()}
              onWorkspaceActivated={vi.fn()}
              onSignOut={vi.fn()}
            />
          ),
        },
      ],
      { initialEntries: ['/accept-invite?token=first'] },
    )
    render(<RouterProvider router={router} />)

    await userEvent.click(await screen.findByRole('button', { name: 'Join First Corp' }))
    expect(await screen.findByText('This invitation has expired.')).toBeInTheDocument()

    await act(async () => {
      await router.navigate('/accept-invite?token=second')
    })

    expect(await screen.findByRole('button', { name: 'Join Second Corp' })).toBeInTheDocument()
    expect(screen.queryByText('This invitation has expired.')).not.toBeInTheDocument()
  })

  it('keeps the next token blocked and ignores a late failure from the prior token', async () => {
    let rejectFirstAcceptance: (reason: unknown) => void = () => undefined
    vi.mocked(authApi.getInvitation)
      .mockResolvedValueOnce({
        workspace_id: 'workspace-2',
        workspace_name: 'First Corp',
        email: 'invitee@example.com',
        role: 'member',
        expires_at: '2099-01-01T00:00:00Z',
        account_exists: true,
      })
      .mockResolvedValueOnce({
        workspace_id: 'workspace-3',
        workspace_name: 'Second Corp',
        email: 'invitee@example.com',
        role: 'viewer',
        expires_at: '2099-02-01T00:00:00Z',
        account_exists: true,
      })
    vi.mocked(authApi.acceptInvitationAuthenticated).mockImplementationOnce(
      () =>
        new Promise((_, reject) => {
          rejectFirstAcceptance = reject
        }),
    )
    const router = createMemoryRouter(
      [
        {
          path: '/accept-invite',
          element: (
            <AcceptInvitationPage
              session={MEMBER_SESSION}
              onLogin={vi.fn()}
              onWorkspaceActivated={vi.fn()}
              onSignOut={vi.fn()}
            />
          ),
        },
      ],
      { initialEntries: ['/accept-invite?token=first'] },
    )
    render(<RouterProvider router={router} />)

    await userEvent.click(await screen.findByRole('button', { name: 'Join First Corp' }))
    await act(async () => {
      await router.navigate('/accept-invite?token=second')
    })

    const secondJoin = await screen.findByRole('button', { name: 'Join Second Corp' })
    expect(secondJoin).toBeDisabled()

    await act(async () => {
      rejectFirstAcceptance(new AuthApiError('InvitationExpired', 'First expired', 410))
      await Promise.resolve()
    })

    await waitFor(() => expect(secondJoin).toBeEnabled())
    expect(screen.queryByText('This invitation has expired.')).not.toBeInTheDocument()
  })

  it('serializes a late successful acceptance and activates its authoritative session', async () => {
    let resolveFirstAcceptance: (session: AuthSession) => void = () => undefined
    const onWorkspaceActivated = vi.fn()
    vi.mocked(authApi.getInvitation)
      .mockResolvedValueOnce({
        workspace_id: 'workspace-2',
        workspace_name: 'First Corp',
        email: 'invitee@example.com',
        role: 'member',
        expires_at: '2099-01-01T00:00:00Z',
        account_exists: true,
      })
      .mockResolvedValueOnce({
        workspace_id: 'workspace-3',
        workspace_name: 'Second Corp',
        email: 'invitee@example.com',
        role: 'viewer',
        expires_at: '2099-02-01T00:00:00Z',
        account_exists: true,
      })
    vi.mocked(authApi.acceptInvitationAuthenticated).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveFirstAcceptance = resolve
        }),
    )
    const router = createMemoryRouter(
      [
        {
          path: '/accept-invite',
          element: (
            <AcceptInvitationPage
              session={MEMBER_SESSION}
              onLogin={vi.fn()}
              onWorkspaceActivated={onWorkspaceActivated}
              onSignOut={vi.fn()}
            />
          ),
        },
      ],
      { initialEntries: ['/accept-invite?token=first'] },
    )
    render(<RouterProvider router={router} />)

    await userEvent.click(await screen.findByRole('button', { name: 'Join First Corp' }))
    await act(async () => {
      await router.navigate('/accept-invite?token=second')
    })

    expect(await screen.findByRole('button', { name: 'Join Second Corp' })).toBeDisabled()
    const acceptedSession = {
      ...MEMBER_SESSION,
      workspace_id: 'workspace-2',
      workspace_name: 'First Corp',
    }
    await act(async () => {
      resolveFirstAcceptance(acceptedSession)
      await Promise.resolve()
    })

    expect(onWorkspaceActivated).toHaveBeenCalledWith(acceptedSession)
    expect(navigate).toHaveBeenCalledWith('/datasets', { replace: true })
    expect(authApi.acceptInvitationAuthenticated).toHaveBeenCalledTimes(1)
  })
})

describe('AcceptInvitationPage — password rule', () => {
  const INVITATION = {
    workspace_id: 'workspace-1',
    workspace_name: 'Acme Corp',
    email: 'invitee@example.com',
    role: 'member',
    expires_at: '2026-06-03T10:00:00Z',
    account_exists: false,
  }

  it('states the rule before entry and blocks 11 code points without sending', async () => {
    vi.mocked(authApi.getInvitation).mockResolvedValue(INVITATION)
    renderPage()

    const password = await screen.findByLabelText('Password')
    expect(password).toHaveAccessibleDescription('At least 12 characters.')

    await userEvent.type(screen.getByLabelText('Display name'), 'Invited User')
    await userEvent.type(password, '🔑'.repeat(11))
    await userEvent.click(screen.getByRole('button', { name: /create account/i }))

    expect(password).toHaveAttribute('aria-invalid', 'true')
    expect(password).toHaveFocus()
    expect(password).toHaveAccessibleDescription(
      'Use at least 12 characters for the password.',
    )
    expect(password).toHaveValue('🔑'.repeat(11))
    expect(screen.getByLabelText('Display name')).toHaveValue('Invited User')
    expect(authApi.acceptInvitation).not.toHaveBeenCalled()

    await userEvent.type(password, '🔑')
    expect(password).not.toHaveAttribute('aria-invalid')
  })

  it('sends a new password of exactly 12 code points with its spaces', async () => {
    vi.mocked(authApi.getInvitation).mockResolvedValue(INVITATION)
    vi.mocked(authApi.acceptInvitation).mockResolvedValue(MEMBER_SESSION)
    renderPage()

    await userEvent.type(await screen.findByLabelText('Display name'), 'Invited User')
    await userEvent.type(screen.getByLabelText('Password'), '  abcdefg🔑  ')
    await userEvent.click(screen.getByRole('button', { name: /create account/i }))

    expect(authApi.acceptInvitation).toHaveBeenCalledWith('abc123', {
      displayName: 'Invited User',
      password: '  abcdefg🔑  ',
    })
  })

  it('does not hold an existing account to the rule', async () => {
    vi.mocked(authApi.getInvitation).mockResolvedValue({ ...INVITATION, account_exists: true })
    vi.mocked(authApi.acceptInvitation).mockResolvedValue(MEMBER_SESSION)
    renderPage()

    const password = await screen.findByLabelText('Password')
    expect(password).not.toHaveAccessibleDescription()
    await userEvent.type(password, ' old ')
    await userEvent.click(screen.getByRole('button', { name: /sign in and join/i }))

    expect(authApi.acceptInvitation).toHaveBeenCalledWith('abc123', {
      password: ' old ',
      existingAccount: true,
    })
  })
})
