/**
 * UX-006 Slice B — the React seam over the pure `@/lib/capabilities` module.
 *
 * `CapabilityProvider` wraps the authenticated app tree with the session it
 * currently has (or `null` for the dev bootstrap-auth escape hatch — see
 * `buildCapabilityState`'s doc for why that fails open while everything else
 * fails closed). Consumers call `useCapabilities()` (`@/lib/useCapabilities`)
 * for `hasCapability` / `hasAnyCapability`; nothing here re-derives the
 * decision logic, it only memoizes `buildCapabilityState` against the
 * session's own identity so a rehydration (login, workspace switch, role
 * change, session recovery) recomputes rather than reading a stale cache.
 */
import { useMemo, type ReactNode } from 'react'

import {
  buildCapabilityState,
  checkAnyCapability,
  checkCapability,
  type CapabilitySession,
} from '@/lib/capabilities'
import { setCapabilityGuardSession } from '@/lib/capabilityGuard'
import { CapabilityContext, type CapabilitiesApi } from '@/lib/useCapabilities'

export interface CapabilityProviderProps {
  /** The active session, or `null` for the bootstrap-auth fallback. */
  session: CapabilitySession | null
  children: ReactNode
}

export function CapabilityProvider({ session, children }: CapabilityProviderProps) {
  // Recomputed whenever the session reference changes — every rehydration
  // path (login, workspace switch, role change, session recovery) hands
  // App.tsx a fresh session object, so a plain reference dependency is
  // sufficient and keeps this hook's dependency list exhaustive-deps-clean.
  const api = useMemo<CapabilitiesApi>(() => {
    const state = buildCapabilityState(session)
    // UX-006 Slice D — hand the same decided state to the development-time
    // request guard, so a request issued for a capability this session lacks is
    // reported rather than silently 403'd. Registered here because this is the
    // one place a rehydration produces a new state; the guard resets its
    // already-reported set on each registration.
    if (import.meta.env.DEV) {
      setCapabilityGuardSession(state)
    }
    const authorizationVersion = session === null
      ? 'bootstrap'
      : `${session.role ?? 'unknown'}:${
          session.capabilities_version ?? (session.capabilities ?? []).join(',')
        }`
    return {
      hasCapability: (capability) => checkCapability(state, capability),
      hasAnyCapability: (capabilities) => checkAnyCapability(state, capabilities),
      authorizationVersion,
    }
  }, [session])

  return <CapabilityContext.Provider value={api}>{children}</CapabilityContext.Provider>
}
