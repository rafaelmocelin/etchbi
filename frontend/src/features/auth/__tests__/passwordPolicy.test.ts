import {
  newPasswordError,
  newPasswordPairErrors,
  throttledAttemptsMessage,
  throttledMessage,
} from '@/features/auth/passwordPolicy'

const TOO_SHORT = 'Use at least 12 characters for the password.'

describe('newPasswordError', () => {
  it('counts Unicode code points, not UTF-16 units', () => {
    // Each key is two UTF-16 units and one code point.
    expect('🔑'.repeat(11)).toHaveLength(22)
    expect(newPasswordError('🔑'.repeat(11))).toBe(TOO_SHORT)
    expect(newPasswordError('🔑'.repeat(12))).toBeUndefined()
  })

  it('does not normalize combining marks', () => {
    expect(newPasswordError('e\u0301'.repeat(6))).toBeUndefined()
  })

  it('counts leading, trailing and repeated spaces', () => {
    expect(newPasswordError('  abcdefgh  ')).toBeUndefined()
    expect(newPasswordError(' '.repeat(12))).toBeUndefined()
    expect(newPasswordError(' '.repeat(11))).toBe(TOO_SHORT)
  })

  it('asks for a password when there is none', () => {
    expect(newPasswordError('')).toBe('Enter a password.')
  })
})

describe('throttledMessage', () => {
  it('quotes positive whole seconds', () => {
    expect(throttledMessage('1')).toBe(
      'Too many password attempts. Wait 1 second, then try again.',
    )
    expect(throttledMessage('42')).toBe(
      'Too many password attempts. Wait 42 seconds, then try again.',
    )
  })

  it.each([null, '', '0', '-5', '1.5', 'soon', '9'.repeat(320), 'Wed, 21 Oct 2026 07:28:00 GMT'])(
    'gives no number for %j',
    (header) => {
      expect(throttledMessage(header)).toBe(
        'Too many password attempts. Wait a moment, then try again.',
      )
    },
  )
})

describe('newPasswordPairErrors', () => {
  it('reports the password rule first, then a mismatch, compared exactly', () => {
    expect(newPasswordPairErrors('short', 'short')).toEqual({ password: TOO_SHORT })
    expect(newPasswordPairErrors('twelve chars!', 'twelve chars! ')).toEqual({
      confirm: 'The two passwords do not match.',
    })
    expect(newPasswordPairErrors('twelve chars!', 'twelve chars!')).toEqual({})
  })
})

describe('throttledAttemptsMessage', () => {
  it('quotes whole seconds only and stays generic about what was attempted', () => {
    expect(throttledAttemptsMessage('1')).toBe('Too many attempts. Wait 1 second, then try again.')
    expect(throttledAttemptsMessage('-3')).toBe('Too many attempts. Wait a moment, then try again.')
    expect(throttledAttemptsMessage(null)).toBe('Too many attempts. Wait a moment, then try again.')
  })
})
