import {
  AuthApiError,
  AuthResponseUnreadableError,
  type AuthSession,
} from '@/features/auth/api'
import {
  destinationValidationPath,
  performWorkspaceSwitch,
  resolveSwitchDestination,
  workspaceSwitchErrorCopy,
  type PerformWorkspaceSwitchDeps,
} from '@/lib/workspaceSwitch'

describe('workspaceSwitchErrorCopy', () => {
  it('maps known WorkspaceSwitchDenied codes to a clear message', () => {
    expect(workspaceSwitchErrorCopy('membership_revoked')).toBe(
      "You're no longer a member of that workspace.",
    )
    expect(workspaceSwitchErrorCopy('workspace_unavailable')).toBe(
      'That workspace is no longer available.',
    )
  })

  it('falls back to a generic retry message for anything else', () => {
    expect(workspaceSwitchErrorCopy('server-error')).toBe("Couldn't switch workspaces. Try again.")
    expect(workspaceSwitchErrorCopy('unknown')).toBe("Couldn't switch workspaces. Try again.")
  })
})

const SESSION: AuthSession = {
  user_id: 'user-1',
  workspace_id: 'workspace-b',
  workspace_name: 'Workspace B',
  user_email: 'admin@example.com',
  role: 'admin',
  capabilities: ['view_dataset', 'view_connections', 'chat_dataset'],
  capabilities_version: 'v1',
}

function okJsonResponse(body: unknown): Response {
  return {
    ok: true,
    json: vi.fn().mockResolvedValue(body),
  } as unknown as Response
}

function notFoundResponse(): Response {
  return { ok: false, status: 404 } as Response
}

describe('destinationValidationPath', () => {
  it('returns null for routes with no Workspace-scoped entity id', () => {
    expect(destinationValidationPath('/datasets', 'ws-b')).toBeNull()
    expect(destinationValidationPath('/connections', 'ws-b')).toBeNull()
    expect(destinationValidationPath('/admin/jobs', 'ws-b')).toBeNull()
    expect(destinationValidationPath('/workspace/settings', 'ws-b')).toBeNull()
    expect(destinationValidationPath('/datasets/new', 'ws-b')).toBeNull()
  })

  it('validates a dashboard route against the dashboard endpoint, not the dataset endpoint', () => {
    expect(destinationValidationPath('/datasets/ds-a/dashboards/dash-1', 'ws-b')).toBe(
      '/api/workspaces/ws-b/dashboards/dash-1',
    )
  })

  it('validates a dataset-scoped route (chat/pins/dashboards-list/settings) against the dataset endpoint', () => {
    expect(destinationValidationPath('/datasets/ds-a/conversations', 'ws-b')).toBe(
      '/api/workspaces/ws-b/datasets/ds-a',
    )
    expect(destinationValidationPath('/datasets/ds-a/chat', 'ws-b')).toBe(
      '/api/workspaces/ws-b/datasets/ds-a',
    )
    expect(destinationValidationPath('/datasets/ds-a/settings', 'ws-b')).toBe(
      '/api/workspaces/ws-b/datasets/ds-a',
    )
  })

  it('validates a connection detail route against the connection endpoint', () => {
    expect(destinationValidationPath('/connections/conn-1', 'ws-b')).toBe(
      '/api/workspaces/ws-b/connections/conn-1',
    )
  })
})

