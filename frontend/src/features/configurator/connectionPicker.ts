/**
 * Pure derivations behind step 1's source picker (screen 1d). A broken
 * connection must be visibly unpickable with its reason attached — that
 * judgment (which health states are usable, what the one-line reason says,
 * whether the header copy can honestly say "ready") lives here so
 * `Step1Connection` stays presentational.
 */

import { hasConnectionFailure } from '@/lib/connectionHealth'
import type { ConnectionHealthStatus, ConnectionSummary } from '@/features/configurator/api'

export function directConnections(connections: ConnectionSummary[]): ConnectionSummary[] {
  return connections.filter((connection) => connection.engine !== 'file')
}

export interface ConnectionLike {
  health: ConnectionHealthStatus
  error_detail: string | null
}

/**
 * `slow` and `untested` are still usable — slow just means slow, and
 * untested means never probed, not broken. Only a confirmed failure to
 * connect, authenticate, or hold a read-only role takes a source off the
 * table.
 */
export function isConnectionUsable(connection: ConnectionLike): boolean {
  return !hasConnectionFailure(connection.health)
}

const HEALTH_FALLBACK_REASON: Partial<Record<ConnectionHealthStatus, string>> = {
  unreachable: "Can't reach this host",
  auth_failed: 'Credentials were rejected',
  read_write: 'Not a read-only role',
}

/** One line explaining why a card can't be picked, always ending in the fix. */
export function connectionUnusableReason(connection: ConnectionLike): string {
  if (connection.health === 'missing_select') {
    return 'No readable tables or views. Check access and test the connection again.'
  }
  const cause = connection.error_detail?.trim() || HEALTH_FALLBACK_REASON[connection.health] || 'Unavailable'
  return `${cause} — fix it to use this source`
}

/** "Three connections are ready." / "2 of 3 connections are ready." / "No connections yet." */
export function readySourceSummary(connections: ConnectionLike[]): string {
  const total = connections.length
  if (total === 0) return 'No connections yet.'

  const usable = connections.filter(isConnectionUsable).length
  const noun = total === 1 ? 'connection is' : 'connections are'

  if (usable === total) {
    return `${usable} ${noun} ready.`
  }
  return `${usable} of ${total} ${noun} ready.`
}

/** "6 datasets built here" / "1 dataset built here" / "No datasets built here yet". */
export function datasetsBuiltHereLabel(datasetCount: number): string {
  if (datasetCount === 0) return 'No datasets built here yet'
  return `${datasetCount} ${datasetCount === 1 ? 'dataset' : 'datasets'} built here`
}
