import { existsSync, readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

/**
 * Credentials for the optional configured browser suite.
 *
 * Real process env always wins; this only fills in what is absent, and it
 * never overwrites a value that is already set.
 */
const thisDir = path.dirname(fileURLToPath(import.meta.url))
const repoRoot = path.resolve(thisDir, '../..')

let loaded = false

export function loadGateEnv(): void {
  if (loaded) return
  loaded = true
  const envPath = path.join(repoRoot, '.env')
  if (!existsSync(envPath)) return
  for (const rawLine of readFileSync(envPath, 'utf8').split('\n')) {
    const line = rawLine.trim()
    if (!line || line.startsWith('#')) continue
    const eq = line.indexOf('=')
    if (eq <= 0) continue
    const key = line.slice(0, eq).trim()
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) continue
    if (process.env[key] !== undefined) continue
    let value = line.slice(eq + 1).trim()
    if (
      (value.startsWith('"') && value.endsWith('"')) ||
      (value.startsWith("'") && value.endsWith("'"))
    ) {
      value = value.slice(1, -1)
    }
    process.env[key] = value
  }
}

/** Where the signed-in browser state produced by `auth.setup.ts` is cached. */
export const STORAGE_STATE = path.join(thisDir, 'artifacts/.auth/gate-user.json')

export interface GateCredentials {
  email: string
  password: string
}

/**
 * The sign-in credentials, or `null` when the gate has not been given any.
 *
 * Returning `null` rather than throwing lets `auth.setup.ts` own the single,
 * explicit failure message — see the comment there for why that matters.
 */
export function gateCredentials(): GateCredentials | null {
  loadGateEnv()
  const email = process.env.ETCHBI_E2E_EMAIL
  const password = process.env.ETCHBI_E2E_PASSWORD
  if (!email || !password) return null
  return { email, password }
}

export const MISSING_CREDENTIALS_MESSAGE = [
  'The browser gate has no sign-in credentials, so it cannot reach any product surface.',
  '',
  'Set both of these (repo-root gitignored .env, or the environment):',
  '  ETCHBI_E2E_EMAIL     — a workspace member who can see the seeded gold.daily_conversion dataset',
  '  ETCHBI_E2E_PASSWORD  — that member’s password',
  '',
  'The account must be an ADMIN of that workspace: the gate drives /admin/jobs.',
  '',
  'This is NOT a product failure and NOT a stale selector. Until this run has a',
  'session, every spec lands on the login page and times out identically.',
].join('\n')
