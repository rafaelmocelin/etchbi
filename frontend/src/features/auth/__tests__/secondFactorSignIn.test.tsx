/** Code step and password reset on the sign-in surfaces, through the real API modules. */
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AcceptInvitationPage } from '@/features/auth/AcceptInvitationPage'
import { acknowledgeAccountChange, getAccountChange } from '@/features/auth/accountChange'
import { LoginPage } from '@/features/auth/LoginPage'

const SESSION = {
  user_id: 'user-1',
  workspace_id: 'workspace-1',
  workspace_name: 'Acme Corp',
  user_email: 'member@example.test',
  role: 'member',
  capabilities: [],
  capabilities_version: 'v1',
}

const INVITATION = {
  workspace_id: 'workspace-1',
  workspace_name: 'Acme Corp',
  email: 'member@example.test',
  role: 'member',
  expires_at: '2026-06-03T10:00:00Z',
  account_exists: true,
}

const STEP_UP = { detail: 'second_factor_required' }

function json(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), { status, headers })
}

/** Answers each POST with the next response, recording bodies and URLs. */
function stubPosts(...responses: Response[]) {
  const posts: { url: string; body: Record<string, unknown> }[] = []
  const urls: string[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = String(input)
    urls.push(url)
    if (init?.method === 'POST') {
      posts.push({ url, body: JSON.parse(String(init.body)) })
      return responses.shift() ?? json(500, {})
    }
    if (url.startsWith('/api/auth/invitations/accept')) return json(200, INVITATION)
    if (url === '/api/setup/status') return json(200, { needs_setup: false })
    return json(404, {})
  })
  return { posts, urls }
}

function renderLogin() {
  const onLogin = vi.fn()
  render(
    <MemoryRouter>
      <LoginPage onLogin={onLogin} />
    </MemoryRouter>,
  )
  return onLogin
}

async function fillCredentials() {
  await userEvent.type(screen.getByLabelText('Email'), 'member@example.test')
  await userEvent.type(screen.getByLabelText('Password'), ' pass word ')
}

beforeEach(() => {
  window.localStorage.clear()
  window.sessionStorage.clear()
})

afterEach(() => {
  acknowledgeAccountChange()
  vi.restoreAllMocks()
})

