import { diagnoseConnection } from '@/features/connections/connectionDiagnosis'
import { grantRequest } from '@/features/connections/connectionEngine'

describe('diagnoseConnection', () => {
  it('names an auth failure with the offending user and database', () => {
    const result = diagnoseConnection({
      health: 'auth_failed',
      error_detail: 'FATAL 28P01: password authentication failed for user "etchbi_ro"',
      username: 'etchbi_ro',
      database_name: 'gold',
    })

    expect(result.tone).toBe('bad')
    expect(result.headline).toBe('The host answered, but rejected these credentials')
    expect(result.detail).toBe("Usually the password rotated, or etchbi_ro isn't granted on database gold.")
    expect(result.driverError).toBe('FATAL 28P01: password authentication failed for user "etchbi_ro"')
    expect(result.actions).toEqual([{ id: 'reenter-password', label: 'Re-enter password' }])
  })

  it('degrades the auth-failure detail gracefully when user/database are unknown', () => {
    expect(diagnoseConnection({ health: 'auth_failed' }).detail).toBe(
      'Usually the password rotated, or the role is missing a grant.',
    )
    expect(diagnoseConnection({ health: 'auth_failed', username: 'etchbi_ro' }).detail).toBe(
      "Usually the password rotated, or etchbi_ro isn't granted the right privileges.",
    )
    expect(diagnoseConnection({ health: 'auth_failed', database_name: 'gold' }).detail).toBe(
      "Usually the password rotated, or the role isn't granted on database gold.",
    )
  })

  it('gives the host/port/firewall reading for an unreachable host', () => {
    const result = diagnoseConnection({
      health: 'unreachable',
      error_detail: 'connection refused',
    })

    expect(result.tone).toBe('bad')
    expect(result.headline).toBe('Could not connect to PostgreSQL')
    expect(result.detail).toMatch(/host and port/i)
    expect(result.detail).toMatch(/firewall/i)
    expect(result.driverError).toBe('connection refused')
    expect(result.actions).toEqual([])
  })

  it('shows missing SELECT even for a reachable PostgreSQL server', () => {
    const result = diagnoseConnection({ health: 'ok', error_code: 'missing_select_privilege' })
    expect(result.headline).toBe('No readable tables or views')
    expect(result.detail).toContain('PostgreSQL')
    expect(result.tone).toBe('warn')
  })

  it('offers the grant-SQL fix for a read-write role', () => {
    const result = diagnoseConnection({ health: 'read_write' })

    expect(result.tone).toBe('warn')
    expect(result.headline).toBe('This role can write — read-only required')
    expect(result.actions).toEqual([{ id: 'copy-grant-sql', label: 'Copy grant SQL' }])
  })

  it('reports an untested connection without inventing a driver error', () => {
    const result = diagnoseConnection({ health: 'untested' })

    expect(result.tone).toBe('warn')
    expect(result.headline).toBe('Not tested yet')
    expect(result.driverError).toBeNull()
    expect(result.actions).toEqual([])
  })

  it('builds the healthy headline and detail from real signals only', () => {
    const result = diagnoseConnection({
      health: 'ok',
      latency_ms: 118,
      server_version: '15.4',
      is_read_only: true,
      table_count: 39,
      readable_schemas: ['gold', 'public', 'silver'],
    })

    expect(result.tone).toBe('ok')
    expect(result.headline).toBe('Connected — 39 tables readable')
    expect(result.detail).toBe('Handshake 118ms · PostgreSQL 15.4 · read-only verified · gold, public, silver')
    expect(result.driverError).toBeNull()
    expect(result.actions).toEqual([])
  })

  it('uses singular "table" for a count of exactly one', () => {
    expect(diagnoseConnection({ health: 'ok', table_count: 1 }).headline).toBe(
      'Connected — 1 table readable',
    )
  })

  it('never fabricates a table count when none was given', () => {
    expect(diagnoseConnection({ health: 'ok' }).headline).toBe('Connected')
  })

  it('drops the schema clause when readable_schemas is missing or empty, never claiming zero', () => {
    expect(diagnoseConnection({ health: 'ok', latency_ms: 10 }).detail).toBe('Handshake 10ms')
    expect(diagnoseConnection({ health: 'ok', latency_ms: 10, readable_schemas: [] }).detail).toBe(
      'Handshake 10ms',
    )
  })

  it('treats slow the same as ok for tone and copy shape', () => {
    const result = diagnoseConnection({ health: 'slow', latency_ms: 1400, table_count: 4 })
    expect(result.tone).toBe('ok')
    expect(result.headline).toBe('Connected — 4 tables readable')
  })
})

it.each(['postgresql', 'starrocks'] as const)('uses the existing %s reader only when grants are missing', (engine) => {
  const account = { engine, database_name: 'gold', username: 'analyst' }
  expect(grantRequest(account, 'missing_select')).toEqual({
    databaseName: 'gold', engine, roleName: 'analyst', existingReader: true,
  })
  expect(grantRequest(account, 'read_write')).toEqual({
    databaseName: 'gold', engine, roleName: 'etchbi_readonly',
  })
})
