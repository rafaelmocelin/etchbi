import { describe, expect, it } from 'vitest'

import {
  connectionUnusableReason,
  datasetsBuiltHereLabel,
  isConnectionUsable,
  readySourceSummary,
  type ConnectionLike,
} from '@/features/configurator/connectionPicker'
import type { ConnectionHealthStatus } from '@/features/configurator/api'

function connection(overrides: Partial<ConnectionLike> = {}): ConnectionLike {
  return { health: 'ok', error_detail: null, ...overrides }
}

describe('isConnectionUsable', () => {
  it.each<ConnectionHealthStatus>(['ok', 'slow', 'untested'])('treats %s as usable', (health) => {
    expect(isConnectionUsable(connection({ health }))).toBe(true)
  })

  it.each<ConnectionHealthStatus>(['unreachable', 'auth_failed', 'read_write', 'missing_select'])(
    'treats %s as unusable',
    (health) => {
      expect(isConnectionUsable(connection({ health }))).toBe(false)
    },
  )
})

describe('connectionUnusableReason', () => {
  it('prefers the real driver error when present', () => {
    const reason = connectionUnusableReason(
      connection({ health: 'auth_failed', error_detail: 'password authentication failed' }),
    )
    expect(reason).toBe('password authentication failed — fix it to use this source')
  })

  it('falls back to a health-derived reason when there is no error detail', () => {
    expect(connectionUnusableReason(connection({ health: 'unreachable', error_detail: null }))).toBe(
      "Can't reach this host — fix it to use this source",
    )
    expect(connectionUnusableReason(connection({ health: 'auth_failed', error_detail: null }))).toBe(
      'Credentials were rejected — fix it to use this source',
    )
    expect(connectionUnusableReason(connection({ health: 'read_write', error_detail: null }))).toBe(
      'Not a read-only role — fix it to use this source',
    )
  })

  it('falls back when error_detail is only whitespace', () => {
    expect(
      connectionUnusableReason(connection({ health: 'unreachable', error_detail: '   ' })),
    ).toBe("Can't reach this host — fix it to use this source")
  })
})

describe('readySourceSummary', () => {
  it('reports no connections yet', () => {
    expect(readySourceSummary([])).toBe('No connections yet.')
  })

  it('reports every connection ready, pluralized', () => {
    expect(readySourceSummary([connection(), connection()])).toBe('2 connections are ready.')
  })

  it('uses singular phrasing for exactly one usable connection', () => {
    expect(readySourceSummary([connection()])).toBe('1 connection is ready.')
  })

  it('is honest when some connections are unusable', () => {
    const summary = readySourceSummary([
      connection(),
      connection(),
      connection({ health: 'unreachable' }),
    ])
    expect(summary).toBe('2 of 3 connections are ready.')
  })

  it('still uses "connection is" phrasing for a single-connection workspace that is down', () => {
    expect(readySourceSummary([connection({ health: 'auth_failed' })])).toBe('0 of 1 connection is ready.')
  })
})

describe('datasetsBuiltHereLabel', () => {
  it('handles zero', () => {
    expect(datasetsBuiltHereLabel(0)).toBe('No datasets built here yet')
  })

  it('is singular for one', () => {
    expect(datasetsBuiltHereLabel(1)).toBe('1 dataset built here')
  })

  it('is plural for more than one', () => {
    expect(datasetsBuiltHereLabel(6)).toBe('6 datasets built here')
  })
})
