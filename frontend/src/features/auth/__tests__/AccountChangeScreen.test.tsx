import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { AccountChangeScreen } from '@/features/auth/AccountChangeScreen'

const CODES = ['aaaa-1111', 'bbbb-2222', 'cccc-3333']

afterEach(() => {
  vi.restoreAllMocks()
})

describe('AccountChangeScreen', () => {
  it('holds the way out of backup codes until they are confirmed saved', async () => {
    const onContinue = vi.fn()
    render(
      <AccountChangeScreen
        change={{ kind: 'authenticator_enabled', backupCodes: CODES }}
        onContinue={onContinue}
      />,
    )

    expect(screen.getByRole('heading', { name: 'Save your backup codes' })).toHaveFocus()
    expect(screen.getByRole('list', { name: 'Backup codes' }).children).toHaveLength(3)
    expect(screen.getByText(/every sign-in and assistant connection/i)).toBeVisible()
    const proceed = screen.getByRole('button', { name: 'Continue to sign in' })
    expect(proceed).toBeDisabled()

    await userEvent.click(screen.getByRole('checkbox', { name: /saved these backup codes/i }))
    await userEvent.click(proceed)

    expect(onContinue).toHaveBeenCalledTimes(1)
  })

  it('warns before the tab is closed while codes are unsaved, and stops once saved', async () => {
    render(
      <AccountChangeScreen
        change={{ kind: 'authenticator_enabled', backupCodes: CODES }}
        onContinue={vi.fn()}
      />,
    )
    const unload = () => {
      const event = new Event('beforeunload', { cancelable: true })
      window.dispatchEvent(event)
      return event.defaultPrevented
    }
    expect(unload()).toBe(true)

    await userEvent.click(screen.getByRole('checkbox', { name: /saved these backup codes/i }))
    expect(unload()).toBe(false)
  })

  it('copies the codes to the clipboard only when asked', async () => {
    const user = userEvent.setup()
    render(
      <AccountChangeScreen
        change={{ kind: 'authenticator_enabled', backupCodes: CODES }}
        onContinue={vi.fn()}
      />,
    )
    await user.click(screen.getByRole('button', { name: 'Copy codes' }))

    expect(await navigator.clipboard.readText()).toBe(CODES.join('\n'))
    expect(screen.getByText(/Copied/)).toBeVisible()
  })

  it('writes nothing to browser storage', async () => {
    const local = vi.spyOn(Storage.prototype, 'setItem')
    render(
      <AccountChangeScreen
        change={{ kind: 'authenticator_enabled', backupCodes: CODES }}
        onContinue={vi.fn()}
      />,
    )
    await userEvent.click(screen.getByRole('checkbox', { name: /saved these backup codes/i }))
    expect(local).not.toHaveBeenCalled()
  })

  it.each([
    [{ kind: 'password_changed' as const }, 'Password changed'],
    [{ kind: 'authenticator_disabled' as const }, 'Authenticator turned off'],
  ])('needs no confirmation when there are no codes (%o)', async (change, heading) => {
    const onContinue = vi.fn()
    render(<AccountChangeScreen change={change} onContinue={onContinue} />)

    expect(screen.getByRole('heading', { name: heading })).toBeVisible()
    expect(screen.queryByRole('list', { name: 'Backup codes' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Continue to sign in' }))
    expect(onContinue).toHaveBeenCalled()
  })
})
