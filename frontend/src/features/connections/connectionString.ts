/**
 * Connection-string parsing — the pure derivation behind the add-connection
 * page's "paste a connection string" field (comp 1b).
 *
 * Handles the two shapes a Postgres admin is likely to paste: a
 * `postgresql://`/`postgres://` URI, or a libpq `key=value` DSN. Anything
 * else returns `null` rather than guessing — half-filling the form from a
 * misread would be worse than leaving it untouched, since the admin might
 * not notice a wrong field and test/save with silently bad credentials.
 */

import type { CreateConnectionInput } from './api'

import { databaseSettings } from './connectionEngine'

const DEFAULT_PORT = databaseSettings().default_port

/**
 * `null` for unrecognized input. Never returns a partial guess for a string
 * that doesn't actually parse as one of the two supported shapes — see the
 * module doc.
 */
export function parseConnectionString(input: string): Partial<CreateConnectionInput> | null {
  const trimmed = input.trim()
  if (!trimmed) return null

  return parsePostgresUri(trimmed) ?? parseLibpqDsn(trimmed)
}

// ── postgresql:// / postgres:// URIs ────────────────────────────────────────

const POSTGRES_SCHEME = /^postgres(ql)?:\/\//i

function parsePostgresUri(input: string): Partial<CreateConnectionInput> | null {
  if (!POSTGRES_SCHEME.test(input)) return null

  let url: URL
  try {
    url = new URL(input)
  } catch {
    return null
  }
  if (!POSTGRES_SCHEME.test(`${url.protocol}//`)) return null

  const host = stripIpv6Brackets(url.hostname)
  // A URI with no host at all (`postgresql:///dbname`, a unix-socket DSN) has
  // nothing this form's Host field can show — nothing recognizable to fill.
  if (!host) return null

  const result: Partial<CreateConnectionInput> = {
    host,
    port: url.port ? Number(url.port) : DEFAULT_PORT,
  }

  if (url.username) result.username = safeDecode(url.username)
  if (url.password) result.password = safeDecode(url.password)

  const databaseName = safeDecode(url.pathname.replace(/^\//, '').split('/')[0] ?? '')
  if (databaseName) result.database_name = databaseName

  const name = defaultDisplayName(databaseName || null, host)
  if (name) result.name = name

  return result
}

function stripIpv6Brackets(hostname: string): string {
  if (hostname.startsWith('[') && hostname.endsWith(']')) {
    return hostname.slice(1, -1)
  }
  return hostname
}

function safeDecode(value: string): string {
  try {
    return decodeURIComponent(value)
  } catch {
    // A malformed percent-escape shouldn't sink the whole parse — the raw
    // (still-escaped) value is at least visible and editable.
    return value
  }
}

// ── libpq key=value DSNs ────────────────────────────────────────────────────

// Matches `key=value`, where value is either a single-quoted (possibly
// backslash-escaped) run or a bare run of non-whitespace.
const LIBPQ_PAIR = /([A-Za-z_][A-Za-z0-9_]*)=(?:'((?:[^'\\]|\\.)*)'|(\S+))/g

function parseLibpqDsn(input: string): Partial<CreateConnectionInput> | null {
  const map = new Map<string, string>()
  let match: RegExpExecArray | null
  LIBPQ_PAIR.lastIndex = 0
  while ((match = LIBPQ_PAIR.exec(input)) !== null) {
    const key = match[1].toLowerCase()
    const raw = match[2] !== undefined ? match[2].replace(/\\(.)/g, '$1') : match[3]
    map.set(key, raw)
  }

  const host = map.get('host') || map.get('hostaddr') || null
  const port = map.get('port')
  const databaseName = map.get('dbname') || null
  const username = map.get('user') || null
  const password = map.get('password') || null

  // Nothing this form recognizes was present at all — not a DSN we know how
  // to read, so don't half-fill anything from it.
  if (!host && !port && !databaseName && !username && !password) return null

  const result: Partial<CreateConnectionInput> = {}
  if (host) {
    result.host = host
    result.port = DEFAULT_PORT
  }
  if (port) {
    const parsedPort = Number(port)
    if (Number.isFinite(parsedPort)) result.port = parsedPort
  }
  if (databaseName) result.database_name = databaseName
  if (username) result.username = username
  if (password) result.password = password

  const name = defaultDisplayName(databaseName, host)
  if (name) result.name = name

  return result
}

// ── shared ───────────────────────────────────────────────────────────────

/** Prefers the database name (more specific than a shared host), falling
 * back to the host. `null` when neither is known. */
function defaultDisplayName(databaseName: string | null, host: string | null): string | null {
  return databaseName || host || null
}
