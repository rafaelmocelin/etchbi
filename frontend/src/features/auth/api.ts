// UX-004: `revalidateSession`, `listMemberships`, `switchWorkspace` and
// `acceptInvitationAuthenticated` go through `authFetch` (unlike every other
// function in this module) —
// deliberately. `login`/`getInvitation`/`acceptInvitation`/`loadSession` are
// themselves the unauthenticated-capable auth surface and handle their own
// 401s locally (see `authFetch`'s own doc comment for why they're excluded).
// These four, by contrast, ALWAYS require a genuinely live current
// session — `_require_current_session` on the backend — so a 401 from any
// of them is the same recoverable `session_invalid` fact `authFetch` exists
// to catch, not a "no session yet" state to treat as ordinary. A rejected
// SWITCH target is a different, non-401 (403/404) outcome and is unaffected
// by this — see `WorkspaceSwitchDenied` in `backend/shared/errors.py`.
import { MIN_PASSWORD_LENGTH, throttledMessage } from '@/features/auth/passwordPolicy'
import {
  authenticatorPause,
  LAST_BACKUP,
  INVALID_SECOND_FACTOR_MESSAGE,
  SECOND_FACTOR_DETAIL,
  SECOND_FACTOR_PROMPT,
  SECOND_FACTOR_REQUIRED,
  normalizeCode,
} from '@/features/auth/secondFactor'
import { authFetch } from '@/lib/auth'

export interface AuthSession {
  user_id: string
  workspace_id: string
  user_email: string
  // UX-006 Slice A (backend): the session/login/invitations-accept bodies
  // now also carry the active Workspace name, the actor's role, an explicit
  // capability-string set generated from the backend's own capability
  // matrix, and a version marker that changes whenever the effective
  // capability set changes (see backend/auth/session_context.py). Round 2
  // introduced these additively as optional while nothing consumed them;
  // UX-004 plus UX-006 Slices B/C now drive identity, routing, navigation,
  // and actions from them, so the frontend contract is required too. A
  // stale test fixture must fail the TypeScript build instead of silently
  // becoming a fail-closed pseudo-session at runtime.
  workspace_name: string
  role: string
  capabilities: string[]
  capabilities_version: string
}

export interface InvitationDetails {
  workspace_id: string
  workspace_name: string
  email: string
  role: string
  expires_at: string
  account_exists: boolean
}

// UX-004: every Workspace the signed-in User actually belongs to, as
// returned by `GET /api/auth/memberships`. `is_current` marks the one
// backing the caller's active session — never inferred client-side from
// `getActiveWorkspaceId()`, since that value is exactly what a switch is
// about to change.
export interface Membership {
  workspace_id: string
  workspace_name: string
  role: string
  is_current: boolean
}

export interface AcceptInvitationRequest {
  password: string
  displayName?: string
  existingAccount?: boolean
  /** Authenticator or backup code, sent only after the server asked for one. */
  code?: string
}

export class AuthApiError extends Error {
  code: string
  status: number

  constructor(code: string, message: string, status: number) {
    super(message)
    this.name = 'AuthApiError'
    this.code = code
    this.status = status
  }
}

/**
 * The server returned a successful auth response (so response headers —
 * including any rotated session cookie — were already accepted), but the
 * JSON body could not be read. This is intentionally distinct from both a
 * non-2xx `AuthApiError` and a `fetch()` rejection before response headers:
 * Workspace switching must re-sync only for this phase of failure.
 */
export class AuthResponseUnreadableError extends Error {
  readonly status: number

  constructor(status: number, cause: unknown) {
    super('Successful auth response body could not be read.', { cause })
    this.name = 'AuthResponseUnreadableError'
    this.status = status
  }
}

export async function loadSession(): Promise<AuthSession | null> {
  const response = await fetch('/api/auth/session', {
    credentials: 'include',
  })
  if (response.status === 401) {
    return null
  }
  return readJson<AuthSession>(response)
}

/** Re-read an already-authenticated session while preserving UX-016 typed
 * revocation recovery. Bootstrap uses `loadSession`, where a 401 means the
 * visitor is simply signed out; a live-session revalidation is different —
 * its typed 401 must reach the central recovery coordinator. */
export async function revalidateSession(): Promise<AuthSession | null> {
  const response = await authFetch('/api/auth/session')
  if (response.status === 401) {
    return null
  }
  return readJson<AuthSession>(response)
}

export async function login(
  email: string,
  password: string,
  code?: string,
): Promise<AuthSession> {
  const sentCode = code !== undefined && normalizeCode(code) !== ''
  const response = await fetch('/api/auth/login', {
    method: 'POST',
    credentials: 'include',
    headers: {
      'content-type': 'application/json',
    },
    body: JSON.stringify({ email, password, ...(sentCode ? { code: normalizeCode(code) } : {}) }),
  })
  return readPasswordResponse(response, 'Check your details and try again.', sentCode)
}

export async function getInvitation(token: string): Promise<InvitationDetails> {
  const response = await fetch(`/api/auth/invitations/accept?token=${encodeURIComponent(token)}`, {
    credentials: 'include',
  })
  return readJson<InvitationDetails>(response)
}