describe('sign-in code step', () => {
  it('reserves the final code and requires an explicit choice to replace it', async () => {
    const { posts } = stubPosts(
      json(401, STEP_UP),
      json(401, { detail: 'last_backup_code' }),
      json(200, { backup_codes: ['new-code'] }),
    )
    const onLogin = renderLogin()
    await fillCredentials()
    const submit = screen.getByRole('button', { name: 'Sign in' })
    await userEvent.click(submit)
    const field = await screen.findByLabelText('Authenticator or backup code')
    await userEvent.type(field, 'last-code')
    await userEvent.click(submit)
    const replace = await screen.findByRole('button', { name: 'Get new backup codes' })
    expect(screen.getByRole('status')).toHaveTextContent(/last backup code/)
    expect(posts).toHaveLength(2)
    await userEvent.click(replace)
    await waitFor(() => expect(getAccountChange()).toEqual({
      kind: 'backup_codes_replaced',
      backupCodes: ['new-code'],
    }))
    expect(posts[2]).toEqual({
      url: '/api/auth/security/replace-backup-codes',
      body: { email: SESSION.user_email, password: ' pass word ', code: 'last-code' },
    })
    expect(onLogin).not.toHaveBeenCalled()
    expect(localStorage.length + sessionStorage.length).toBe(0)
  })

  it('offers backup codes during the daily authenticator pause', async () => {
    stubPosts(
      json(401, STEP_UP),
      json(429, {}, { 'Retry-After': '5400', 'X-EtchBI-Limit': 'authenticator' }),
    )
    renderLogin()
    await fillCredentials()
    const submit = screen.getByRole('button', { name: 'Sign in' })
    await userEvent.click(submit)
    await userEvent.type(await screen.findByLabelText('Authenticator or backup code'), '654321')
    await userEvent.click(submit)
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(/backup code now/)
    expect(alert).toHaveTextContent(/2 hours/)
  })


  it('asks for a code only after a correct password and keeps what was typed', async () => {
    const { posts } = stubPosts(json(401, STEP_UP), json(200, SESSION))
    const onLogin = renderLogin()

    expect(screen.queryByLabelText('Authenticator or backup code')).not.toBeInTheDocument()
    await fillCredentials()
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))

    const code = await screen.findByLabelText('Authenticator or backup code')
    await waitFor(() => expect(code).toHaveFocus())
    expect(screen.getByLabelText('Email')).toHaveValue('member@example.test')
    expect(screen.getByLabelText('Password')).toHaveValue(' pass word ')
    expect(onLogin).not.toHaveBeenCalled()
    // The prompt is guidance beside the field, not an error.
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()

    await userEvent.type(code, '123 456')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))

    await waitFor(() => expect(onLogin).toHaveBeenCalledWith(SESSION, '/datasets'))
    expect(posts.map((post) => post.body)).toEqual([
      { email: 'member@example.test', password: ' pass word ' },
      { email: 'member@example.test', password: ' pass word ', code: '123456' },
    ])
    expect(JSON.stringify({ ...window.localStorage })).not.toContain('123456')
    expect(JSON.stringify({ ...window.sessionStorage })).not.toContain('123456')
  })

  it('gives one message for a wrong code, empties it and returns focus', async () => {
    stubPosts(json(401, STEP_UP), json(401, { detail: 'Invalid credentials' }), json(200, SESSION))
    const onLogin = renderLogin()
    await fillCredentials()
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    const code = await screen.findByLabelText('Authenticator or backup code')
    await userEvent.type(code, '000000')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The password or code did not work. Check both and try again.',
    )
    expect(code).toHaveValue('')
    await waitFor(() => expect(code).toHaveFocus())
    expect(screen.getByLabelText('Password')).toHaveValue(' pass word ')

    await userEvent.type(code, 'abcd-efgh')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await waitFor(() => expect(onLogin).toHaveBeenCalled())
  })

  it('says how long to wait on a throttle and keeps the code for a retry', async () => {
    const { posts } = stubPosts(
      json(401, STEP_UP),
      json(429, { detail: 'slow' }, { 'Retry-After': '17' }),
      json(200, SESSION),
    )
    const onLogin = renderLogin()
    await fillCredentials()
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    const code = await screen.findByLabelText('Authenticator or backup code')
    await userEvent.type(code, '123456')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Wait 17 seconds')
    expect(code).toHaveValue('123456')

    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await waitFor(() => expect(onLogin).toHaveBeenCalled())
    expect(posts).toHaveLength(3)
  })

  it('drops the code step when the email changes', async () => {
    stubPosts(json(401, STEP_UP))
    renderLogin()
    await fillCredentials()
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    await screen.findByLabelText('Authenticator or backup code')

    await userEvent.type(screen.getByLabelText('Email'), 'x')

    expect(screen.queryByLabelText('Authenticator or backup code')).not.toBeInTheDocument()
  })
})

