/**
 * Password rules and copy. The minimum applies to new passwords only (setup and
 * invited new accounts); sign-in and existing accounts are not held to it.
 */
export const MIN_PASSWORD_LENGTH = 12

export const PASSWORD_RULE_HINT = `At least ${MIN_PASSWORD_LENGTH} characters.`

/**
 * Length is counted in Unicode code points, as the server counts it, so an
 * emoji is one and not the two of `String.length`. Nothing is trimmed or
 * normalized: spaces are part of the password.
 */
export function newPasswordError(password: string): string | undefined {
  if (password === '') return 'Enter a password.'
  if (Array.from(password).length < MIN_PASSWORD_LENGTH) {
    return `Use at least ${MIN_PASSWORD_LENGTH} characters for the password.`
  }
  return undefined
}

function waitPhrase(retryAfter: string | null): string {
  const seconds = retryAfter !== null && /^\d+$/.test(retryAfter) ? Number(retryAfter) : 0
  return Number.isSafeInteger(seconds) && seconds > 0
    ? `${seconds} ${seconds === 1 ? 'second' : 'seconds'}`
    : 'a moment'
}

/**
 * Guidance for a throttled password check, from the `Retry-After` header. Only
 * positive whole seconds are quoted; anything else gets no number.
 */
export function throttledMessage(retryAfter: string | null): string {
  return `Too many password attempts. Wait ${waitPhrase(retryAfter)}, then try again.`
}

/** The same guidance where a code or reset code may be the failed attempt. */
export function throttledAttemptsMessage(retryAfter: string | null): string {
  return `Too many attempts. Wait ${waitPhrase(retryAfter)}, then try again.`
}

/**
 * Checks for a new password that is typed twice (reset and password change), where
 * a slip would lock the person out. The confirmation is compared exactly, with no
 * trimming. `confirm` is only checked once the password itself is acceptable.
 */
export function newPasswordPairErrors(
  password: string,
  confirm: string,
): { password?: string; confirm?: string } {
  const passwordProblem = newPasswordError(password)
  if (passwordProblem) return { password: passwordProblem }
  if (confirm !== password) return { confirm: 'The two passwords do not match.' }
  return {}
}