describe('resolveSwitchDestination', () => {
  it('keeps a non-entity destination without making a network call', async () => {
    const fetcher = vi.fn()
    const destination = await resolveSwitchDestination('/connections', SESSION, fetcher)
    expect(destination).toBe('/connections')
    expect(fetcher).not.toHaveBeenCalled()
  })

  it('falls back before rendering when the target session cannot use a non-entity route', async () => {
    const fetcher = vi.fn()
    const viewerSession: AuthSession = {
      ...SESSION,
      role: 'viewer',
      capabilities: ['view_dataset', 'dashboard_view'],
    }

    const destination = await resolveSwitchDestination('/admin/jobs', viewerSession, fetcher)

    expect(destination).toBe('/datasets')
    expect(fetcher).not.toHaveBeenCalled()
  })

  it('keeps an entity-scoped destination when it resolves in the target Workspace', async () => {
    const fetcher = vi.fn().mockResolvedValue(okJsonResponse({ can_chat: true }))
    const destination = await resolveSwitchDestination(
      '/datasets/ds-a/chat?foo=bar#composer',
      SESSION,
      fetcher,
    )
    expect(destination).toBe('/datasets/ds-a/chat?foo=bar#composer')
    expect(fetcher).toHaveBeenCalledWith('/api/workspaces/workspace-b/datasets/ds-a')
  })

  it('drops a conversation thread id; the Dataset collection is what exists in the target Workspace', async () => {
    const fetcher = vi.fn().mockResolvedValue(okJsonResponse({ can_chat: true }))
    const destination = await resolveSwitchDestination(
      '/datasets/ds-a/conversations/conv-from-workspace-a',
      SESSION,
      fetcher,
    )
    expect(destination).toBe('/datasets/ds-a/conversations')
    expect(fetcher).toHaveBeenCalledWith('/api/workspaces/workspace-b/datasets/ds-a')
  })

  it('rewrites a legacy chat thread onto the conversations collection', async () => {
    const fetcher = vi.fn().mockResolvedValue(okJsonResponse({ can_chat: true }))
    const destination = await resolveSwitchDestination(
      '/datasets/ds-a/chat/conv-from-workspace-a',
      SESSION,
      fetcher,
    )
    expect(destination).toBe('/datasets/ds-a/conversations')
  })

  it('falls back when a dataset exists but the target membership has view-only access to it', async () => {
    const fetcher = vi.fn().mockResolvedValue(okJsonResponse({ can_chat: false }))

    const destination = await resolveSwitchDestination('/datasets/ds-a/chat', SESSION, fetcher)

    expect(destination).toBe('/datasets')
  })

  it('falls back when a target Dashboard belongs to a different Dataset than the route names', async () => {
    const fetcher = vi.fn().mockResolvedValue(okJsonResponse({ dataset_id: 'ds-b' }))
    const dashboardSession: AuthSession = {
      ...SESSION,
      capabilities: [...SESSION.capabilities, 'dashboard_view'],
    }

    const destination = await resolveSwitchDestination(
      '/datasets/ds-a/dashboards/dash-1',
      dashboardSession,
      fetcher,
    )

    expect(destination).toBe('/datasets')
    expect(fetcher).toHaveBeenCalledWith('/api/workspaces/workspace-b/dashboards/dash-1')
  })

  it('falls back to the Datasets index when the entity does not resolve in the target Workspace', async () => {
    const fetcher = vi.fn().mockResolvedValue(notFoundResponse())
    const destination = await resolveSwitchDestination('/datasets/ds-a/chat', SESSION, fetcher)
    expect(destination).toBe('/datasets')
  })

  it('falls back to the Datasets index on a network failure rather than guessing', async () => {
    const fetcher = vi.fn().mockRejectedValue(new Error('network down'))
    const destination = await resolveSwitchDestination('/datasets/ds-a/chat', SESSION, fetcher)
    expect(destination).toBe('/datasets')
  })
})

function makeDeps(
  overrides: Partial<PerformWorkspaceSwitchDeps> = {},
): PerformWorkspaceSwitchDeps {
  return {
    switchWorkspace: vi.fn().mockResolvedValue(SESSION),
    abortAllSSEClients: vi.fn(),
    clearDatasetContextCache: vi.fn(),
    setAuthenticatedSession: vi.fn(),
    bumpAuthEpoch: vi.fn().mockReturnValue(1),
    resolveDestination: vi.fn().mockResolvedValue('/datasets'),
    rehydrateSession: vi.fn(),
    navigate: vi.fn(),
    currentPath: '/datasets',
    // Only exercised on the "switchWorkspace rejected with something other
    // than a genuine denial" path (see the resync describe block below) —
    // every other test never calls this, and asserts that directly.
    loadSession: vi.fn().mockResolvedValue(null),
    ...overrides,
  }
}