describe('forgot password', () => {
  async function openRecovery() {
    await userEvent.type(screen.getByLabelText('Email'), 'member@example.test')
    await userEvent.click(screen.getByRole('button', { name: 'Forgot password?' }))
    return screen.findByRole('form', { name: 'Reset password' })
  }

  it('resets in place, then returns to sign-in with the email and a notice', async () => {
    const { posts, urls } = stubPosts(new Response(null, { status: 204 }))
    renderLogin()
    await openRecovery()

    expect(screen.getByLabelText('Email')).toHaveValue('member@example.test')
    expect(screen.getByText(/sends no email/i)).toBeInTheDocument()
    expect(screen.getByText(/signs you out everywhere/i)).toBeInTheDocument()

    await userEvent.type(screen.getByLabelText('Reset code'), 'ABCD EFGH')
    await userEvent.type(screen.getByLabelText('New password'), 'a long new password')
    await userEvent.type(screen.getByLabelText('Confirm new password'), 'a long new password')
    await userEvent.click(screen.getByRole('button', { name: 'Reset password' }))

    expect(await screen.findByRole('status')).toHaveTextContent('Password reset.')
    expect(screen.getByLabelText('Email')).toHaveValue('member@example.test')
    expect(screen.getByLabelText('Password')).toHaveValue('')
    expect(posts).toEqual([
      {
        url: '/api/auth/reset-password',
        body: {
          email: 'member@example.test',
          reset_code: 'ABCDEFGH',
          new_password: 'a long new password',
        },
      },
    ])
    // Nothing secret reaches a URL or storage.
    expect(urls.join(' ')).not.toMatch(/ABCD|long new password/)
    expect(JSON.stringify({ ...window.localStorage, ...window.sessionStorage })).not.toMatch(
      /ABCD|long new password/,
    )
  })

  it('blocks a short or mismatched password before any request', async () => {
    const { posts } = stubPosts()
    renderLogin()
    await openRecovery()
    await userEvent.type(screen.getByLabelText('Reset code'), 'CODE')

    await userEvent.type(screen.getByLabelText('New password'), 'short')
    await userEvent.type(screen.getByLabelText('Confirm new password'), 'short')
    await userEvent.click(screen.getByRole('button', { name: 'Reset password' }))
    expect(screen.getByText('Use at least 12 characters for the password.')).toBeInTheDocument()
    expect(screen.getByLabelText('New password')).toHaveFocus()

    await userEvent.clear(screen.getByLabelText('New password'))
    await userEvent.type(screen.getByLabelText('New password'), 'twelve chars!')
    await userEvent.click(screen.getByRole('button', { name: 'Reset password' }))
    expect(screen.getByText('The two passwords do not match.')).toBeInTheDocument()
    expect(posts).toHaveLength(0)
  })

  it.each([
    [401, {}, /not valid, or it has expired/],
    [422, { detail: 'echo ABCD' }, /12 characters/],
    [429, {}, /Wait 12 seconds/],
  ])('shows our own copy for %i and keeps the form', async (status, body, message) => {
    stubPosts(json(status, body, { 'Retry-After': '12' }))
    renderLogin()
    await openRecovery()
    await userEvent.type(screen.getByLabelText('Reset code'), 'ABCD')
    await userEvent.type(screen.getByLabelText('New password'), 'a long new password')
    await userEvent.type(screen.getByLabelText('Confirm new password'), 'a long new password')
    await userEvent.click(screen.getByRole('button', { name: 'Reset password' }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(message)
    expect(alert).not.toHaveTextContent('echo')
    expect(screen.getByLabelText('Reset code')).toHaveValue('ABCD')
    expect(screen.getByLabelText('New password')).toHaveValue('a long new password')
  })

  it('goes back to sign-in without a request', async () => {
    const { posts } = stubPosts()
    renderLogin()
    await openRecovery()
    await userEvent.click(screen.getByRole('button', { name: 'Back to sign in' }))

    expect(screen.getByRole('button', { name: 'Sign in' })).toBeInTheDocument()
    expect(posts).toHaveLength(0)
  })
})

describe('existing-account invitation code step', () => {
  it('asks for a code after the password, then joins with both', async () => {
    const { posts } = stubPosts(json(401, STEP_UP), json(200, SESSION))
    const onLogin = vi.fn()
    render(
      <MemoryRouter initialEntries={['/accept-invite?token=tok123']}>
        <AcceptInvitationPage session={null} onLogin={onLogin} onWorkspaceActivated={vi.fn()} />
      </MemoryRouter>,
    )

    await userEvent.type(await screen.findByLabelText('Password'), 'current password')
    expect(screen.queryByLabelText('Authenticator or backup code')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Sign in and join workspace' }))

    const code = await screen.findByLabelText('Authenticator or backup code')
    await waitFor(() => expect(code).toHaveFocus())
    expect(screen.getByLabelText('Password')).toHaveValue('current password')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()

    await userEvent.type(code, '654321')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in and join workspace' }))

    await waitFor(() => expect(onLogin).toHaveBeenCalledWith(SESSION))
    expect(posts.map((post) => post.body)).toEqual([
      { token: 'tok123', password: 'current password', existing_account: true },
      { token: 'tok123', password: 'current password', code: '654321', existing_account: true },
    ])
  })

  it('treats a wrong code as a retryable sign-in error, not an invitation failure', async () => {
    stubPosts(json(401, STEP_UP), json(401, { detail: 'whatever' }))
    render(
      <MemoryRouter initialEntries={['/accept-invite?token=tok123']}>
        <AcceptInvitationPage session={null} onLogin={vi.fn()} onWorkspaceActivated={vi.fn()} />
      </MemoryRouter>,
    )
    await userEvent.type(await screen.findByLabelText('Password'), 'current password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in and join workspace' }))
    const code = await screen.findByLabelText('Authenticator or backup code')
    await userEvent.type(code, '000000')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in and join workspace' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The password or code did not work. Check both and try again.',
    )
    expect(code).toHaveValue('')
    expect(screen.getByLabelText('Password')).toHaveValue('current password')
    expect(screen.queryByText(/new invitation/i)).not.toBeInTheDocument()
  })
})