export async function acceptInvitation(
  token: string,
  request: AcceptInvitationRequest,
): Promise<AuthSession> {
  const sentCode = request.code !== undefined && normalizeCode(request.code) !== ''
  const response = await fetch('/api/auth/invitations/accept', {
    method: 'POST',
    credentials: 'include',
    headers: {
      'content-type': 'application/json',
    },
    body: JSON.stringify({
      token,
      password: request.password,
      ...(sentCode && request.code ? { code: normalizeCode(request.code) } : {}),
      ...(request.displayName ? { display_name: request.displayName } : {}),
      ...(request.existingAccount ? { existing_account: true } : {}),
    }),
  })
  return readPasswordResponse(
    response,
    request.existingAccount
      ? 'Check your details and try again.'
      : `Check your details and try again. A new password needs at least ${MIN_PASSWORD_LENGTH} characters.`,
    sentCode,
  )
}

/** UX-004: every Workspace the caller belongs to, for the account-area
 * Workspace switcher's membership list. */
export async function listMemberships(): Promise<Membership[]> {
  const response = await authFetch('/api/auth/memberships')
  return readJson<Membership[]>(response)
}

/** UX-004: revalidates membership server-side, rotates the signed cookie,
 * and returns the new session in the target Workspace. A rejected target
 * (`WorkspaceSwitchDenied` — 403/404) leaves the caller's current session
 * and cookie untouched; see `backend/api/routes/auth.py::switch_workspace`. */
export async function switchWorkspace(workspaceId: string): Promise<AuthSession> {
  const response = await authFetch('/api/auth/switch-workspace', {
    method: 'POST',
    headers: {
      'content-type': 'application/json',
    },
    body: JSON.stringify({ workspace_id: workspaceId }),
  })
  return readJson<AuthSession>(response)
}

/** UX-004: the signed-in acceptance path. Identity comes from the caller's
 * OWN current session server-side — this body carries only the token,
 * never an email or password. */
export async function acceptInvitationAuthenticated(token: string): Promise<AuthSession> {
  const response = await authFetch('/api/auth/invitations/accept-authenticated', {
    method: 'POST',
    headers: {
      'content-type': 'application/json',
    },
    body: JSON.stringify({ token }),
  })
  return readJson<AuthSession>(response)
}

export async function logout(): Promise<void> {
  const response = await fetch('/api/auth/logout', {
    method: 'POST',
    credentials: 'include',
  })
  if (!response.ok) {
    await readJson<null>(response)
  }
}

/**
 * For the two requests that send a password. A throttle (429) or a rejected body
 * (422) gets our own copy, because server text there may repeat what was sent.
 * Status is checked before the body, so a proxy's non-JSON 429 still says how
 * long to wait.
 *
 * A 401 with `second_factor_required` means the password was right and a code is
 * needed. A verified last backup code prompts recovery. Keep other errors generic.
 */
async function readPasswordResponse(
  response: Response,
  rejectedMessage: string,
  sentCode = false,
): Promise<AuthSession> {
  if (response.status === 429) {
    throw new AuthApiError(
      'AUTH_THROTTLED',
      authenticatorPause(response) ?? throttledMessage(response.headers.get('Retry-After')),
      429,
    )
  }
  if (response.status === 422) {
    throw new AuthApiError('AUTH_REJECTED', rejectedMessage, 422)
  }
  if (response.status === 401) {
    const detail = await response
      .clone()
      .json()
      .then(
        (body: unknown) =>
          typeof body === 'object' && body !== null && 'detail' in body ? body.detail : undefined,
        () => undefined,
      )
    if (detail === 'last_backup_code') {
      throw new AuthApiError(
        LAST_BACKUP,
        'This is your last backup code. Go to Sign in and enter it there to get new codes. Your current code is still valid.',
        response.status,
      )
    }
    if (detail === SECOND_FACTOR_DETAIL) {
      throw new AuthApiError(SECOND_FACTOR_REQUIRED, SECOND_FACTOR_PROMPT, 401)
    }
    if (sentCode) {
      throw new AuthApiError('AUTH_INVALID_CREDENTIALS', INVALID_SECOND_FACTOR_MESSAGE, 401)
    }
  }
  return readJson<AuthSession>(response)
}

async function readJson<T>(response: Response): Promise<T> {
  let body: unknown
  try {
    const text = await response.text()
    if (response.ok && text.length === 0) {
      throw new SyntaxError('Successful auth response body was empty')
    }
    body = text ? (JSON.parse(text) as unknown) : null
  } catch (error) {
    if (response.ok) {
      throw new AuthResponseUnreadableError(response.status, error)
    }
    throw error
  }

  if (!response.ok) {
    const message =
      typeof body === 'object' &&
      body !== null &&
      'detail' in body &&
      typeof body.detail === 'string'
        ? body.detail
        : `Request failed with status ${response.status}`
    const code =
      typeof body === 'object' &&
      body !== null &&
      'code' in body &&
      typeof body.code === 'string'
        ? body.code
        : 'AUTH_API_ERROR'
    throw new AuthApiError(code, message, response.status)
  }

  return body as T
}
