// UX-016 — the single frontend coordinator for a dead session.
//
// `authFetch` (frontend/src/lib/auth.ts) is the one seam nearly every
// request funnels through — every feature's api.ts module and every SSE
// stream (via `createSSEClient(..., { fetcher: authFetch })`) calls it. When
// it sees a 401 carrying one of the backend's typed
// `session_invalid` / `membership_revoked` / `workspace_unavailable` codes
// (see backend/shared/errors.py::SessionInvalidError and
// backend/api/app.py::session_invalid_handler), it reports here instead of
// letting the calling feature render its own page-local error.
//
// This module intentionally has NO import of `@/lib/auth` (that would close
// a cycle, since auth.ts imports this module to report) and no import of
// `@/lib/useDatasetContext` (same reason — that hook imports auth.ts). The
// Workspace-scoped dataset cache lives in the standalone
// `@/lib/datasetContextCache` module for exactly this reason.
import { useSyncExternalStore } from 'react'

import { clearDatasetContextCache } from '@/lib/datasetContextCache'
import { abortAllSSEClients } from '@/lib/sseClient'

export type SessionInvalidCode =
  | 'session_invalid'
  | 'membership_revoked'
  | 'workspace_unavailable'

const SESSION_INVALID_CODES: ReadonlySet<string> = new Set<SessionInvalidCode>([
  'session_invalid',
  'membership_revoked',
  'workspace_unavailable',
])

export function isSessionInvalidCode(code: string): code is SessionInvalidCode {
  return SESSION_INVALID_CODES.has(code)
}

export interface OtherWorkspace {
  workspace_id: string
  workspace_name: string
  role: string
}

export interface SessionRecoveryState {
  code: SessionInvalidCode
  otherWorkspaces: OtherWorkspace[]
  /** Sanitized relative path+search+hash the user was on when the dead session
   * was discovered, for post-recovery navigation — never an absolute URL or
   * anything externally supplied (see `sanitizeIntendedPath`). Null when
   * the current location wasn't safe to preserve. */
  intendedPath: string | null
}

export interface SessionInvalidationPayload {
  code: string
  other_workspaces?: OtherWorkspace[]
}

let state: SessionRecoveryState | null = null
const listeners = new Set<() => void>()

function notify(): void {
  for (const listener of listeners) {
    listener()
  }
}

export function getSessionRecoveryState(): SessionRecoveryState | null {
  return state
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

/** Exposed for tests that need to observe a state transition directly
 * (e.g. asserting concurrent failures produce exactly one notification)
 * without re-rendering a React tree. */
export function subscribeSessionRecovery(listener: () => void): () => void {
  return subscribe(listener)
}

/** Only a same-origin, relative, non-protocol-relative path is preserved.
 * Anything absolute or externally supplied is rejected outright — a recovery
 * flow that navigated wherever a query string told it to would be an
 * open redirect. */
export function sanitizeIntendedPath(raw: string | null | undefined): string | null {
  if (typeof raw !== 'string' || raw.length === 0) {
    return null
  }
  if (!raw.startsWith('/')) {
    return null
  }
  // `//evil.com` and `/\evil.com` are browser-parsed as protocol-relative
  // hosts, not paths.
  if (raw.startsWith('//') || raw.startsWith('/\\')) {
    return null
  }
  if (raw.includes('://')) {
    return null
  }
  if (/\s/.test(raw)) {
    return null
  }
  return raw
}

/** A pasted link has no prior identity. An expired session may resume
 * its page only under the same account and workspace. The server still
 * checks access on every read. */
export function loginReturnPath(
  state: unknown,
  session: { user_id: string; workspace_id: string } | null,
): string | null {
  if (!state || typeof state !== 'object' || !('redirectTo' in state)) return null
  if ('returnUser' in state && state.returnUser !== session?.user_id) return null
  if ('returnWorkspace' in state && state.returnWorkspace !== session?.workspace_id) return null
  return sanitizeIntendedPath(typeof state.redirectTo === 'string' ? state.redirectTo : null)
}

function currentLocation(): string {
  if (typeof window === 'undefined') {
    return ''
  }
  return `${window.location.pathname}${window.location.search}${window.location.hash}`
}

/**
 * Report a request that failed with a typed session-invalid 401. Idempotent
 * by design: the first report wins and runs the recovery side effects
 * (aborting every open SSE stream, clearing Workspace-scoped caches,
 * recording safe intended navigation); N concurrent requests discovering the
 * same dead session produce exactly one state transition, not N.
 *
 * `currentPath` is injectable for tests; production callers rely on the
 * default (`window.location`).
 */
export function reportSessionInvalid(
  payload: SessionInvalidationPayload,
  currentPath: string = currentLocation(),
): void {
  if (state !== null) {
    // Already recovering — later reports are the storm this coordinator
    // exists to collapse, not new information.
    return
  }
  if (!isSessionInvalidCode(payload.code)) {
    return
  }

  state = {
    code: payload.code,
    otherWorkspaces: payload.other_workspaces ?? [],
    intendedPath: sanitizeIntendedPath(currentPath),
  }

  // Order matters: kill in-flight streams and drop caches from other
  // Workspaces before anything re-renders off the new (null) state.
  abortAllSSEClients()
  clearDatasetContextCache()

  notify()
}

/** Called once recovery completes (sign-out finished, or a fresh sign-in
 * lands) so a later session can report again. */
export function resetSessionRecovery(): void {
  if (state === null) {
    return
  }
  state = null
  notify()
}

export function useSessionRecoveryState(): SessionRecoveryState | null {
  return useSyncExternalStore(subscribe, getSessionRecoveryState)
}
