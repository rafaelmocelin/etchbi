import {
  authFetch,
  bumpAuthEpoch,
  clearAuthState,
  enableBootstrapAuth,
  setAuthenticatedSession,
} from '@/lib/auth'
import {
  getSessionRecoveryState,
  resetSessionRecovery,
  subscribeSessionRecovery,
} from '@/lib/sessionRecovery'

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

async function flushMicrotasks(): Promise<void> {
  // `authFetch` reports session invalidation off the returned promise (fire
  // and forget, so callers aren't delayed by the JSON parse) — give that
  // chain a turn to run before asserting on it.
  await Promise.resolve()
  await Promise.resolve()
  await new Promise((resolve) => setTimeout(resolve, 0))
}

describe('authFetch', () => {
  const originalFetch = globalThis.fetch

  afterEach(() => {
    clearAuthState()
    resetSessionRecovery()
    vi.unstubAllEnvs()
    globalThis.fetch = originalFetch
  })

  it('sends cookie credentials by default without bootstrap headers', async () => {
    vi.stubEnv('VITE_BOOTSTRAP_USER_ID', '')
    vi.stubEnv('VITE_BOOTSTRAP_WORKSPACE_ID', '')
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }))
    globalThis.fetch = fetchMock

    await authFetch('/api/connections', {
      headers: {
        accept: 'application/json',
      },
    })

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [, init] = fetchMock.mock.calls[0]
    const headers = new Headers(init?.headers)

    expect(init?.credentials).toBe('include')
    expect(headers.get('accept')).toBe('application/json')
    expect(headers.get('x-user-id')).toBeNull()
    expect(headers.get('x-workspace-id')).toBeNull()
  })

  it('attaches bootstrap auth headers only when bootstrap fallback is enabled', async () => {
    vi.stubEnv('VITE_BOOTSTRAP_USER_ID', 'user-123')
    vi.stubEnv('VITE_BOOTSTRAP_WORKSPACE_ID', 'workspace-456')
    enableBootstrapAuth()
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }))
    globalThis.fetch = fetchMock

    await authFetch('/api/connections')

    const [, init] = fetchMock.mock.calls[0]
    const headers = new Headers(init?.headers)

    expect(init?.credentials).toBe('include')
    expect(headers.get('x-user-id')).toBe('user-123')
    expect(headers.get('x-workspace-id')).toBe('workspace-456')
  })

  it('preserves headers from Request inputs', async () => {
    vi.stubEnv('VITE_BOOTSTRAP_USER_ID', 'user-123')
    vi.stubEnv('VITE_BOOTSTRAP_WORKSPACE_ID', 'workspace-456')
    enableBootstrapAuth()
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }))
    globalThis.fetch = fetchMock

    await authFetch(
      new Request('http://localhost/api/connections', {
        headers: { accept: 'application/json' },
      }),
    )

    const [, init] = fetchMock.mock.calls[0]
    const headers = new Headers(init?.headers)

    expect(headers.get('accept')).toBe('application/json')
    expect(headers.get('x-user-id')).toBe('user-123')
    expect(headers.get('x-workspace-id')).toBe('workspace-456')
  })

  // UX-016: the central session-recovery seam. `authFetch` is the wrapper
  // nearly every feature api.ts module and every SSE stream (via
  // `createSSEClient({ fetcher: authFetch })`) funnels through, so it is
  // where a typed 401 gets reported instead of each caller rendering its
  // own error.
  describe('session-invalid reporting', () => {
    it('reports a typed 401 (membership_revoked) to the recovery coordinator', async () => {
      globalThis.fetch = vi.fn().mockResolvedValue(
        jsonResponse(401, {
          code: 'membership_revoked',
          detail: 'Membership in this Workspace was revoked.',
          other_workspaces: [{ workspace_id: 'w2', workspace_name: 'Beta', role: 'member' }],
        }),
      )

      const response = await authFetch('/api/workspaces/w1/me')
      await flushMicrotasks()

      // The caller still receives the real 401 — no swallowing.
      expect(response.status).toBe(401)
      expect(getSessionRecoveryState()).toEqual({
        code: 'membership_revoked',
        otherWorkspaces: [{ workspace_id: 'w2', workspace_name: 'Beta', role: 'member' }],
        intendedPath: expect.anything(),
      })
    })

    it('produces exactly one recovery transition for several concurrent typed 401s', async () => {
      const listener = vi.fn()
      const unsubscribe = subscribeSessionRecovery(listener)
      globalThis.fetch = vi.fn(() =>
        Promise.resolve(jsonResponse(401, { code: 'session_invalid', detail: 'gone' })),
      )

      await Promise.all([
        authFetch('/api/workspaces/w1/conversations'),
        authFetch('/api/workspaces/w1/pins'),
        authFetch('/api/workspaces/w1/dashboards'),
      ])
      await flushMicrotasks()

      expect(listener).toHaveBeenCalledTimes(1)
      expect(getSessionRecoveryState()?.code).toBe('session_invalid')
      unsubscribe()
    })

    it('does not treat an ordinary capability 403 as a dead session', async () => {
      globalThis.fetch = vi.fn().mockResolvedValue(
        jsonResponse(403, { code: 'PermissionDenied', detail: 'Missing capability.' }),
      )

      await authFetch('/api/workspaces/w1/admin/jobs')
      await flushMicrotasks()

      expect(getSessionRecoveryState()).toBeNull()
    })

    it('ignores a 401 whose body does not carry a recognized session-invalid code', async () => {
      globalThis.fetch = vi
        .fn()
        .mockResolvedValue(jsonResponse(401, { code: 'SomeOtherThing', detail: 'unrelated' }))

      await authFetch('/api/workspaces/w1/me')
      await flushMicrotasks()

      expect(getSessionRecoveryState()).toBeNull()
    })

    it('reports a dead session on a share-link request like any other (links open for members only)', async () => {
      globalThis.fetch = vi.fn().mockResolvedValue(
        jsonResponse(401, {
          code: 'session_invalid',
          detail: 'gone',
          other_workspaces: [],
        }),
      )

      await authFetch('/api/workspaces/w1/dashboards/d1?share_token=abc123')
      await flushMicrotasks()

      expect(getSessionRecoveryState()?.code).toBe('session_invalid')
    })
  })

  // UX-016 defect (P1): a stale 401 from a request issued under a session
  // that has since been signed out of — and replaced by a different, valid
  // login in the same tab — must not re-arm recovery and tear down the NEW
  // session. `authFetch` captures the session epoch at request-issue time;
  // `bumpAuthEpoch()` is called on sign-out and on a successful login. A
  // response whose captured epoch no longer matches the current one is a
  // stale report and is dropped before it can call `clearAuthState()` or
  // `reportSessionInvalid()`.
  describe('session epoch — stale 401 from a superseded session', () => {
    it('ignores a late typed 401 whose request predates a sign-out + fresh login', async () => {
      // Simulate: request A goes out under session 1 (never resolves yet).
      let resolveFirstResponse: ((response: Response) => void) | undefined
      const firstResponsePromise = new Promise<Response>((resolve) => {
        resolveFirstResponse = resolve
      })
      globalThis.fetch = vi.fn().mockReturnValue(firstResponsePromise)

      const staleRequest = authFetch('/api/workspaces/w1/conversations')

      // Sign-out happens (bumps the epoch)...
      clearAuthState()
      bumpAuthEpoch()

      // ...then a different, valid login succeeds (bumps the epoch again).
      bumpAuthEpoch()
      setAuthenticatedSession({
        user_id: 'user-2',
        workspace_id: 'w2',
        workspace_name: 'Workspace 2',
        user_email: 'someone-else@example.com',
        role: 'member',
        capabilities: ['view_dataset'],
        capabilities_version: 'v-member',
      })

      // The NEW session's live stream/cache state, standing in for what a
      // wrongful recovery transition would tear down.
      const listener = vi.fn()
      const unsubscribe = subscribeSessionRecovery(listener)

      // Only now does the old, slow request A finally resolve with the dead
      // cookie's typed 401.
      resolveFirstResponse?.(
        jsonResponse(401, { code: 'session_invalid', detail: 'gone', other_workspaces: [] }),
      )
      await staleRequest
      await flushMicrotasks()

      expect(getSessionRecoveryState()).toBeNull()
      expect(listener).not.toHaveBeenCalled()

      unsubscribe()
    })

    it('still triggers recovery for a genuine invalidation of the CURRENT session (no sign-out/login in between)', async () => {
      // Same shape, but nothing bumps the epoch between issuing the request
      // and its typed 401 resolving — the guard must not swallow this.
      let resolveResponse: ((response: Response) => void) | undefined
      const responsePromise = new Promise<Response>((resolve) => {
        resolveResponse = resolve
      })
      globalThis.fetch = vi.fn().mockReturnValue(responsePromise)

      const request = authFetch('/api/workspaces/w1/conversations')

      resolveResponse?.(
        jsonResponse(401, { code: 'membership_revoked', detail: 'gone', other_workspaces: [] }),
      )
      await request
      await flushMicrotasks()

      expect(getSessionRecoveryState()?.code).toBe('membership_revoked')
    })
  })
})
