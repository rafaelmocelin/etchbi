/**
 * Pure logic for the first-run setup page: account validation, the request
 * body, the step rules, and the redirect decisions. No React and no fetch
 * here; `SetupPage` and `LoginPage` only render what this module decides.
 */
import { MIN_PASSWORD_LENGTH, newPasswordError } from '@/features/auth/passwordPolicy'
import type { SetupRequest, SetupStatus } from '@/features/setup/api'
import { needsSecret } from '@/features/workspace-settings/modelProviderForm'
import type { ModelProviderResponse } from '@/features/workspace-settings/api'

export { MIN_PASSWORD_LENGTH }

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/

export interface SetupFormValues {
  workspaceName: string
  displayName: string
  email: string
  password: string
  confirmPassword: string
}

export type SetupFormField = keyof SetupFormValues
export type SetupFormErrors = Partial<Record<SetupFormField, string>>

export const EMPTY_SETUP_FORM: SetupFormValues = {
  workspaceName: '',
  displayName: '',
  email: '',
  password: '',
  confirmPassword: '',
}

/**
 * Client checks only, so a request the server would refuse is not sent. The
 * server stays the authority: its 422 text is shown when it disagrees.
 */
export function validateSetupForm(values: SetupFormValues): SetupFormErrors {
  const errors: SetupFormErrors = {}

  if (values.workspaceName.trim() === '') {
    errors.workspaceName = 'Enter a workspace name.'
  }
  if (values.displayName.trim() === '') {
    errors.displayName = 'Enter your name.'
  }

  const email = values.email.trim()
  if (email === '') {
    errors.email = 'Enter an email address.'
  } else if (!EMAIL_PATTERN.test(email)) {
    errors.email = 'Enter an email address that looks right, like name@example.com.'
  }

  const passwordError = newPasswordError(values.password)
  if (passwordError !== undefined) errors.password = passwordError

  if (values.confirmPassword === '') {
    errors.confirmPassword = 'Enter the password again.'
  } else if (values.confirmPassword !== values.password) {
    errors.confirmPassword = "The passwords don't match."
  }

  return errors
}

export function hasSetupErrors(errors: SetupFormErrors): boolean {
  return Object.keys(errors).length > 0
}

/** The POST body. Names and email are trimmed; the password is sent as typed. */
export function setupRequestFrom(values: SetupFormValues): SetupRequest {
  return {
    workspace_name: values.workspaceName.trim(),
    display_name: values.displayName.trim(),
    email: values.email.trim(),
    password: values.password,
  }
}

/**
 * The text for a failed create. The server's own text wins whenever it sent
 * one, unless it repeats the submitted password; the fallbacks cover a bare
 * status (or a body that was not JSON).
 */
export function setupFailureMessage(
  status: number | null,
  detail: string | null,
  password = '',
): string {
  const repeatsPassword = password !== '' && detail !== null && detail.includes(password)
  if (detail !== null && detail.trim() !== '' && !repeatsPassword) return detail
  if (status === 409) return 'EtchBI is already set up. Sign in instead.'
  if (status === 422) return 'Check the fields and try again.'
  return "Couldn't create the admin account. Try again."
}

// --- Steps and redirects ----------------------------------------------------

export type SetupStep = 'account' | 'model'

/**
 * `SetupPage` leaves for login only when setup is done and the visitor is not
 * mid-flow. Mid-flow means they have submitted the account form, so a status
 * that now says "set up" is the result of their own create, not a reason to
 * leave.
 */
export function shouldLeaveSetupForLogin(status: SetupStatus, midFlow: boolean): boolean {
  return !status.needs_setup && !midFlow
}

/** `LoginPage` sends the visitor to setup only on a positive `needs_setup`. */
export function shouldRedirectLoginToSetup(status: SetupStatus | null): boolean {
  return status !== null && status.needs_setup
}

/**
 * A provider is usable when a key is saved or its auth mode needs no secret
 * (an open endpoint, or the AWS role / default credential chain).
 */
export function providerIsUsable(
  provider: Pick<ModelProviderResponse, 'has_secret' | 'auth_mode'>,
): boolean {
  return provider.has_secret || !needsSecret(provider.auth_mode)
}

/** Step 2 shows only when the workspace has no usable model yet. */
export function modelStepIsNeeded(
  provider: Pick<ModelProviderResponse, 'has_secret' | 'auth_mode'>,
): boolean {
  return !providerIsUsable(provider)
}
