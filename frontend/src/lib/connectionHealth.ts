/** The stored connection and the source picker use the same probe result. */
export type ConnectionHealthStatus =
  | 'ok'
  | 'slow'
  | 'unreachable'
  | 'auth_failed'
  | 'read_write'
  | 'missing_select'
  | 'untested'

export type FailedHealth = Exclude<ConnectionHealthStatus, 'ok' | 'slow' | 'untested'>

export function hasConnectionFailure(health: ConnectionHealthStatus): health is FailedHealth {
  return health !== 'ok' && health !== 'slow' && health !== 'untested'
}
