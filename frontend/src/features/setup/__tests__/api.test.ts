import { afterEach, describe, expect, it, vi } from 'vitest'

import { SetupApiError, createSetup, getSetupStatus } from '@/features/setup/api'

function jsonResponse(status: number, body: unknown): Response {
  return new Response(body === undefined ? '' : JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

const REQUEST = {
  workspace_name: 'Acme Analytics',
  display_name: 'Ada Admin',
  email: 'ada@example.com',
  password: 'correct horse battery',
}

const SESSION_BODY = {
  user_id: 'user-1',
  workspace_id: 'workspace-1',
  user_email: 'ada@example.com',
  workspace_name: 'Acme Analytics',
  role: 'admin',
  capabilities: ['manage_workspace'],
  capabilities_version: 'v1',
}

describe('setup api', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('reads the setup status from the public endpoint', async () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(jsonResponse(200, { needs_setup: true }))

    await expect(getSetupStatus()).resolves.toEqual({ needs_setup: true })
    expect(fetchSpy).toHaveBeenCalledWith('/api/setup/status', { credentials: 'include' })
  })

  it('rejects a status body that does not match the contract', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse(200, { needs: 'yes' }))

    await expect(getSetupStatus()).rejects.toThrow()
  })

  it('throws a SetupApiError carrying the server text when the status call fails', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse(500, { detail: 'Database down.' }))

    const error = await getSetupStatus().catch((caught: unknown) => caught)

    expect(error).toBeInstanceOf(SetupApiError)
    expect(error).toMatchObject({ status: 500, detail: 'Database down.' })
  })

  it('posts the account and returns the session body', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse(201, SESSION_BODY))

    const session = await createSetup(REQUEST)

    expect(session).toEqual(SESSION_BODY)
    expect(fetchSpy).toHaveBeenCalledWith('/api/setup', {
      method: 'POST',
      credentials: 'include',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(REQUEST),
    })
  })

  it('keeps the string detail of a 409', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      jsonResponse(409, { detail: 'EtchBI is already set up.' }),
    )

    await expect(createSetup(REQUEST)).rejects.toMatchObject({
      status: 409,
      detail: 'EtchBI is already set up.',
    })
  })

  it('joins the messages of a 422 validation list into one line', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      jsonResponse(422, {
        detail: [
          { loc: ['body', 'password'], msg: 'Password must be at least 12 characters.' },
          { loc: ['body', 'email'], msg: 'Enter a valid email address.' },
        ],
      }),
    )

    await expect(createSetup(REQUEST)).rejects.toMatchObject({
      status: 422,
      detail: 'Password must be at least 12 characters. Enter a valid email address.',
    })
  })

  it('has no detail for a body that is not JSON', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('<html>gateway</html>', { status: 502 }))

    await expect(createSetup(REQUEST)).rejects.toMatchObject({ status: 502, detail: null })
  })
})
