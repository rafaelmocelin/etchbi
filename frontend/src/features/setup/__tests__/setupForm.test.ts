import {
  EMPTY_SETUP_FORM,
  MIN_PASSWORD_LENGTH,
  hasSetupErrors,
  modelStepIsNeeded,
  providerIsUsable,
  setupFailureMessage,
  setupRequestFrom,
  shouldLeaveSetupForLogin,
  shouldRedirectLoginToSetup,
  validateSetupForm,
  type SetupFormValues,
} from '@/features/setup/setupForm'

const VALID: SetupFormValues = {
  workspaceName: 'Acme Analytics',
  displayName: 'Ada Admin',
  email: 'ada@example.com',
  password: 'correct horse battery',
  confirmPassword: 'correct horse battery',
}

describe('validateSetupForm', () => {
  it('accepts a complete account', () => {
    expect(validateSetupForm(VALID)).toEqual({})
    expect(hasSetupErrors(validateSetupForm(VALID))).toBe(false)
  })

  it('asks for every field when the form is empty', () => {
    const errors = validateSetupForm(EMPTY_SETUP_FORM)

    expect(errors).toEqual({
      workspaceName: 'Enter a workspace name.',
      displayName: 'Enter your name.',
      email: 'Enter an email address.',
      password: 'Enter a password.',
      confirmPassword: 'Enter the password again.',
    })
  })

  it('treats a whitespace-only name as empty', () => {
    const errors = validateSetupForm({ ...VALID, workspaceName: '   ', displayName: '  ' })

    expect(errors.workspaceName).toBe('Enter a workspace name.')
    expect(errors.displayName).toBe('Enter your name.')
  })

  it('rejects a password one character short of the minimum', () => {
    const short = 'a'.repeat(MIN_PASSWORD_LENGTH - 1)
    const errors = validateSetupForm({ ...VALID, password: short, confirmPassword: short })

    expect(errors.password).toBe('Use at least 12 characters for the password.')
  })

  it('accepts a password of exactly the minimum length', () => {
    const exact = 'a'.repeat(MIN_PASSWORD_LENGTH)
    const errors = validateSetupForm({ ...VALID, password: exact, confirmPassword: exact })

    expect(errors.password).toBeUndefined()
  })

  it('reports a mismatch on the confirmation only', () => {
    const errors = validateSetupForm({ ...VALID, confirmPassword: 'correct horse batterz' })

    expect(errors).toEqual({ confirmPassword: "The passwords don't match." })
  })

  it('asks for the confirmation when it is blank', () => {
    const errors = validateSetupForm({ ...VALID, confirmPassword: '' })

    expect(errors.confirmPassword).toBe('Enter the password again.')
  })

  it('rejects an email without a domain part', () => {
    const errors = validateSetupForm({ ...VALID, email: 'ada@localhost' })

    expect(errors.email).toBe('Enter an email address that looks right, like name@example.com.')
  })
})

describe('setupRequestFrom', () => {
  it('trims names and email, and sends the password as typed', () => {
    const request = setupRequestFrom({
      ...VALID,
      workspaceName: '  Acme Analytics ',
      displayName: ' Ada Admin',
      email: ' ada@example.com ',
      password: ' spaced password ',
      confirmPassword: ' spaced password ',
    })

    expect(request).toEqual({
      workspace_name: 'Acme Analytics',
      display_name: 'Ada Admin',
      email: 'ada@example.com',
      password: ' spaced password ',
    })
  })
})

describe('setupFailureMessage', () => {
  it('shows the server text when the server sent one', () => {
    expect(setupFailureMessage(409, 'EtchBI is already set up.')).toBe('EtchBI is already set up.')
    expect(setupFailureMessage(422, 'Password must be at least 12 characters.')).toBe(
      'Password must be at least 12 characters.',
    )
  })

  it('falls back to plain copy for a bare 409', () => {
    expect(setupFailureMessage(409, null)).toBe('EtchBI is already set up. Sign in instead.')
  })

  it('falls back to plain copy for a bare 422', () => {
    expect(setupFailureMessage(422, null)).toBe('Check the fields and try again.')
  })

  it('treats a blank detail as no detail', () => {
    expect(setupFailureMessage(422, '   ')).toBe('Check the fields and try again.')
  })

  it('uses the generic copy for any other failure, including no response', () => {
    expect(setupFailureMessage(500, null)).toBe("Couldn't create the admin account. Try again.")
    expect(setupFailureMessage(null, null)).toBe("Couldn't create the admin account. Try again.")
  })
})

describe('redirects', () => {
  it('sends login to setup only when setup is needed', () => {
    expect(shouldRedirectLoginToSetup({ needs_setup: true })).toBe(true)
    expect(shouldRedirectLoginToSetup({ needs_setup: false })).toBe(false)
    expect(shouldRedirectLoginToSetup(null)).toBe(false)
  })

  it('leaves setup for login once setup is done and the visitor has not started', () => {
    expect(shouldLeaveSetupForLogin({ needs_setup: false }, false)).toBe(true)
  })

  it('does not leave setup while setup is still needed', () => {
    expect(shouldLeaveSetupForLogin({ needs_setup: true }, false)).toBe(false)
  })

  it('does not leave setup for a visitor who has already submitted the account', () => {
    expect(shouldLeaveSetupForLogin({ needs_setup: false }, true)).toBe(false)
  })
})

describe('model step', () => {
  const base = { has_secret: false, auth_mode: 'api_key' as const }

  it('is usable with a saved key', () => {
    expect(providerIsUsable({ ...base, has_secret: true })).toBe(true)
  })

  it('is not usable with an API key auth mode and no saved key', () => {
    expect(providerIsUsable(base)).toBe(false)
    expect(modelStepIsNeeded(base)).toBe(true)
  })

  it('is usable with an auth mode that needs no secret', () => {
    expect(providerIsUsable({ has_secret: false, auth_mode: 'none' })).toBe(true)
    expect(providerIsUsable({ has_secret: false, auth_mode: 'aws_role' })).toBe(true)
    expect(modelStepIsNeeded({ has_secret: false, auth_mode: 'aws_role' })).toBe(false)
  })

  it('needs AWS keys to be saved before it is usable', () => {
    expect(providerIsUsable({ has_secret: false, auth_mode: 'aws_keys' })).toBe(false)
    expect(providerIsUsable({ has_secret: true, auth_mode: 'aws_keys' })).toBe(true)
  })
})
