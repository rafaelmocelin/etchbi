import { useEffect } from 'react'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider, useLocation } from 'react-router-dom'

import { AcceptInvitationPage } from '@/features/auth/AcceptInvitationPage'
import type { AuthSession } from '@/features/auth/api'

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
  switchWorkspace: vi.fn(),
}))

import * as authApi from '@/features/auth/api'

const INVITATION = {
  workspace_id: 'workspace-invited',
  workspace_name: 'Invited Workspace',
  email: 'invitee@example.com',
  role: 'member',
  expires_at: '2026-06-03T10:00:00Z',
  account_exists: false,
}

const INVITED_SESSION: AuthSession = {
  user_id: 'user-1',
  workspace_id: 'workspace-invited',
  workspace_name: 'Invited Workspace',
  user_email: 'invitee@example.com',
  role: 'member',
  capabilities: ['view_dataset'],
  capabilities_version: 'v-invited',
}

const CURRENT_SESSION: AuthSession = {
  ...INVITED_SESSION,
  workspace_id: 'workspace-current',
  workspace_name: 'Current Workspace',
  capabilities_version: 'v-current',
}

const PREDECESSOR = {
  pathname: '/previous',
  search: '?source=campaign',
  hash: '#start',
  state: { source: 'campaign' },
}

const INVITATION_ENTRY = {
  pathname: '/accept-invite',
  search: '?token=abc123&extra=discard-me',
  hash: '#invitation',
  state: { source: 'invitation-email' },
}

function LocationProbe({ testId, onRender }: { testId: string; onRender?: () => void }) {
  const location = useLocation()

  useEffect(() => {
    onRender?.()
  }, [onRender])

  return (
    <output data-testid={testId}>
      {JSON.stringify({
        pathname: location.pathname,
        search: location.search,
        hash: location.hash,
        state: location.state,
      })}
    </output>
  )
}

function renderInvitationPage({
  session = null,
  onLogin = vi.fn(),
  onWorkspaceActivated = vi.fn(),
  onSignOut = vi.fn(),
  onDestinationRender,
}: {
  session?: AuthSession | null
  onLogin?: (session: AuthSession) => void
  onWorkspaceActivated?: (session: AuthSession) => void
  onSignOut?: () => void | Promise<void>
  onDestinationRender?: () => void
} = {}) {
  const router = createMemoryRouter(
    [
      {
        path: '/previous',
        element: <LocationProbe testId="predecessor-route" />,
      },
      {
        path: '/accept-invite',
        element: (
          <AcceptInvitationPage
            session={session}
            onLogin={onLogin}
            onWorkspaceActivated={onWorkspaceActivated}
            onSignOut={onSignOut}
          />
        ),
      },
      {
        path: '/datasets',
        element: <LocationProbe testId="datasets-route" onRender={onDestinationRender} />,
      },
      {
        path: '/login',
        element: <LocationProbe testId="login-route" onRender={onDestinationRender} />,
      },
    ],
    { initialEntries: [PREDECESSOR, INVITATION_ENTRY], initialIndex: 1 },
  )

  render(<RouterProvider router={router} />)
  return router
}

function expectLocation(
  router: ReturnType<typeof createMemoryRouter>,
  expected: { pathname: string; search: string; hash: string; state: unknown },
) {
  expect({
    pathname: router.state.location.pathname,
    search: router.state.location.search,
    hash: router.state.location.hash,
    state: router.state.location.state,
  }).toEqual(expected)
}

async function expectBackAtPredecessor(router: ReturnType<typeof createMemoryRouter>) {
  await act(async () => {
    await router.navigate(-1)
  })

  expectLocation(router, PREDECESSOR)
  expect(screen.getByTestId('predecessor-route')).toHaveTextContent(JSON.stringify(PREDECESSOR))
}

beforeEach(() => {
  vi.resetAllMocks()
})

