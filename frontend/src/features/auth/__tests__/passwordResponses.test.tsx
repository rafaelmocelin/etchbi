/** Throttled and rejected password requests, through the real API module. */
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AcceptInvitationPage } from '@/features/auth/AcceptInvitationPage'
import { LoginPage } from '@/features/auth/LoginPage'
import { login } from '@/features/auth/api'

const SESSION = {
  user_id: 'user-1',
  workspace_id: 'workspace-1',
  workspace_name: 'Acme Corp',
  user_email: 'member@example.com',
  role: 'member',
  capabilities: [],
  capabilities_version: 'v1',
}

const INVITATION = {
  workspace_id: 'workspace-1',
  workspace_name: 'Acme Corp',
  email: 'member@example.com',
  role: 'member',
  expires_at: '2026-06-03T10:00:00Z',
  account_exists: true,
}

function json(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), { status, headers })
}

/** Answers each password POST with the next response; other reads succeed. */
function stubPasswordPosts(...responses: Response[]) {
  const posts: unknown[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = String(input)
    if (init?.method === 'POST') {
      posts.push(JSON.parse(String(init.body)))
      return responses.shift()!
    }
    if (url.startsWith('/api/auth/invitations/accept')) return json(200, INVITATION)
    if (url === '/api/setup/status') return json(200, { needs_setup: false })
    return json(404, {})
  })
  return posts
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('sign in', () => {
  it('says how long to wait, keeps the fields and allows a retry', async () => {
    const posts = stubPasswordPosts(
      json(429, { detail: 'slow down' }, { 'Retry-After': '42' }),
      json(200, SESSION),
    )
    const onLogin = vi.fn()
    render(
      <MemoryRouter>
        <LoginPage onLogin={onLogin} />
      </MemoryRouter>,
    )

    await userEvent.type(screen.getByLabelText('Email'), 'member@example.com')
    await userEvent.type(screen.getByLabelText('Password'), ' old ')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Too many password attempts. Wait 42 seconds, then try again.',
    )
    expect(screen.getByLabelText('Email')).toHaveValue('member@example.com')
    expect(screen.getByLabelText('Password')).toHaveValue(' old ')
    expect(onLogin).not.toHaveBeenCalled()

    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(onLogin).toHaveBeenCalledWith(SESSION, '/datasets')
    // A short password on an existing account is sent exactly as typed.
    expect(posts).toEqual([
      { email: 'member@example.com', password: ' old ' },
      { email: 'member@example.com', password: ' old ' },
    ])
  })
})

describe('existing-account invitation', () => {
  it('treats a throttle as temporary, keeping the form for a retry', async () => {
    stubPasswordPosts(
      // An edge proxy's page: no JSON to read.
      new Response('<html>Too many requests</html>', {
        status: 429,
        headers: { 'Retry-After': '7' },
      }),
      json(200, SESSION),
    )
    const onLogin = vi.fn()
    render(
      <MemoryRouter initialEntries={['/accept-invite?token=abc123']}>
        <AcceptInvitationPage
          session={null}
          onLogin={onLogin}
          onWorkspaceActivated={vi.fn()}
        />
      </MemoryRouter>,
    )

    await userEvent.type(await screen.findByLabelText('Password'), 'current password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in and join workspace' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Too many password attempts. Wait 7 seconds, then try again.',
    )
    expect(screen.queryByText(/expired|new invitation/i)).not.toBeInTheDocument()
    expect(screen.getByLabelText('Password')).toHaveValue('current password')

    await userEvent.click(screen.getByRole('button', { name: 'Sign in and join workspace' }))

    expect(onLogin).toHaveBeenCalledWith(SESSION)
  })
})

describe('rejected request', () => {
  it('does not echo server text that repeats the submitted password', async () => {
    stubPasswordPosts(json(422, { detail: 'Bad value: hunter2 secret' }))

    await expect(login('member@example.com', 'hunter2 secret')).rejects.toMatchObject({
      status: 422,
      message: 'Check your details and try again.',
    })
  })
})
