import {
  AuthResponseUnreadableError,
  revalidateSession,
  switchWorkspace,
} from '@/features/auth/api'
import { bumpAuthEpoch } from '@/lib/auth'
import {
  getSessionRecoveryState,
  resetSessionRecovery,
} from '@/lib/sessionRecovery'

describe('auth API response phases', () => {
  beforeEach(() => {
    resetSessionRecovery()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    resetSessionRecovery()
  })

  it('retires an open tab’s session when sign-out removed the cookie', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: 'Not authenticated' }), { status: 401 }),
    ))

    await expect(revalidateSession()).resolves.toBeNull()
    expect(getSessionRecoveryState()?.code).toBe('session_invalid')
  })

  it('ignores a missing session response issued before a new sign-in', async () => {
    let complete!: (response: Response) => void
    vi.stubGlobal('fetch', vi.fn().mockReturnValue(
      new Promise<Response>((resolve) => { complete = resolve }),
    ))
    const check = revalidateSession()
    bumpAuthEpoch()
    complete(new Response(JSON.stringify({ detail: 'Not authenticated' }), { status: 401 }))
    expect(await check).toBeNull()
    expect(getSessionRecoveryState()).toBeNull()
  })

  it('reports a typed revocation discovered by authenticated session revalidation', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            code: 'membership_revoked',
            detail: 'Access revoked',
            other_workspaces: [],
          }),
          {
            status: 401,
            headers: { 'content-type': 'application/json' },
          },
        ),
      ),
    )

    await expect(revalidateSession()).resolves.toBeNull()
    await vi.waitFor(() => {
      expect(getSessionRecoveryState()?.code).toBe('membership_revoked')
    })
  })

  it('classifies an otherwise-successful response whose JSON body cannot be parsed', async () => {
    const parseError = new SyntaxError('Unexpected end of JSON input')
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        text: vi.fn().mockResolvedValue('{"workspace_id":'),
      } as unknown as Response),
    )

    await expect(switchWorkspace('workspace-b')).rejects.toMatchObject({
      name: 'AuthResponseUnreadableError',
      status: 200,
      cause: expect.objectContaining({
        name: parseError.name,
        message: parseError.message,
      }),
    } satisfies Partial<AuthResponseUnreadableError>)
  })

  it('leaves a request failure before any response headers as the original error', async () => {
    const networkError = new TypeError('Failed to fetch')
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(networkError))

    await expect(switchWorkspace('workspace-b')).rejects.toBe(networkError)
  })
})