describe('AcceptInvitationPage route exits', () => {
  it('replaces the token route after signed-out acceptance and activates before Datasets renders', async () => {
    const events: string[] = []
    const onLogin = vi.fn(() => events.push('activated'))
    vi.mocked(authApi.getInvitation).mockResolvedValue(INVITATION)
    vi.mocked(authApi.acceptInvitation).mockResolvedValue(INVITED_SESSION)
    const router = renderInvitationPage({
      onLogin,
      onDestinationRender: () => events.push('datasets'),
    })

    await userEvent.type(await screen.findByLabelText('Display name'), 'Invited User')
    await userEvent.type(screen.getByLabelText('Password'), 'correct-password')
    await userEvent.click(screen.getByRole('button', { name: /create account and join workspace/i }))

    expectLocation(router, { pathname: '/datasets', search: '', hash: '', state: null })
    await waitFor(() => expect(events).toEqual(['activated', 'datasets']))
    await expectBackAtPredecessor(router)
  })

  it('replaces the token route after signed-in acceptance and activates before Datasets renders', async () => {
    const events: string[] = []
    const onWorkspaceActivated = vi.fn(() => events.push('activated'))
    vi.mocked(authApi.getInvitation).mockResolvedValue({ ...INVITATION, account_exists: true })
    vi.mocked(authApi.acceptInvitationAuthenticated).mockResolvedValue(INVITED_SESSION)
    const router = renderInvitationPage({
      session: CURRENT_SESSION,
      onWorkspaceActivated,
      onDestinationRender: () => events.push('datasets'),
    })

    await userEvent.click(await screen.findByRole('button', { name: /join invited workspace/i }))

    expectLocation(router, { pathname: '/datasets', search: '', hash: '', state: null })
    await waitFor(() => expect(events).toEqual(['activated', 'datasets']))
    await expectBackAtPredecessor(router)
  })

  it('replaces the token route after already-member Workspace switching and activates before Datasets renders', async () => {
    const events: string[] = []
    const onWorkspaceActivated = vi.fn(() => events.push('activated'))
    vi.mocked(authApi.getInvitation).mockResolvedValue({ ...INVITATION, account_exists: true })
    vi.mocked(authApi.acceptInvitationAuthenticated).mockRejectedValue(
      new authApi.AuthApiError('InvitationAlreadyMember', 'already a member', 409),
    )
    vi.mocked(authApi.switchWorkspace).mockResolvedValue(INVITED_SESSION)
    const router = renderInvitationPage({
      session: CURRENT_SESSION,
      onWorkspaceActivated,
      onDestinationRender: () => events.push('datasets'),
    })

    await userEvent.click(await screen.findByRole('button', { name: /join invited workspace/i }))
    await userEvent.click(await screen.findByRole('button', { name: /switch to invited workspace/i }))

    expectLocation(router, { pathname: '/datasets', search: '', hash: '', state: null })
    await waitFor(() => expect(events).toEqual(['activated', 'datasets']))
    await expectBackAtPredecessor(router)
  })

  it('replaces a terminal signed-out invitation route with Login', async () => {
    vi.mocked(authApi.getInvitation).mockRejectedValue(
      new authApi.AuthApiError('InvitationExpired', 'expired', 410),
    )
    const router = renderInvitationPage()

    await userEvent.click(await screen.findByRole('button', { name: 'Go to sign in' }))

    expectLocation(router, { pathname: '/login', search: '', hash: '', state: null })
    await expectBackAtPredecessor(router)
  })

  it('replaces a terminal signed-in invitation route with Datasets', async () => {
    vi.mocked(authApi.getInvitation).mockResolvedValue({ ...INVITATION, account_exists: true })
    vi.mocked(authApi.acceptInvitationAuthenticated).mockRejectedValue(
      new authApi.AuthApiError('InvitationExpired', 'expired', 410),
    )
    const router = renderInvitationPage({ session: CURRENT_SESSION })

    await userEvent.click(await screen.findByRole('button', { name: /join invited workspace/i }))
    await userEvent.click(await screen.findByRole('button', { name: 'Return to datasets' }))

    expectLocation(router, { pathname: '/datasets', search: '', hash: '', state: null })
    await expectBackAtPredecessor(router)
  })

  it('keeps a mismatched-account sign-out on the same invitation token without navigation', async () => {
    const onSignOut = vi.fn()
    vi.mocked(authApi.getInvitation).mockResolvedValue(INVITATION)
    const router = renderInvitationPage({
      session: { ...CURRENT_SESSION, user_email: 'someone-else@example.com' },
      onSignOut,
    })

    await userEvent.click(
      await screen.findByRole('button', { name: /sign out and use invited account/i }),
    )

    expect(onSignOut).toHaveBeenCalledTimes(1)
    expectLocation(router, INVITATION_ENTRY)
    expect(screen.getByRole('button', { name: /sign out and use invited account/i })).toBeInTheDocument()
  })
})