describe('performWorkspaceSwitch', () => {
  it('authorizes the destination before the target session can render it', async () => {
    const order: string[] = []
    const deps = makeDeps({
      setAuthenticatedSession: vi.fn(() => order.push('setAuthenticatedSession')),
      bumpAuthEpoch: vi.fn(() => {
        order.push('bumpAuthEpoch')
        return 1
      }),
      abortAllSSEClients: vi.fn(() => order.push('abortAllSSEClients')),
      clearDatasetContextCache: vi.fn(() => order.push('clearDatasetContextCache')),
      rehydrateSession: vi.fn(() => order.push('rehydrateSession')),
      resolveDestination: vi.fn(async () => {
        order.push('resolveDestination')
        return '/datasets'
      }),
      navigate: vi.fn(() => order.push('navigate')),
    })

    const result = await performWorkspaceSwitch('workspace-b', deps)

    expect(result).toEqual({ ok: true, session: SESSION })
    expect(order).toEqual([
      'setAuthenticatedSession',
      'bumpAuthEpoch',
      'abortAllSSEClients',
      'clearDatasetContextCache',
      'resolveDestination',
      'rehydrateSession',
      'navigate',
    ])
  })

  it('passes the resolved target session to resolveDestination', async () => {
    const deps = makeDeps()
    await performWorkspaceSwitch('workspace-b', deps)
    expect(deps.resolveDestination).toHaveBeenCalledWith('/datasets', SESSION)
  })

  it('does not rehydrate the target session while destination validation is pending', async () => {
    let finishResolution!: (path: string) => void
    const destination = new Promise<string>((resolve) => {
      finishResolution = resolve
    })
    const deps = makeDeps({ resolveDestination: vi.fn(() => destination) })

    const switching = performWorkspaceSwitch('workspace-b', deps)
    await vi.waitFor(() => expect(deps.resolveDestination).toHaveBeenCalled())

    expect(deps.rehydrateSession).not.toHaveBeenCalled()
    expect(deps.navigate).not.toHaveBeenCalled()

    finishResolution('/datasets')
    await switching

    expect(deps.rehydrateSession).toHaveBeenCalledWith(SESSION)
    expect(deps.navigate).toHaveBeenCalledWith('/datasets')
  })

  it('navigates to whatever resolveDestination decided', async () => {
    const deps = makeDeps({ resolveDestination: vi.fn().mockResolvedValue('/datasets/ds-x/chat') })
    await performWorkspaceSwitch('workspace-b', deps)
    expect(deps.navigate).toHaveBeenCalledWith('/datasets/ds-x/chat')
  })

  it('runs NONE of the teardown/rehydrate/route steps when the switch itself is rejected', async () => {
    // A genuine WorkspaceSwitchDenied (membership_revoked/workspace_unavailable,
    // 403/404) surfaces through `readJson` as an `AuthApiError` — the backend
    // only calls `set_session_cookie` on a successful (2xx) response, so this
    // specific error type is the proof the cookie was never rotated.
    const error = new AuthApiError('membership_revoked', 'WorkspaceSwitchDenied', 403)
    const deps = makeDeps({ switchWorkspace: vi.fn().mockRejectedValue(error) })

    const result = await performWorkspaceSwitch('workspace-b', deps)

    expect(result).toEqual({ ok: false, error })
    expect(deps.setAuthenticatedSession).not.toHaveBeenCalled()
    expect(deps.bumpAuthEpoch).not.toHaveBeenCalled()
    expect(deps.abortAllSSEClients).not.toHaveBeenCalled()
    expect(deps.clearDatasetContextCache).not.toHaveBeenCalled()
    expect(deps.rehydrateSession).not.toHaveBeenCalled()
    expect(deps.navigate).not.toHaveBeenCalled()
    // A provable denial never even asks the server what's true — there is
    // nothing to resync, the cookie is known not to have moved.
    expect(deps.loadSession).not.toHaveBeenCalled()
  })
})

// ── Round 4 P2 follow-up: a successful (2xx) switch response whose BODY
// then fails to read/parse still rotates the cookie server-side (it is set
// before the body is even transmitted) — so a rejection that is NOT a proven
// `AuthApiError` denial can no longer be assumed to mean "nothing happened".
// `performWorkspaceSwitch` must ask the server what's actually true rather
// than trust the stale in-memory session. ──────────────────────────────────

