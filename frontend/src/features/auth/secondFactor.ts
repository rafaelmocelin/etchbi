/**
 * The second step of sign-in, shared by the sign-in form and the existing-account
 * invitation. Kept apart from `api.ts` so a test that replaces that module still
 * gets the same error code.
 */
export const LAST_BACKUP = 'AUTH_LAST_BACKUP'

export function authenticatorPause(response: Response): string | undefined {
  if (response.headers.get('X-EtchBI-Limit') !== 'authenticator') return undefined
  const seconds = Number(response.headers.get('Retry-After'))
  const hours = Math.ceil(seconds / 3600)
  const wait = hours > 0 && hours <= 24
    ? `Try again in about ${hours} ${hours === 1 ? 'hour' : 'hours'}.`
    : 'Try again later.'
  return `Too many incorrect authenticator codes. Use a backup code now. ${wait}`
}

export const SECOND_FACTOR_REQUIRED = 'AUTH_SECOND_FACTOR_REQUIRED'

/** The server's `detail` for a correct password that still needs a code. */
export const SECOND_FACTOR_DETAIL = 'second_factor_required'

export const SECOND_FACTOR_PROMPT =
  'Enter the code from your authenticator app, or one of your single-use backup codes.'

export const INVALID_SECOND_FACTOR_MESSAGE =
  'The password or code did not work. Check both and try again.'

/**
 * Authenticator apps group digits and backup codes are often pasted with spaces;
 * whitespace is never part of a code. Passwords, by contrast, are never trimmed.
 */
export function normalizeCode(raw: string): string {
  return raw.replace(/\s+/g, '')
}

export function isSecondFactorRequired(error: unknown): boolean {
  return (
    typeof error === 'object' &&
    error !== null &&
    'code' in error &&
    (error as { code: unknown }).code === SECOND_FACTOR_REQUIRED
  )
}
