import sharedCapabilities from '../../../../shared/capabilities.json'

import {
  ALL_CAPABILITIES,
  CAPABILITIES_BY_ROLE,
  buildCapabilityState,
  capabilitiesForRole,
  checkAnyCapability,
  checkCapability,
  isKnownCapability,
  setCapabilityMismatchLogger,
  type CapabilityContractMismatch,
} from '@/lib/capabilities'

// UX-006 Slice A item 2 — the frontend half of the canonical contract. The
// backend half (backend/permissions/tests/test_capability_contract.py) proves
// the artifact still describes `Capability` and `_MATRIX` exactly; this proves
// the TypeScript union and the role matrix every fixture reads are that same
// artifact rather than a hand-kept second copy that can drift.
describe('canonical capability contract', () => {
  it('the capability union is exactly the shared contract', () => {
    expect(ALL_CAPABILITIES).toEqual(sharedCapabilities.capabilities)
  })

  it('the role matrix is exactly the shared contract', () => {
    expect(CAPABILITIES_BY_ROLE).toEqual(sharedCapabilities.roles)
  })

  it('capabilitiesForRole returns the contract grants and denies an unknown role', () => {
    expect(capabilitiesForRole('viewer')).toEqual(sharedCapabilities.roles.viewer)
    // Fails closed rather than throwing: an unrecognized role is a contract
    // mismatch, and presentation must deny rather than crash the shell.
    expect(capabilitiesForRole('superuser')).toEqual([])
  })
})

describe('isKnownCapability', () => {
  it('recognizes every capability string in the backend matrix', () => {
    for (const capability of ALL_CAPABILITIES) {
      expect(isKnownCapability(capability)).toBe(true)
    }
  })

  it('rejects an unknown string', () => {
    expect(isKnownCapability('delete_universe')).toBe(false)
  })
})

describe('buildCapabilityState — fail-closed decisions', () => {
  afterEach(() => {
    setCapabilityMismatchLogger(() => {})
  })

  it('a real session with a populated capabilities array grants exactly those capabilities', () => {
    const state = buildCapabilityState({ capabilities: ['chat_dataset', 'pin_create'] })
    expect(checkCapability(state, 'chat_dataset')).toBe(true)
    expect(checkCapability(state, 'pin_create')).toBe(true)
    expect(checkCapability(state, 'manage_workspace')).toBe(false)
    expect(state.grantsAll).toBe(false)
  })

  it('an UNKNOWN capability string fails closed (never counted as a grant)', () => {
    const state = buildCapabilityState({ capabilities: ['chat_dataset', 'time_travel'] })
    expect(checkCapability(state, 'chat_dataset')).toBe(true)
    // "time_travel" is not a real capability — it must never satisfy any check,
    // including one that (implausibly) asked for the literal unknown string.
    expect(state.granted.has('time_travel' as never)).toBe(false)
  })

  it('logs exactly one contract mismatch per unknown string encountered', () => {
    const seen: CapabilityContractMismatch[] = []
    setCapabilityMismatchLogger((mismatch) => seen.push(mismatch))

    buildCapabilityState({ capabilities: ['chat_dataset', 'time_travel', 'time_travel'] })

    expect(seen).toEqual([
      { capability: 'time_travel', reason: 'unknown_capability' },
      { capability: 'time_travel', reason: 'unknown_capability' },
    ])
  })

  it('a real session with capabilities ABSENT fails closed — every check denies', () => {
    // This is the "older backend" case: a genuine, identified session whose
    // response simply omits the field. Fail-open here would recreate the
    // exact surprise-403 bug UX-006 exists to fix (showing actions that will
    // then be rejected server-side), so it is treated the same as "no
    // capabilities known" rather than "everything is allowed."
    const state = buildCapabilityState({ capabilities: undefined })
    expect(state.grantsAll).toBe(false)
    expect(checkCapability(state, 'view_dataset')).toBe(false)
    expect(checkAnyCapability(state, ['view_dataset', 'dashboard_view'])).toBe(false)
  })

  it('a null session (the dev bootstrap-auth escape hatch) grants every capability', () => {
    // `session === null` while "authenticated" is only ever produced by
    // App.tsx's explicit bootstrap-auth fallback (VITE_BOOTSTRAP_* configured,
    // no real session hydrated). That path already grants full backend
    // access via x-user-id/x-workspace-id headers regardless of what the UI
    // shows, so gating the UI more strictly than the backend actually does
    // would just break local dev without adding real security.
    const state = buildCapabilityState(null)
    expect(state.grantsAll).toBe(true)
    expect(checkCapability(state, 'manage_workspace')).toBe(true)
    expect(checkAnyCapability(state, ['view_dataset'])).toBe(true)
  })
})

describe('checkCapability / checkAnyCapability', () => {
  it('checkAnyCapability is true if at least one required capability is granted', () => {
    const state = buildCapabilityState({ capabilities: ['dashboard_view'] })
    expect(checkAnyCapability(state, ['chat_dataset', 'dashboard_view'])).toBe(true)
    expect(checkAnyCapability(state, ['chat_dataset', 'pin_create'])).toBe(false)
  })
})
