import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { AccountSecurityDialog } from '@/features/auth/AccountSecurityDialog'
import { acknowledgeAccountChange, getAccountChange } from '@/features/auth/accountChange'
import { AuthApiError } from '@/features/auth/api'
import * as api from '@/features/auth/securityApi'

vi.mock('@/features/auth/securityApi')

const mocked = vi.mocked(api)
const ENROLLMENT = {
  secret: 'JBSWY3DPEHPK3PXP',
  uri: 'otpauth://totp/EtchBI:member%40example.test?secret=JBSWY3DPEHPK3PXP&issuer=EtchBI',
}
const NEW_PASSWORD = 'a long new password'

beforeEach(() => {
  vi.resetAllMocks()
  acknowledgeAccountChange()
  window.localStorage.clear()
  window.sessionStorage.clear()
  mocked.getSecurityStatus.mockResolvedValue({ mfa_enabled: false, backup_codes_remaining: 0 })
})

afterEach(() => {
  acknowledgeAccountChange()
  vi.restoreAllMocks()
})

async function open() {
  const user = userEvent.setup()
  const close = vi.fn()
  render(<AccountSecurityDialog email="member@example.test" close={close} restoreFocus={vi.fn()} />)
  await screen.findByRole('form', { name: 'Change password' })
  return { user, close }
}

const passwordForm = () => screen.getByRole('form', { name: 'Change password' })

async function fillPasswordForm(user: ReturnType<typeof userEvent.setup>) {
  const form = within(passwordForm())
  await user.type(form.getByLabelText('Current password'), 'old password')
  await user.type(form.getByLabelText('New password'), NEW_PASSWORD)
  await user.type(form.getByLabelText('Confirm new password'), NEW_PASSWORD)
}

describe('loading', () => {
  it('names the account and offers a retry when settings cannot load', async () => {
    mocked.getSecurityStatus.mockRejectedValueOnce(new Error('offline'))
    render(<AccountSecurityDialog email="member@example.test" close={vi.fn()} restoreFocus={vi.fn()} />)

    const dialog = screen.getByRole('dialog', { name: 'Account security' })
    expect(dialog).toHaveAccessibleDescription(/member@example\.test/)
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load your security settings.')

    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('form', { name: 'Change password' })).toBeVisible()
  })
})

