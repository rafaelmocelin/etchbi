import {
  acknowledgeAccountChange,
  announceAccountChange,
  getAccountChange,
} from '@/features/auth/accountChange'
import { getSessionRecoveryState, reportSessionInvalid, resetSessionRecovery } from '@/lib/sessionRecovery'

afterEach(() => {
  acknowledgeAccountChange()
  resetSessionRecovery()
})

describe('account change holder', () => {
  it('survives session recovery and is cleared only by acknowledgement', () => {
    announceAccountChange({ kind: 'authenticator_enabled', backupCodes: ['aaaa-1111'] })

    reportSessionInvalid({ code: 'session_invalid' })
    resetSessionRecovery()

    expect(getAccountChange()).toEqual({ kind: 'authenticator_enabled', backupCodes: ['aaaa-1111'] })
    expect(getSessionRecoveryState()).toBeNull()
    acknowledgeAccountChange()
    expect(getAccountChange()).toBeNull()
  })

  it('does not let a later notice replace backup codes that are not yet saved', () => {
    announceAccountChange({ kind: 'authenticator_enabled', backupCodes: ['aaaa-1111'] })
    announceAccountChange({ kind: 'password_changed' })

    expect(getAccountChange()).toMatchObject({ kind: 'authenticator_enabled' })
  })

  it('keeps the codes out of browser storage', () => {
    const setItem = vi.spyOn(Storage.prototype, 'setItem')
    announceAccountChange({ kind: 'authenticator_enabled', backupCodes: ['aaaa-1111'] })
    expect(setItem).not.toHaveBeenCalled()
    setItem.mockRestore()
  })
})
