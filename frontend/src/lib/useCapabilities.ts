/**
 * UX-006 Slice B — the context object + consumer hook, kept in a
 * non-component module so `CapabilityContext.tsx` only exports the
 * `CapabilityProvider` component (satisfies react-refresh/only-export-
 * components).
 */
import { createContext, useContext } from 'react'

import type { CapabilityString } from '@/lib/capabilities'

export interface CapabilitiesApi {
  hasCapability: (capability: CapabilityString) => boolean
  hasAnyCapability: (capabilities: readonly CapabilityString[]) => boolean
  authorizationVersion?: string
}

export const CapabilityContext = createContext<CapabilitiesApi | null>(null)

export function useCapabilities(): CapabilitiesApi {
  const api = useContext(CapabilityContext)
  if (api === null) {
    throw new Error('useCapabilities() must be called within a <CapabilityProvider>.')
  }
  return api
}
