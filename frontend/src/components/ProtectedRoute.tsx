import type { ReactNode } from 'react'
import { useParams } from 'react-router-dom'

import { ForbiddenRouteScreen } from '@/components/ForbiddenRouteScreen'
import { interpolatePath, ruleForPath } from '@/lib/routePolicy'
import type { CapabilityString } from '@/lib/capabilities'
import { useCapabilities } from '@/lib/useCapabilities'

export interface ProtectedRouteProps {
  /** null = open to any authenticated member (no capability required). */
  capability: CapabilityString | null
  /** Safe parent destination, may contain `:param` placeholders resolved
   * from this route's own params (from `useParams()`). */
  fallback: string
  /** Human label for the denied feature, used by the forbidden-state copy. */
  label: string
  children: ReactNode
}

/**
 * UX-006 Slice B — the route gate.
 *
 * Placed as a route `element` wrapper: `<Route element={<ProtectedRoute
 * ...><Page/></ProtectedRoute>} />`. When the capability is absent, `Page`
 * is never mounted at all — not mounted-then-hidden — so whatever
 * data-fetching effects it would have fired on mount never run. That is the
 * actual fix for the "surprise 403" finding: the request that would have
 * been rejected server-side is never sent in the first place.
 *
 * The fallback's label is looked up from the SAME `@/lib/routePolicy` table
 * the capability requirement came from, so the forbidden screen's "go here
 * instead" link can never point somewhere `ruleForPath` doesn't recognize.
 */
export function ProtectedRoute({ capability, fallback, label, children }: ProtectedRouteProps) {
  const { hasCapability } = useCapabilities()
  const params = useParams()

  if (capability === null || hasCapability(capability)) {
    return <>{children}</>
  }

  const fallbackHref = interpolatePath(fallback, params as Record<string, string>)
  const fallbackRule = ruleForPath(fallbackHref)

  return (
    <ForbiddenRouteScreen
      deniedLabel={label}
      fallbackHref={fallbackHref}
      fallbackLabel={fallbackRule?.label ?? 'Datasets'}
    />
  )
}
