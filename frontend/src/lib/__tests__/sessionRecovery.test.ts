import { getDatasetContextCache } from '@/lib/datasetContextCache'
import {
  getSessionRecoveryState,
  loginReturnPath,
  reportSessionInvalid,
  resetSessionRecovery,
  sanitizeIntendedPath,
  subscribeSessionRecovery,
} from '@/lib/sessionRecovery'
import { createSSEClient } from '@/lib/sseClient'

afterEach(() => {
  resetSessionRecovery()
  getDatasetContextCache().clear()
})

describe('loginReturnPath', () => {
  const session = { user_id: 'u1', workspace_id: 'w1' }
  const target = '/datasets/orders/reports/review?view=published'
  const recovery = { redirectTo: target, returnUser: 'u1', returnWorkspace: 'w1' }

  it('keeps ordinary signed-out links and safe links for the original account', () => {
    expect(loginReturnPath({ redirectTo: target }, session)).toBe(target)
    expect(loginReturnPath(recovery, session)).toBe(target)
    expect(loginReturnPath({ ...recovery, redirectTo: '//external.example' }, session)).toBeNull()
  })

  it.each([null, { ...session, workspace_id: 'w2' }, { ...session, user_id: 'u2' }])(
    'leaves the old page behind for a different sign-in %o',
    (other) => expect(loginReturnPath(recovery, other)).toBeNull(),
  )
})

describe('sanitizeIntendedPath', () => {
  it('keeps a plain relative path with a query string and hash', () => {
    expect(sanitizeIntendedPath('/datasets/abc/settings?x=1#semantic')).toBe(
      '/datasets/abc/settings?x=1#semantic',
    )
  })

  it.each([
    ['absolute http url', 'http://evil.com/x'],
    ['absolute https url', 'https://evil.com'],
    ['protocol-relative host', '//evil.com/x'],
    ['backslash protocol-relative host', '/\\evil.com'],
    ['javascript scheme (no leading slash)', 'javascript:alert(1)'],
    ['embedded scheme', '/redirect?to=http://evil.com'],
    ['empty string', ''],
    ['no leading slash', 'relative/no-leading-slash'],
    ['whitespace', '/has space'],
  ])('rejects %s: %j', (_label, raw) => {
    expect(sanitizeIntendedPath(raw)).toBeNull()
  })

  it.each([null, undefined])('rejects non-string input: %j', (raw) => {
    expect(sanitizeIntendedPath(raw)).toBeNull()
  })
})

describe('reportSessionInvalid', () => {
  it('ignores a code outside the typed session-invalid contract', () => {
    reportSessionInvalid({ code: 'PermissionDenied' })
    expect(getSessionRecoveryState()).toBeNull()
  })

  it('records the code, other workspaces, and a sanitized intended path', () => {
    reportSessionInvalid(
      {
        code: 'membership_revoked',
        other_workspaces: [{ workspace_id: 'w2', workspace_name: 'Beta', role: 'member' }],
      },
      '/datasets/abc/chat',
    )

    expect(getSessionRecoveryState()).toEqual({
      code: 'membership_revoked',
      otherWorkspaces: [{ workspace_id: 'w2', workspace_name: 'Beta', role: 'member' }],
      intendedPath: '/datasets/abc/chat',
    })
  })

  it('drops an unsafe intended path but still records the recovery state', () => {
    reportSessionInvalid({ code: 'session_invalid' }, 'http://evil.com/steal')

    expect(getSessionRecoveryState()).toEqual({
      code: 'session_invalid',
      otherWorkspaces: [],
      intendedPath: null,
    })
  })

  it('produces exactly one notification for repeated reports (the concurrent-request storm case)', () => {
    const listener = vi.fn()
    const unsubscribe = subscribeSessionRecovery(listener)

    reportSessionInvalid({ code: 'membership_revoked' }, '/a')
    reportSessionInvalid({ code: 'session_invalid' }, '/b')
    reportSessionInvalid({ code: 'workspace_unavailable' }, '/c')

    expect(listener).toHaveBeenCalledTimes(1)
    // The first report wins; later ones are no-ops, not overwrites.
    expect(getSessionRecoveryState()?.code).toBe('membership_revoked')
    expect(getSessionRecoveryState()?.intendedPath).toBe('/a')

    unsubscribe()
  })

  it('clears the Workspace-scoped dataset-context cache', () => {
    getDatasetContextCache().set('ds-1', {
      name: 'orders',
      schema_version: 'v1',
      canChat: true,
    })

    reportSessionInvalid({ code: 'session_invalid' })

    expect(getDatasetContextCache().size).toBe(0)
  })

  it('aborts an open SSE stream', async () => {
    let capturedSignal: AbortSignal | undefined
    const fetcher = vi.fn((_url: RequestInfo | URL, init?: RequestInit) => {
      capturedSignal = init?.signal ?? undefined
      return new Promise<Response>(() => {
        // never resolves — simulates an in-flight stream
      })
    })

    createSSEClient('/api/workspaces/w/conversations/c/messages', () => {}, {
      fetcher,
    })

    expect(capturedSignal?.aborted).toBe(false)

    reportSessionInvalid({ code: 'session_invalid' })

    expect(capturedSignal?.aborted).toBe(true)
  })
})

describe('resetSessionRecovery', () => {
  it('allows a fresh report after resetting', () => {
    reportSessionInvalid({ code: 'session_invalid' })
    expect(getSessionRecoveryState()).not.toBeNull()

    resetSessionRecovery()
    expect(getSessionRecoveryState()).toBeNull()

    reportSessionInvalid({ code: 'membership_revoked' })
    expect(getSessionRecoveryState()?.code).toBe('membership_revoked')
  })
})
