import type { AuthSession } from '@/features/auth/api'
import { inspectRequest } from '@/lib/capabilityGuard'
import {
  isSessionInvalidCode,
  reportSessionInvalid,
  type OtherWorkspace,
} from '@/lib/sessionRecovery'

const USER_HEADER = 'x-user-id'
const WORKSPACE_HEADER = 'x-workspace-id'
const DEFAULT_WORKSPACE_ID = '00000000-0000-0000-0000-000000000001'

let activeSession: AuthSession | null = null
let bootstrapAuthEnabled = false

// UX-016 defect fix (P1): a session "generation" counter. Ordinary fetch()
// calls — unlike SSE clients — are never cancelled, so a slow request issued
// under a since-dead cookie can resolve with a typed 401 *after* the user
// has signed out and a completely different, valid login has succeeded in
// the same tab. Without a generation tag, that late 401 re-arms recovery
// over the NEW session and `abortAllSSEClients()` / the dataset-cache clear
// (both global, not session-scoped) tear down its live streams and cache.
//
// `authFetch` captures the epoch at the moment the request is issued;
// `bumpAuthEpoch()` is called on sign-out and on a successful login (see
// `App.tsx`'s `handleLogout`, `handleSessionRecoverySignOut`, and
// `handleLogin`). A 401 whose captured epoch no longer matches the current
// one names a request that has been superseded — it is dropped before it
// can call `clearAuthState()` or `reportSessionInvalid()`.
//
// Direction chosen deliberately: the guard only fires when we have positive
// proof of staleness (an epoch bump happened after the request was issued).
// Nothing bumps the epoch just because a session_invalid 401 was *seen* —
// only an explicit sign-out or a fresh login does. That means a genuine,
// still-current-session invalidation (the common case: no sign-out has
// happened yet) always has a matching epoch and is never swallowed. Erring
// the other way — treating every 401 as suspect until independently
// reconfirmed — would risk exactly the failure this module exists to avoid
// elsewhere: a real revocation going unreported.
let authEpoch = 0

export function getAuthEpoch(): number {
  return authEpoch
}

export function bumpAuthEpoch(): number {
  authEpoch += 1
  return authEpoch
}

/**
 * The session-aware fetch wrapper nearly every request in the app goes
 * through — every feature's `api.ts` module, plus every SSE stream via
 * `createSSEClient(..., { fetcher: authFetch })`. That makes it the seam for
 * UX-016: on a typed `session_invalid` / `membership_revoked` /
 * `workspace_unavailable` 401 (see backend/shared/errors.py's
 * `SessionInvalidError`), it reports to the central recovery coordinator
 * (`@/lib/sessionRecovery`) instead of leaving each caller to render its own
 * page-local error. Only a signed-in session check can also return an
 * untyped 401 when another tab has already cleared the cookie. A capability
 * denial never ends a session.
 *
 * Share-link requests are not excluded: a share link opens only for a signed-in
 * member (ADR 0011), so its 401 is an ordinary dead session and recovers like
 * any other.
 *
 * Bootstrap and sign-in use plain fetch. An initial visitor with no
 * session should see the login page without a recovery message.
 */
export async function authFetch(
  input: RequestInfo | URL,
  init: RequestInit = {},
): Promise<Response> {
  const requestEpoch = authEpoch

  // UX-006 Slice D — development-time drift detection only. Never blocks, never
  // runs in a production build, and never substitutes for the server's own
  // authorization. See `@/lib/capabilityGuard`.
  if (import.meta.env.DEV) {
    inspectRequest(
      init instanceof Object && 'method' in init && init.method ? init.method : 'GET',
      input instanceof Request ? input.url : input.toString(),
    )
  }

  const response = await fetch(input, {
    ...init,
    credentials: init.credentials ?? 'include',
    headers: buildAuthHeaders(input, init.headers),
  })

  if (response.status === 401) {
    const sessionCheck = input === '/api/auth/session'
    const invalidation = reportSessionInvalidation(response.clone(), requestEpoch, sessionCheck)
    if (sessionCheck) await invalidation
  }

  return response
}

async function reportSessionInvalidation(
  response: Response,
  requestEpoch: number,
  sessionCheck: boolean,
): Promise<void> {
  const body: { code?: unknown; other_workspaces?: unknown } | null =
    await response.json().catch(() => null)
  const code = typeof body?.code === 'string' && isSessionInvalidCode(body.code) ? body.code : null
  if (!code && !sessionCheck) return

  if (requestEpoch !== authEpoch) {
    // Stale: this request was issued under a session generation that no
    // longer exists in this tab (a sign-out and/or a fresh login happened
    // while it was in flight). Acting on it now — clearing auth state,
    // aborting streams, wiping caches — would tear down whatever session is
    // current. Drop it.
    return
  }

  clearAuthState()
  reportSessionInvalid({
    code: code ?? 'session_invalid',
    other_workspaces: Array.isArray(body?.other_workspaces)
      ? (body.other_workspaces as OtherWorkspace[])
      : undefined,
  })
}

function buildAuthHeaders(
  input: RequestInfo | URL,
  headers: HeadersInit | undefined,
): Headers {
  const merged = new Headers(input instanceof Request ? input.headers : undefined)
  new Headers(headers).forEach((value, key) => {
    merged.set(key, value)
  })
  const userId = import.meta.env.VITE_BOOTSTRAP_USER_ID
  const workspaceId = import.meta.env.VITE_BOOTSTRAP_WORKSPACE_ID

  if (bootstrapAuthEnabled && userId && workspaceId) {
    merged.set(USER_HEADER, userId)
    merged.set(WORKSPACE_HEADER, workspaceId)
  }

  return merged
}

export function setAuthenticatedSession(session: AuthSession): void {
  activeSession = session
  bootstrapAuthEnabled = false
}

export function clearAuthState(): void {
  activeSession = null
  bootstrapAuthEnabled = false
}

export function enableBootstrapAuth(): void {
  bootstrapAuthEnabled = true
  activeSession = null
}

export function hasBootstrapAuth(): boolean {
  return Boolean(
    import.meta.env.VITE_BOOTSTRAP_USER_ID &&
      import.meta.env.VITE_BOOTSTRAP_WORKSPACE_ID,
  )
}

export function getActiveWorkspaceId(): string {
  if (activeSession) {
    return activeSession.workspace_id
  }
  return import.meta.env.VITE_BOOTSTRAP_WORKSPACE_ID ?? DEFAULT_WORKSPACE_ID
}