describe('performWorkspaceSwitch — resync after a successful-but-unreadable response', () => {
  it('a typed successful response whose body failed to parse re-syncs from loadSession and reports success once it confirms the target workspace', async () => {
    const unreadableBodyError = new AuthResponseUnreadableError(
      200,
      new SyntaxError('Unexpected end of JSON input'),
    )
    const order: string[] = []
    const deps = makeDeps({
      switchWorkspace: vi.fn().mockRejectedValue(unreadableBodyError),
      loadSession: vi.fn(async () => {
        order.push('loadSession')
        return SESSION // SESSION.workspace_id === 'workspace-b', the target
      }),
      setAuthenticatedSession: vi.fn(() => order.push('setAuthenticatedSession')),
      bumpAuthEpoch: vi.fn(() => {
        order.push('bumpAuthEpoch')
        return 1
      }),
      abortAllSSEClients: vi.fn(() => order.push('abortAllSSEClients')),
      clearDatasetContextCache: vi.fn(() => order.push('clearDatasetContextCache')),
      rehydrateSession: vi.fn(() => order.push('rehydrateSession')),
      resolveDestination: vi.fn(async () => {
        order.push('resolveDestination')
        return '/datasets'
      }),
      navigate: vi.fn(() => order.push('navigate')),
    })

    const result = await performWorkspaceSwitch('workspace-b', deps)

    // The truth (confirmed via loadSession) is that the switch DID take —
    // report success with the server's own session, not the unreadable
    // response's failure.
    expect(result).toEqual({ ok: true, session: SESSION })
    expect(deps.setAuthenticatedSession).toHaveBeenCalledWith(SESSION)
    expect(deps.rehydrateSession).toHaveBeenCalledWith(SESSION)
    expect(deps.resolveDestination).toHaveBeenCalledWith('/datasets', SESSION)
    expect(deps.navigate).toHaveBeenCalledWith('/datasets')
    expect(order).toEqual([
      'loadSession',
      'setAuthenticatedSession',
      'bumpAuthEpoch',
      'abortAllSSEClients',
      'clearDatasetContextCache',
      'resolveDestination',
      'rehydrateSession',
      'navigate',
    ])
  })

  it('a request failure before response headers leaves the current session untouched without a resync request', async () => {
    const networkError = new TypeError('Failed to fetch')
    const deps = makeDeps({
      switchWorkspace: vi.fn().mockRejectedValue(networkError),
      // If this were called it would misleadingly make the operation look
      // successful, so this assertion proves the failure phase — not the
      // eventual session value — decides whether resync is allowed.
      loadSession: vi.fn().mockResolvedValue(SESSION),
    })

    const result = await performWorkspaceSwitch('workspace-b', deps)

    expect(result).toEqual({ ok: false, error: networkError })
    expect(deps.loadSession).not.toHaveBeenCalled()
    expect(deps.setAuthenticatedSession).not.toHaveBeenCalled()
    expect(deps.bumpAuthEpoch).not.toHaveBeenCalled()
    expect(deps.abortAllSSEClients).not.toHaveBeenCalled()
    expect(deps.clearDatasetContextCache).not.toHaveBeenCalled()
    expect(deps.rehydrateSession).not.toHaveBeenCalled()
    expect(deps.navigate).not.toHaveBeenCalled()
  })

  it('does not touch session/caches/shell when the resynced session does not confirm the target workspace', async () => {
    const unreadableBodyError = new AuthResponseUnreadableError(
      200,
      new TypeError('network error while reading body'),
    )
    const staleSession: AuthSession = { ...SESSION, workspace_id: 'workspace-a' }
    const deps = makeDeps({
      switchWorkspace: vi.fn().mockRejectedValue(unreadableBodyError),
      loadSession: vi.fn().mockResolvedValue(staleSession),
    })

    const result = await performWorkspaceSwitch('workspace-b', deps)

    expect(result).toEqual({ ok: false, error: unreadableBodyError })
    expect(deps.setAuthenticatedSession).not.toHaveBeenCalled()
    expect(deps.bumpAuthEpoch).not.toHaveBeenCalled()
    expect(deps.abortAllSSEClients).not.toHaveBeenCalled()
    expect(deps.clearDatasetContextCache).not.toHaveBeenCalled()
    expect(deps.rehydrateSession).not.toHaveBeenCalled()
    expect(deps.navigate).not.toHaveBeenCalled()
  })

  it('does not touch session/caches/shell when loadSession itself comes back empty (no live session at all)', async () => {
    const unreadableBodyError = new AuthResponseUnreadableError(
      200,
      new SyntaxError('Unexpected end of JSON input'),
    )
    const deps = makeDeps({
      switchWorkspace: vi.fn().mockRejectedValue(unreadableBodyError),
      loadSession: vi.fn().mockResolvedValue(null),
    })

    const result = await performWorkspaceSwitch('workspace-b', deps)

    expect(result).toEqual({ ok: false, error: unreadableBodyError })
    expect(deps.setAuthenticatedSession).not.toHaveBeenCalled()
    expect(deps.abortAllSSEClients).not.toHaveBeenCalled()
    expect(deps.navigate).not.toHaveBeenCalled()
  })

  it('does not touch session/caches/shell when loadSession itself rejects', async () => {
    const unreadableBodyError = new AuthResponseUnreadableError(
      200,
      new SyntaxError('Unexpected end of JSON input'),
    )
    const deps = makeDeps({
      switchWorkspace: vi.fn().mockRejectedValue(unreadableBodyError),
      loadSession: vi.fn().mockRejectedValue(new Error('network down')),
    })

    const result = await performWorkspaceSwitch('workspace-b', deps)

    expect(result).toEqual({ ok: false, error: unreadableBodyError })
    expect(deps.setAuthenticatedSession).not.toHaveBeenCalled()
    expect(deps.abortAllSSEClients).not.toHaveBeenCalled()
    expect(deps.navigate).not.toHaveBeenCalled()
  })
})
