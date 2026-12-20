import engines from '../../../.cache/database-engines.json'
import type { ConnectionHealthStatus } from '@/lib/connectionHealth'

export type DatabaseEngine = keyof typeof engines
export type ConnectionEngine = DatabaseEngine | 'file'

export const ENGINE_OPTIONS = Object.entries(engines).map(([value, { label }]) => ({ value, label }))

export const DATABASE_CHOICES = new Intl.ListFormat('en', { type: 'disjunction' }).format(
  ENGINE_OPTIONS.map(({ label }) => label),
)

export function engineLabel(engine: ConnectionEngine = 'postgresql'): string {
  return engine === 'file' ? 'File import' : engines[engine].label
}

export function databaseSettings(engine: ConnectionEngine = 'postgresql') {
  // File Datasets use the installed PostgreSQL reader.
  return engines[engine === 'file' ? 'postgresql' : engine]
}

function isDatabaseEngine(value: string): value is DatabaseEngine {
  return Object.hasOwn(engines, value)
}

/** Preserve a custom port and use the new engine's defaults for untouched fields. */
export function changeEngine(current: DatabaseEngine, portText: string, value: string) {
  if (current === value || !isDatabaseEngine(value)) return null
  const next = engines[value]
  const useDefault = !portText.trim() || Number(portText) === engines[current].default_port
  return {
    engine: value,
    tls: next.verified_tls_option,
    portText: useDefault ? String(next.default_port) : portText,
  }
}

/** Restore a reader's access, or suggest a dedicated replacement for a writer. */
export function grantRequest(
  connection: { engine?: ConnectionEngine; database_name: string; username: string },
  health: ConnectionHealthStatus | undefined,
) {
  const existingReader = health === 'missing_select'
  return {
    databaseName: connection.database_name,
    roleName: existingReader ? connection.username : 'etchbi_readonly',
    ...(connection.engine && connection.engine !== 'file' && { engine: connection.engine }),
    ...(existingReader && { existingReader }),
  }
}

export type TlsMode = 'verify_identity' | 'required' | 'disabled'

export interface TlsFields {
  tls?: boolean
  tls_mode?: TlsMode
  tls_ca_pem?: string | null
}

export function tlsFields(engine: ConnectionEngine | undefined, source: TlsFields = {}) {
  const verified = source.tls ?? databaseSettings(engine).verified_tls_option
  if (engine !== 'starrocks') return { tls: verified }
  const mode = source.tls_mode ?? (verified ? 'verify_identity' : 'disabled')
  return {
    tls: mode === 'verify_identity',
    tls_mode: mode,
    tls_ca_pem: mode === 'verify_identity' ? source.tls_ca_pem ?? null : null,
  }
}