describe('change password', () => {
  it('warns first, blocks a short or mismatched password, then ends the session', async () => {
    mocked.changePassword.mockResolvedValue(undefined)
    const { user } = await open()
    const form = within(passwordForm())

    expect(form.getByText(/signs you out on every device and disconnects every assistant/i)).toBeVisible()
    expect(form.queryByLabelText('Authenticator or backup code')).toBeNull()

    await user.type(form.getByLabelText('Current password'), 'old password')
    await user.type(form.getByLabelText('New password'), 'short')
    await user.type(form.getByLabelText('Confirm new password'), 'short')
    await user.click(form.getByRole('button', { name: 'Change password' }))
    expect(form.getByText('Use at least 12 characters for the password.')).toBeVisible()
    expect(mocked.changePassword).not.toHaveBeenCalled()

    await user.clear(form.getByLabelText('New password'))
    await user.type(form.getByLabelText('New password'), NEW_PASSWORD)
    await user.click(form.getByRole('button', { name: 'Change password' }))
    expect(form.getByText('The two passwords do not match.')).toBeVisible()
    expect(mocked.changePassword).not.toHaveBeenCalled()

    await user.clear(form.getByLabelText('Confirm new password'))
    await user.type(form.getByLabelText('Confirm new password'), NEW_PASSWORD)
    await user.click(form.getByRole('button', { name: 'Change password' }))

    await waitFor(() => expect(getAccountChange()).toEqual({ kind: 'password_changed' }))
    expect(mocked.changePassword).toHaveBeenCalledWith('old password', NEW_PASSWORD, undefined)
  })

  it('asks for a code when the account has an authenticator and sends it', async () => {
    mocked.getSecurityStatus.mockResolvedValue({ mfa_enabled: true, backup_codes_remaining: 4 })
    mocked.changePassword.mockResolvedValue(undefined)
    const { user } = await open()
    const form = within(passwordForm())

    await fillPasswordForm(user)
    await user.type(form.getByLabelText('Authenticator or backup code'), '123456')
    await user.click(form.getByRole('button', { name: 'Change password' }))

    await waitFor(() =>
      expect(mocked.changePassword).toHaveBeenCalledWith('old password', NEW_PASSWORD, '123456'),
    )
  })

  it('reveals the code field when the server asks for one', async () => {
    mocked.changePassword.mockRejectedValueOnce(
      new AuthApiError('AUTH_SECOND_FACTOR_REQUIRED', 'Enter the code', 401),
    )
    const { user } = await open()
    const form = within(passwordForm())
    await fillPasswordForm(user)
    await user.click(form.getByRole('button', { name: 'Change password' }))

    const code = await form.findByLabelText('Authenticator or backup code')
    await waitFor(() => expect(code).toHaveFocus())
    expect(form.queryByRole('alert')).toBeNull()
    expect(getAccountChange()).toBeNull()
  })

  it.each([
    [401, 'The password or code did not work. Check both and try again.'],
    [422, 'The new password was not accepted. Use at least 12 characters.'],
    [429, 'Too many attempts. Wait 30 seconds, then try again.'],
  ])('shows the %i message, keeps the form and does not end the session', async (status, message) => {
    mocked.getSecurityStatus.mockResolvedValue({ mfa_enabled: true, backup_codes_remaining: 4 })
    mocked.changePassword.mockRejectedValueOnce(new AuthApiError('X', message, status))
    const { user } = await open()
    const form = within(passwordForm())
    await fillPasswordForm(user)
    await user.type(form.getByLabelText('Authenticator or backup code'), '000000')
    await user.click(form.getByRole('button', { name: 'Change password' }))

    expect(await form.findByRole('alert')).toHaveTextContent(message)
    expect(form.getByLabelText('New password')).toHaveValue(NEW_PASSWORD)
    // A wrong code is spent; a throttle did not look at it.
    expect(form.getByLabelText('Authenticator or backup code')).toHaveValue(status === 429 ? '000000' : '')
    expect(getAccountChange()).toBeNull()
  })
})

describe('turn on authenticator', () => {
  async function begin(user: ReturnType<typeof userEvent.setup>) {
    mocked.startEnrollment.mockResolvedValue(ENROLLMENT)
    await user.click(screen.getByRole('button', { name: 'Set up authenticator' }))
    const start = screen.getByRole('form', { name: 'Start authenticator setup' })
    await user.type(within(start).getByLabelText('Current password'), 'old password')
    await user.click(within(start).getByRole('button', { name: 'Continue' }))
    return screen.findByRole('form', { name: 'Turn on authenticator' })
  }

  it('shows a local QR code and the key, warns before confirming, then hands the codes on', async () => {
    mocked.confirmEnrollment.mockResolvedValue(['aaaa-1111', 'bbbb-2222'])
    const { user } = await open()
    const form = within(await begin(user))

    expect(mocked.startEnrollment).toHaveBeenCalledWith('old password')
    expect(form.getByRole('img', { name: /QR code/ })).toBeVisible()
    expect(form.getByLabelText('Setup key')).toHaveTextContent('JBSW Y3DP EHPK 3PXP')
    expect(form.getByText(/expires in ten minutes/i)).toBeVisible()
    expect(form.getByText(/ends every sign-in and assistant connection/i)).toBeVisible()
    expect(form.getByText(/shown once/i)).toBeVisible()
    await waitFor(() => expect(form.getByLabelText('Code from your app')).toHaveFocus())

    await user.type(form.getByLabelText('Code from your app'), '123 456')
    await user.click(form.getByRole('button', { name: 'Turn on authenticator' }))

    await waitFor(() =>
      expect(getAccountChange()).toEqual({
        kind: 'authenticator_enabled',
        backupCodes: ['aaaa-1111', 'bbbb-2222'],
      }),
    )
    expect(mocked.confirmEnrollment).toHaveBeenCalledWith('old password', '123 456')
    // Neither the key nor the codes reach storage.
    expect(JSON.stringify({ ...window.localStorage, ...window.sessionStorage })).not.toMatch(
      /JBSW|aaaa/,
    )
  })

  it('keeps the setup on a wrong code and says so once', async () => {
    mocked.confirmEnrollment.mockRejectedValueOnce(
      new AuthApiError('AUTH_INVALID_CREDENTIALS', 'The password or code did not work.', 401),
    )
    const { user } = await open()
    const form = within(await begin(user))
    await user.type(form.getByLabelText('Code from your app'), '000000')
    await user.click(form.getByRole('button', { name: 'Turn on authenticator' }))

    expect(await form.findByRole('alert')).toHaveTextContent('The password or code did not work.')
    expect(form.getByLabelText('Code from your app')).toHaveValue('')
    expect(form.getByRole('img', { name: /QR code/ })).toBeVisible()
    expect(getAccountChange()).toBeNull()
  })

  it('reports a wrong password at the first step without showing a key', async () => {
    mocked.startEnrollment.mockRejectedValueOnce(
      new AuthApiError('AUTH_INVALID_CREDENTIALS', 'That password did not work. Check it and try again.', 401),
    )
    const { user } = await open()
    await user.click(screen.getByRole('button', { name: 'Set up authenticator' }))
    const start = screen.getByRole('form', { name: 'Start authenticator setup' })
    await user.type(within(start).getByLabelText('Current password'), 'wrong')
    await user.click(within(start).getByRole('button', { name: 'Continue' }))

    expect(await within(start).findByRole('alert')).toHaveTextContent('That password did not work')
    expect(screen.queryByLabelText('Setup key')).toBeNull()
  })

  it('forgets the password and key when setup is cancelled', async () => {
    const { user } = await open()
    const form = within(await begin(user))
    await user.click(form.getByRole('button', { name: 'Cancel' }))

    expect(screen.queryByLabelText('Setup key')).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Set up authenticator' }))
    expect(
      within(screen.getByRole('form', { name: 'Start authenticator setup' })).getByLabelText('Current password'),
    ).toHaveValue('')
  })
})

