/** Second-factor and account security requests, with synthetic responses only. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { acceptInvitation, login } from '@/features/auth/api'
import {
  changePassword,
  confirmEnrollment,
  disableSecondFactor,
  getSecurityStatus,
  resetPassword,
  startEnrollment,
} from '@/features/auth/securityApi'
import { getSessionRecoveryState, resetSessionRecovery } from '@/lib/sessionRecovery'

const SESSION = {
  user_id: 'user-1',
  workspace_id: 'workspace-1',
  workspace_name: 'Acme',
  user_email: 'member@example.test',
  role: 'member',
  capabilities: [],
  capabilities_version: 'v1',
}

function json(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), { status, headers })
}

interface Call {
  url: string
  method?: string
  body: unknown
}

function stub(...responses: Response[]) {
  const calls: Call[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    calls.push({
      url: String(input),
      method: init?.method,
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
    })
    return responses.shift() ?? json(500, {})
  })
  return calls
}

beforeEach(() => resetSessionRecovery())
afterEach(() => {
  vi.restoreAllMocks()
  resetSessionRecovery()
})

describe('sign-in second step', () => {
  it('sends no code until one is entered and never clears a failure by omitting it', async () => {
    const calls = stub(json(401, { detail: 'second_factor_required' }), json(200, SESSION))

    await expect(login('member@example.test', ' pass ')).rejects.toMatchObject({
      code: 'AUTH_SECOND_FACTOR_REQUIRED',
      status: 401,
    })
    await expect(login('member@example.test', ' pass ', '123 456')).resolves.toEqual(SESSION)

    // The password is exact; the code loses only whitespace.
    expect(calls.map((call) => call.body)).toEqual([
      { email: 'member@example.test', password: ' pass ' },
      { email: 'member@example.test', password: ' pass ', code: '123456' },
    ])
    expect(calls.every((call) => !call.url.includes('?'))).toBe(true)
  })

  it('gives one generic message for any wrong code, without the server text', async () => {
    stub(json(401, { detail: 'Wrong code 123456 for member@example.test' }))

    const error = await login('member@example.test', 'password', '123456').catch((e) => e)

    expect(error).toMatchObject({ status: 401, code: 'AUTH_INVALID_CREDENTIALS' })
    expect(error.message).not.toMatch(/123456|member@/)
  })

  it('still reports the server message for a wrong password before any code is asked', async () => {
    stub(json(401, { detail: 'Invalid credentials' }))

    await expect(login('member@example.test', 'wrong')).rejects.toMatchObject({
      status: 401,
      message: 'Invalid credentials',
    })
  })

  it('treats 429 as temporary with the wait from Retry-After, code or not', async () => {
    stub(json(429, { detail: 'x' }, { 'Retry-After': '30' }))

    await expect(login('member@example.test', 'password', '123456')).rejects.toMatchObject({
      status: 429,
      message: 'Too many password attempts. Wait 30 seconds, then try again.',
    })
  })

  it('adds the code to an existing-account invitation only when entered', async () => {
    const calls = stub(json(200, SESSION), json(200, SESSION))

    await acceptInvitation('tok', { password: 'pw', existingAccount: true })
    await acceptInvitation('tok', { password: 'pw', existingAccount: true, code: 'abcd efgh' })

    expect(calls.map((call) => call.body)).toEqual([
      { token: 'tok', password: 'pw', existing_account: true },
      { token: 'tok', password: 'pw', code: 'abcdefgh', existing_account: true },
    ])
  })
})

describe('account security requests', () => {
  it('reads the status and enrolls with the current password only', async () => {
    const calls = stub(
      json(200, { mfa_enabled: false, backup_codes_remaining: 0 }),
      json(200, { secret: 'JBSWY3DPEHPK3PXP', uri: 'otpauth://totp/EtchBI:a?secret=JBSWY3DPEHPK3PXP' }),
    )

    await expect(getSecurityStatus()).resolves.toEqual({
      mfa_enabled: false,
      backup_codes_remaining: 0,
    })
    await expect(startEnrollment('pw')).resolves.toMatchObject({ secret: 'JBSWY3DPEHPK3PXP' })

    expect(calls).toMatchObject([
      { url: '/api/auth/security' },
      { url: '/api/auth/security/enroll', method: 'POST', body: { password: 'pw' } },
    ])
  })

  it('returns the backup codes from confirm', async () => {
    const calls = stub(json(200, { backup_codes: ['aaaa-bbbb', 'cccc-dddd'] }))

    await expect(confirmEnrollment('pw', ' 123 456 ')).resolves.toEqual(['aaaa-bbbb', 'cccc-dddd'])
    expect(calls[0]).toMatchObject({
      url: '/api/auth/security/confirm',
      body: { password: 'pw', code: '123456' },
    })
  })

  it('treats a confirm body without codes as unreadable, not as success', async () => {
    stub(json(200, {}))
    await expect(confirmEnrollment('pw', '123456')).rejects.toMatchObject({
      code: 'AUTH_RESPONSE_UNREADABLE',
    })
  })

  it('sends disable and password change bodies and accepts 204', async () => {
    const calls = stub(new Response(null, { status: 204 }), new Response(null, { status: 204 }))

    await expect(disableSecondFactor('pw', 'ab12')).resolves.toBeUndefined()
    await expect(changePassword('pw', 'a new password!')).resolves.toBeUndefined()

    expect(calls).toMatchObject([
      { url: '/api/auth/security/disable', body: { password: 'pw', code: 'ab12' } },
      { url: '/api/auth/security/password', body: { password: 'pw', new_password: 'a new password!' } },
    ])
  })

  it('includes the code on a password change when given', async () => {
    const calls = stub(new Response(null, { status: 204 }))
    await changePassword('pw', 'a new password!', '123456')
    expect(calls[0].body).toEqual({ password: 'pw', new_password: 'a new password!', code: '123456' })
  })

  it('asks for a code when the server says it is required', async () => {
    stub(json(403, { detail: 'second_factor_required' }))
    await expect(changePassword('pw', 'a new password!')).rejects.toMatchObject({
      code: 'AUTH_SECOND_FACTOR_REQUIRED',
    })
  })

  it.each([
    [401, { detail: 'nope hunter2' }, 'AUTH_INVALID_CREDENTIALS'],
    [403, { detail: 'invalid_second_factor' }, 'AUTH_INVALID_CREDENTIALS'],
    [409, { detail: 'state changed hunter2' }, 'AUTH_SECURITY_CONFLICT'],
    [422, { detail: [{ input: 'hunter2 secret' }] }, 'AUTH_REJECTED'],
    [429, {}, 'AUTH_THROTTLED'],
    [500, { detail: 'boom hunter2' }, 'AUTH_API_ERROR'],
  ])('shows our own copy for %i, never server text that may echo input', async (status, body, code) => {
    stub(json(status, body, { 'Retry-After': '9' }))

    const error = await changePassword('hunter2', 'hunter2 secret!!').catch((e) => e)

    expect(error).toMatchObject({ status, code })
    expect(error.message).not.toMatch(/hunter2|boom/)
  })

  it('quotes the wait on a throttle', async () => {
    stub(json(429, {}, { 'Retry-After': '1' }))
    await expect(disableSecondFactor('pw', '123456')).rejects.toMatchObject({
      message: 'Too many attempts. Wait 1 second, then try again.',
    })
  })

  it('does not send the visitor to session recovery for a wrong password', async () => {
    stub(json(401, { detail: 'Invalid credentials' }))
    await changePassword('pw', 'a new password!').catch(() => undefined)
    expect(getSessionRecoveryState()).toBeNull()
  })
})

describe('password reset', () => {
  it('posts the code and new password in the body to the public endpoint', async () => {
    const calls = stub(new Response(null, { status: 204 }))

    await expect(resetPassword('member@example.test', 'ABCD EFGH', ' new password ')).resolves.toBeUndefined()

    expect(calls[0]).toMatchObject({
      url: '/api/auth/reset-password',
      method: 'POST',
      body: { email: 'member@example.test', reset_code: 'ABCDEFGH', new_password: ' new password ' },
    })
    expect(calls[0].url).not.toContain('ABCD')
  })

  it('uses one message for any invalid or expired code', async () => {
    stub(json(401, { detail: 'expired' }), json(401, { detail: 'unknown' }))
    const first = await resetPassword('a@example.test', 'x', 'long enough password').catch((e) => e)
    const second = await resetPassword('a@example.test', 'y', 'long enough password').catch((e) => e)
    expect(first.message).toBe(second.message)
    expect(first).toMatchObject({ status: 401 })
  })

  it('reports a rejected new password as 422 copy', async () => {
    stub(json(422, { detail: 'too short: short' }))
    const error = await resetPassword('a@example.test', 'x', 'short').catch((e) => e)
    expect(error).toMatchObject({ status: 422 })
    expect(error.message).toMatch(/12 characters/)
    expect(error.message).not.toMatch(/short:/)
  })
})
