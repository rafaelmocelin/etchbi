/**
 * Connection diagnosis — the plain-language reading of a health/test
 * outcome, shared by the add-connection page (comp 1b/1c) and the
 * connections index row's inline failure explanation (comp 1a).
 *
 * `health` is already the backend's own classification
 * (`backend/query/connection_health.py::classify`) — auth failure, network
 * error, read-write role, or reachable — so it is the primary dispatch here.
 * A database can report a reachable account that has no readable tables.
 */

import type { ConnectionEngine, ConnectionHealthStatus } from './api'
import { databaseSettings, engineLabel } from './connectionEngine'

export interface ConnectionDiagnosisInput {
  health: ConnectionHealthStatus
  engine?: ConnectionEngine
  error_code?: string | null
  error_detail?: string | null
  is_read_only?: boolean | null
  latency_ms?: number | null
  server_version?: string | null
  table_count?: number | null
  readable_schemas?: readonly string[] | null
  /** The role being tested/connected as — only used to word the auth-failure
   * detail line. Omit when unknown rather than guessing. */
  username?: string | null
  /** The target database — same role as `username` above. */
  database_name?: string | null
}

export type ConnectionDiagnosisTone = 'ok' | 'bad' | 'warn'

export type ConnectionDiagnosisActionId = 'reenter-password' | 'copy-grant-sql'

export interface ConnectionDiagnosisAction {
  id: ConnectionDiagnosisActionId
  label: string
}

export interface ConnectionDiagnosis {
  tone: ConnectionDiagnosisTone
  headline: string
  /** Plain-language reading. Empty string when there's nothing more to add
   * beyond the headline. */
  detail: string
  /** The verbatim driver error, rendered separately (dark mono block) —
   * `null` whenever there is nothing to quote (healthy, or never tested). */
  driverError: string | null
  actions: ConnectionDiagnosisAction[]
}

function pluralCount(count: number, singular: string, pluralForm = `${singular}s`): string {
  return `${count} ${count === 1 ? singular : pluralForm}`
}

function authFailedDetail(username: string | null, databaseName: string | null): string {
  if (username && databaseName) {
    return `Usually the password rotated, or ${username} isn't granted on database ${databaseName}.`
  }
  if (username) {
    return `Usually the password rotated, or ${username} isn't granted the right privileges.`
  }
  if (databaseName) {
    return `Usually the password rotated, or the role isn't granted on database ${databaseName}.`
  }
  return 'Usually the password rotated, or the role is missing a grant.'
}

function healthyDetail(input: ConnectionDiagnosisInput): string {
  const facts: string[] = []
  if (input.latency_ms != null) facts.push(`Handshake ${input.latency_ms}ms`)
  if (input.server_version) facts.push(`${engineLabel(input.engine)} ${input.server_version}`)
  if (input.is_read_only) facts.push('read-only verified')

  // Never claim schema visibility we weren't actually given — an empty or
  // missing list just drops the clause, it never reads as "no schemas".
  const schemas = (input.readable_schemas ?? []).filter((schema) => schema.trim() !== '')
  if (schemas.length > 0) facts.push(schemas.join(', '))

  return facts.join(' · ')
}

function healthyHeadline(tableCount: number | null | undefined): string {
  if (tableCount == null) return 'Connected'
  return `Connected — ${pluralCount(tableCount, 'table')} readable`
}

/** Given a health/test outcome, the tone, headline, detail, driver error and
 * available fix actions to render — never inventing a cause the data doesn't
 * support. */
export function diagnoseConnection(input: ConnectionDiagnosisInput): ConnectionDiagnosis {
  const driverError = input.error_detail ?? null

  if (input.health === 'missing_select' || input.error_code === 'missing_select_privilege') {
    return {
      tone: 'warn',
      headline: 'No readable tables or views',
      detail: databaseSettings(input.engine).select_help,
      driverError: null,
      actions: [{ id: 'copy-grant-sql', label: 'Copy grant SQL' }],
    }
  }

  switch (input.health) {
    case 'auth_failed':
      return {
        tone: 'bad',
        headline: 'The host answered, but rejected these credentials',
        detail: authFailedDetail(input.username?.trim() || null, input.database_name?.trim() || null),
        driverError,
        actions: [{ id: 'reenter-password', label: 'Re-enter password' }],
      }

    case 'unreachable':
      return {
        tone: 'bad',
        headline: `Could not connect to ${engineLabel(input.engine)}`,
        detail: databaseSettings(input.engine).connection_help,
        driverError,
        actions: [],
      }

    case 'read_write':
      return {
        tone: 'warn',
        headline: 'This role can write — read-only required',
        detail:
          "EtchBI only ever reads, but a writable role means a bad query plan can't be ruled out by policy.",
        driverError,
        actions: [{ id: 'copy-grant-sql', label: 'Copy grant SQL' }],
      }

    case 'untested':
      return {
        tone: 'warn',
        headline: 'Not tested yet',
        detail: 'Run a test to see whether EtchBI can reach this database.',
        driverError: null,
        actions: [],
      }

    case 'ok':
    case 'slow':
      return {
        tone: 'ok',
        headline: healthyHeadline(input.table_count),
        detail: healthyDetail(input),
        driverError: null,
        actions: [],
      }

    default:
      // Defensive only — ConnectionHealthStatus is a closed union, so this is
      // unreachable through the type system. Kept as a genuinely neutral
      // fallback (never a guessed cause) rather than omitted, since this
      // function may be handed loosely-typed data from JSON.
      return {
        tone: 'bad',
        headline: 'Could not verify this connection',
        detail: '',
        driverError,
        actions: [],
      }
  }
}