describe('turn off authenticator', () => {
  beforeEach(() => {
    mocked.getSecurityStatus.mockResolvedValue({ mfa_enabled: true, backup_codes_remaining: 3 })
  })

  it('needs the password and a code, and ends the session', async () => {
    mocked.disableSecondFactor.mockResolvedValue(undefined)
    const { user } = await open()
    expect(screen.getByText('3 backup codes left.')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Set up authenticator' })).toBeNull()

    await user.click(screen.getByRole('button', { name: 'Turn off authenticator' }))
    const form = within(screen.getByRole('form', { name: 'Turn off authenticator' }))
    expect(form.getByText(/signs you out on every device/i)).toBeVisible()
    await user.type(form.getByLabelText('Current password'), 'old password')
    // A backup code works here too, for a lost phone.
    await user.type(form.getByLabelText('Authenticator or backup code'), 'aaaa-1111')
    await user.click(form.getByRole('button', { name: 'Turn off authenticator' }))

    await waitFor(() => expect(getAccountChange()).toEqual({ kind: 'authenticator_disabled' }))
    expect(mocked.disableSecondFactor).toHaveBeenCalledWith('old password', 'aaaa-1111')
  })

  it('shows one generic message when the password or code is wrong', async () => {
    mocked.disableSecondFactor.mockRejectedValueOnce(
      new AuthApiError('AUTH_INVALID_CREDENTIALS', 'The password or code did not work. Check both and try again.', 401),
    )
    const { user } = await open()
    await user.click(screen.getByRole('button', { name: 'Turn off authenticator' }))
    const form = within(screen.getByRole('form', { name: 'Turn off authenticator' }))
    await user.type(form.getByLabelText('Current password'), 'old password')
    await user.type(form.getByLabelText('Authenticator or backup code'), '000000')
    await user.click(form.getByRole('button', { name: 'Turn off authenticator' }))

    expect(await form.findByRole('alert')).toHaveTextContent('The password or code did not work.')
    expect(getAccountChange()).toBeNull()
  })

  it('says when one backup code is left', async () => {
    mocked.getSecurityStatus.mockResolvedValue({ mfa_enabled: true, backup_codes_remaining: 1 })
    await open()
    expect(screen.getByText('1 backup code left.')).toBeVisible()
  })
})
