import { useEffect, useState } from 'react'
import { authFetch, getActiveWorkspaceId } from '@/lib/auth'
import type { CapabilityString } from '@/lib/capabilities'
import { isRoutePatternAllowed } from '@/lib/routePolicy'

export interface SidebarCounts {
  conversations: number
  pins: number
  dashboards: number
}

/** No request fires for an endpoint whose capability is absent — see the
 * suppression note on the hook below. A skipped endpoint resolves to `[]`
 * without ever touching the network. */
function fetchCountOrSkip(
  url: string,
  allowed: boolean,
): Promise<unknown[]> {
  if (!allowed) return Promise.resolve([])
  return authFetch(url).then((r) => (r.ok ? (r.json() as Promise<unknown[]>) : []))
}

/**
 * UX-006 Slice B: `hasCapability` decides which of the three counts are even
 * worth asking the server for. This is the fix for the "surprise 403"
 * finding at the Sidebar's own preload — a role that lacks `chat_dataset` or
 * `pin_create` (a Viewer) must never issue the conversations/pins requests
 * at all, not issue them and quietly discard a 403.
 */
export function useSidebarCounts(
  datasetId: string | null,
  hasCapability: (capability: CapabilityString) => boolean,
  canChatDataset = true,
): SidebarCounts {
  const [counts, setCounts] = useState<SidebarCounts>({ conversations: 0, pins: 0, dashboards: 0 })

  // Evaluated at render time into plain booleans rather than depending on
  // `hasCapability` itself in the effect below: a caller that (reasonably)
  // passes a fresh closure each render — as `useCapabilities().hasCapability`
  // would if it weren't memoized, and as an inline arrow always would —
  // would otherwise make the effect's dependency look different every
  // render, re-running it, calling `setCounts`, re-rendering, and repeating
  // forever. Booleans are stable primitives; the effect only re-fires when
  // one of them (or `datasetId`) actually changes.
  const canViewConversations =
    canChatDataset &&
    isRoutePatternAllowed('/datasets/:datasetId/conversations', hasCapability)
  const canViewPins = isRoutePatternAllowed('/datasets/:datasetId/kept-answers', hasCapability)
  const canViewDashboards = isRoutePatternAllowed(
    '/datasets/:datasetId/reports',
    hasCapability,
  )

  useEffect(() => {
    if (!datasetId) return

    let cancelled = false
    const base = `/api/workspaces/${getActiveWorkspaceId()}/datasets/${datasetId}`

    Promise.allSettled([
      fetchCountOrSkip(`${base}/conversations`, canViewConversations),
      fetchCountOrSkip(`${base}/pins`, canViewPins),
      fetchCountOrSkip(`${base}/dashboards`, canViewDashboards),
    ]).then(([conv, pins, dash]) => {
      if (cancelled) return
      setCounts({
        conversations: conv.status === 'fulfilled' ? (conv.value as unknown[]).length : 0,
        pins: pins.status === 'fulfilled' ? (pins.value as unknown[]).length : 0,
        dashboards: dash.status === 'fulfilled' ? (dash.value as unknown[]).length : 0,
      })
    })

    return () => {
      cancelled = true
    }
  }, [datasetId, canViewConversations, canViewPins, canViewDashboards])

  return counts
}
