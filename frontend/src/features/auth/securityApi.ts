/**
 * Account security: password change, optional authenticator, and password reset.
 *
 * Every body goes in JSON and never in a URL. Nothing here reads or writes
 * browser storage, and no value is logged. A change that succeeds ends every
 * sign-in and assistant connection for the account, so callers announce it with
 * `announceAccountChange` (see `accountChange.ts`) rather than keep using the session.
 */
import { AuthApiError } from '@/features/auth/api'
import { throttledAttemptsMessage } from '@/features/auth/passwordPolicy'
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

export interface SecurityStatus {
  mfa_enabled: boolean
  backup_codes_remaining: number
}

/** Local setup material. `uri` is rendered as a QR code on this device only. */
export interface Enrollment {
  secret: string
  uri: string
}

export const RESET_INVALID_MESSAGE =
  'That reset code is not valid, or it has expired. Ask the person who runs this installation for a new one.'

interface Rejections {
  /** Shown for 422. Server text is never used: it may repeat what was sent. */
  rejected: string
  /** Shown when a credential fails without a second-factor prompt. */
  invalid: string
}

const GENERIC_FAILURE = 'Could not complete that request. Try again.'

function post(path: string, body: unknown, signedIn = true): Promise<Response> {
  const init: RequestInit = {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  }
  return signedIn ? authFetch(path, init) : fetch(path, { ...init, credentials: 'include' })
}

async function readOutcome<T>(response: Response, copy: Rejections): Promise<T | undefined> {
  if (response.status === 429) {
    throw new AuthApiError(
      'AUTH_THROTTLED',
      authenticatorPause(response) ?? throttledAttemptsMessage(response.headers.get('Retry-After')),
      429,
    )
  }
  if (response.status === 422) {
    throw new AuthApiError('AUTH_REJECTED', copy.rejected, 422)
  }
  if (response.status === 409) {
    throw new AuthApiError(
      'AUTH_SECURITY_CONFLICT',
      'Setup expired or your settings changed. Close Account security and open it again.',
      409,
    )
  }
  // Public sign-in returns 401. Re-authentication inside a valid session uses 403.
  if (response.status === 401 || response.status === 403) {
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
      throw new AuthApiError(SECOND_FACTOR_REQUIRED, SECOND_FACTOR_PROMPT, response.status)
    }
    throw new AuthApiError('AUTH_INVALID_CREDENTIALS', copy.invalid, response.status)
  }
  if (!response.ok) {
    throw new AuthApiError('AUTH_API_ERROR', GENERIC_FAILURE, response.status)
  }
  if (response.status === 204) return undefined
  try {
    return (await response.json()) as T
  } catch {
    // The server accepted the request, so the outcome is unknown to this page.
    throw new AuthApiError('AUTH_RESPONSE_UNREADABLE', GENERIC_FAILURE, response.status)
  }
}

export async function getSecurityStatus(): Promise<SecurityStatus> {
  const response = await authFetch('/api/auth/security')
  const status = await readOutcome<SecurityStatus>(response, {
    rejected: GENERIC_FAILURE,
    invalid: GENERIC_FAILURE,
  })
  if (!status) throw new AuthApiError('AUTH_RESPONSE_UNREADABLE', GENERIC_FAILURE, response.status)
  return status
}

export async function startEnrollment(password: string): Promise<Enrollment> {
  const response = await post('/api/auth/security/enroll', { password })
  const enrollment = await readOutcome<Enrollment>(response, {
    rejected: GENERIC_FAILURE,
    invalid: 'That password did not work. Check it and try again.',
  })
  if (!enrollment) {
    throw new AuthApiError('AUTH_RESPONSE_UNREADABLE', GENERIC_FAILURE, response.status)
  }
  return enrollment
}

/** Success ends every session. The backup codes are shown once and kept by the caller. */
export async function confirmEnrollment(password: string, code: string): Promise<string[]> {
  const response = await post('/api/auth/security/confirm', {
    password,
    code: normalizeCode(code),
  })
  const body = await readOutcome<{ backup_codes: string[] }>(response, {
    rejected: INVALID_SECOND_FACTOR_MESSAGE,
    invalid:
      'The password or code did not work. Check both and try again. If the key is more than ten minutes old, start again.',
  })
  if (!body || !Array.isArray(body.backup_codes)) {
    throw new AuthApiError('AUTH_RESPONSE_UNREADABLE', GENERIC_FAILURE, response.status)
  }
  return body.backup_codes
}

export async function replaceBackupCodes(
  email: string,
  password: string,
  code: string,
): Promise<string[]> {
  const response = await post(
    '/api/auth/security/replace-backup-codes',
    { email, password, code: normalizeCode(code) },
    false,
  )
  const body = await readOutcome<{ backup_codes: string[] }>(response, {
    rejected: INVALID_SECOND_FACTOR_MESSAGE,
    invalid: INVALID_SECOND_FACTOR_MESSAGE,
  })
  if (!body || !Array.isArray(body.backup_codes) || !body.backup_codes.length) {
    throw new AuthApiError('AUTH_RESPONSE_UNREADABLE', GENERIC_FAILURE, response.status)
  }
  return body.backup_codes
}

export async function disableSecondFactor(password: string, code: string): Promise<void> {
  const response = await post('/api/auth/security/disable', {
    password,
    code: normalizeCode(code),
  })
  await readOutcome<null>(response, {
    rejected: INVALID_SECOND_FACTOR_MESSAGE,
    invalid: INVALID_SECOND_FACTOR_MESSAGE,
  })
}

export async function changePassword(
  password: string,
  newPassword: string,
  code?: string,
): Promise<void> {
  const sentCode = code !== undefined && normalizeCode(code) !== ''
  const response = await post('/api/auth/security/password', {
    password,
    new_password: newPassword,
    ...(sentCode && code ? { code: normalizeCode(code) } : {}),
  })
  await readOutcome<null>(response, {
    rejected: 'The new password was not accepted. Use at least 12 characters.',
    invalid: sentCode
      ? INVALID_SECOND_FACTOR_MESSAGE
      : 'That password did not work. Check it and try again.',
  })
}

/** Public: the visitor has no session. Resets the password only; any second factor stays. */
export async function resetPassword(
  email: string,
  resetCode: string,
  newPassword: string,
): Promise<void> {
  const response = await post(
    '/api/auth/reset-password',
    { email, reset_code: normalizeCode(resetCode), new_password: newPassword },
    false,
  )
  await readOutcome<null>(response, {
    rejected:
      'Check the email and reset code. The new password needs at least 12 characters.',
    invalid: RESET_INVALID_MESSAGE,
  })
}
