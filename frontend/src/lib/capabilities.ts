/**
 * UX-006 Slice B — the pure capability-policy module.
 *
 * This is the ONE place that decides "does this session grant capability X."
 * Everything downstream (route gating, Sidebar filtering, request
 * suppression) calls through here rather than re-deriving its own notion of
 * who can do what, per the Phase 19 convention of pairing a pure derivation
 * module with presentational components that hold no business logic.
 *
 * UX-006 Slice A item 2 — the vocabulary and the role matrix are no longer
 * hand-kept here. Both are read from `shared/capabilities.json`, the canonical
 * contract that `backend/permissions/resolver.py` owns and that parity tests on
 * BOTH sides hold to the backend's own `Capability` enum and `_MATRIX` (see
 * `backend/permissions/tests/test_capability_contract.py` and this module's
 * own test). That is what closes the acceptance-checklist item "no frontend
 * role-name matrix can drift from backend capability policy".
 *
 * `ALL_CAPABILITIES` stays a literal `as const` list rather than being derived
 * from the artifact: `resolveJsonModule` widens JSON strings to `string`, so a
 * derived array could not produce the `CapabilityString` union that every
 * `hasCapability(...)` call site is type-checked against. The literal is the
 * union's source; the parity test is the detector that keeps it identical to
 * the artifact — the same arrangement `sseClient.ts` uses for
 * `shared/sse-events.json`. Should a session still arrive carrying a string
 * outside the list, it is dropped and reported as a contract mismatch rather
 * than silently counted as a grant.
 */
import sharedCapabilities from '../../../shared/capabilities.json'

export const ALL_CAPABILITIES = [
  'manage_workspace',
  'manage_connections',
  'view_connections',
  'manage_datasets',
  'view_dataset',
  'edit_semantic_layer',
  'view_trace',
  'chat_dataset',
  'pin_create',
  'dashboard_edit',
  'dashboard_view',
  'view_audit_log',
  'view_operations',
  'run_configurator',
] as const

export type CapabilityString = (typeof ALL_CAPABILITIES)[number]

/**
 * The role x capability matrix, straight from the contract. Production code
 * never reads this — a session carries its own explicit `capabilities` array,
 * and inferring grants from a role name is exactly what UX-006 forbids. It
 * exists so TEST fixtures and the hermetic browser API can emulate the server
 * from the one authoritative source instead of each keeping its own copy.
 */
export const CAPABILITIES_BY_ROLE: Readonly<Record<string, readonly CapabilityString[]>> =
  sharedCapabilities.roles as Readonly<Record<string, readonly CapabilityString[]>>

/** Contract grants for a role name; unknown roles fail closed. */
export function capabilitiesForRole(role: string): readonly CapabilityString[] {
  return CAPABILITIES_BY_ROLE[role] ?? []
}

const KNOWN_CAPABILITIES: ReadonlySet<string> = new Set<string>(ALL_CAPABILITIES)

export function isKnownCapability(value: string): value is CapabilityString {
  return KNOWN_CAPABILITIES.has(value)
}

export interface CapabilityContractMismatch {
  /** The raw string the session sent that does not match any known capability. */
  capability: string
  reason: 'unknown_capability'
}

export type CapabilityMismatchLogger = (mismatch: CapabilityContractMismatch) => void

let mismatchLogger: CapabilityMismatchLogger = (mismatch) => {
  console.error('ui_capability_contract_mismatch', mismatch)
}

/** Test seam — production code never needs to call this. */
export function setCapabilityMismatchLogger(logger: CapabilityMismatchLogger): void {
  mismatchLogger = logger
}

export interface CapabilitySession {
  /**
   * `undefined` distinguishes "a real, identified session whose response
   * simply omits the field" (older backend, or a partial response) from a
   * populated array. See `buildCapabilityState` for why that case fails
   * closed rather than open.
   */
  capabilities?: readonly string[]
  /** Server-issued authorization generation for same-Workspace rehydration. */
  capabilities_version?: string
  /** Included because two roles can currently share the same capability set. */
  role?: string
}

export interface CapabilityState {
  /**
   * True only for the dev bootstrap-auth escape hatch (`session === null`) —
   * see `buildCapabilityState`. Every check short-circuits to `true`.
   */
  grantsAll: boolean
  /** Validated, known capability strings granted by the session. */
  granted: ReadonlySet<CapabilityString>
}

const EMPTY_STATE: CapabilityState = { grantsAll: false, granted: new Set() }
const GRANT_ALL_STATE: CapabilityState = { grantsAll: true, granted: new Set() }

/**
 * Builds the capability decision state for a session snapshot.
 *
 * Three cases, all deliberate:
 *
 * 1. `session === null` — the dev bootstrap-auth fallback (see
 *    `hasBootstrapAuth`/`enableBootstrapAuth` in `@/lib/auth`). This shape is
 *    only ever produced by App.tsx's explicit bootstrap branch, never by a
 *    degraded real session, so it is unambiguous. That mode already grants
 *    full backend access via `x-user-id`/`x-workspace-id` headers regardless
 *    of what the UI shows (the backend re-checks the real role on every
 *    request), so gating the UI more strictly than the backend actually does
 *    would only break local development without adding real security.
 *    Fails OPEN: `grantsAll: true`.
 *
 * 2. `session.capabilities === undefined` — a real, identified session (a
 *    live cookie resolved to a real user) whose response simply has no
 *    capabilities field: an older backend that predates UX-006 Slice A, or a
 *    partial/degraded response. Failing open here would recreate the exact
 *    bug UX-006 exists to fix — showing actions that the server will then
 *    reject — so this fails CLOSED: every check denies.
 *
 * 3. `session.capabilities` populated — each string is validated against
 *    `ALL_CAPABILITIES`. An unknown string is dropped (never counted as a
 *    grant, even if some future check literally asks for that exact string)
 *    and reported once via the mismatch logger.
 */
export function buildCapabilityState(session: CapabilitySession | null): CapabilityState {
  if (session === null) {
    return GRANT_ALL_STATE
  }

  if (session.capabilities === undefined) {
    return EMPTY_STATE
  }

  const granted = new Set<CapabilityString>()
  for (const raw of session.capabilities) {
    if (isKnownCapability(raw)) {
      granted.add(raw)
    } else {
      mismatchLogger({ capability: raw, reason: 'unknown_capability' })
    }
  }

  return { grantsAll: false, granted }
}

export function checkCapability(state: CapabilityState, required: CapabilityString): boolean {
  return state.grantsAll || state.granted.has(required)
}

export function checkAnyCapability(
  state: CapabilityState,
  required: readonly CapabilityString[],
): boolean {
  return state.grantsAll || required.some((capability) => state.granted.has(capability))
}
