import { Link } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { Panel } from '@/components/ui/panel'
import { SectionLabel } from '@/components/ui/section-label'

/**
 * UX-006 Slice B — the named forbidden-route state.
 *
 * Rendered by `ProtectedRoute` in place of the page when the active session
 * lacks the capability a route declares. Deliberately NOT a redirect (a
 * silent bounce hides the "why") and NOT a blank page — it names what is
 * missing and offers a route the user can actually reach, sourced from the
 * same `@/lib/routePolicy` table the route gate itself consulted, so the
 * fallback is never another dead end.
 *
 * Styling mirrors `SessionRecoveryScreen`'s tone deliberately: calm and
 * sentence case, with a clear action and no alarm.
 */
export interface ForbiddenRouteScreenProps {
  /** The feature the session lacks access to, e.g. "Workspace settings". */
  deniedLabel: string
  /** Where the offered action link goes — must be a route the caller has
   * already confirmed the session CAN reach. */
  fallbackHref: string
  /** The label of that safe destination, e.g. "Datasets". */
  fallbackLabel: string
}

export function ForbiddenRouteScreen({
  deniedLabel,
  fallbackHref,
  fallbackLabel,
}: ForbiddenRouteScreenProps) {
  return (
    <main
      aria-label="Forbidden route"
      style={{
        minHeight: '100%',
        display: 'grid',
        placeItems: 'center',
        padding: 24,
      }}
      className="system-screen"
    >
      <Panel className="system-screen__panel">
        <div style={{ display: 'grid', gap: 8 }}>
          <SectionLabel className="system-screen__eyebrow">Not available</SectionLabel>
          <h1 className="system-screen__heading">Not part of your role</h1>
          <p className="system-screen__body">
            Your workspace role doesn&apos;t include {deniedLabel}.
          </p>
          <p className="system-screen__note">Ask a workspace admin if you think this is wrong.</p>
        </div>

        <div style={{ marginTop: 24 }}>
          <Button asChild className="system-screen__action">
            <Link to={fallbackHref}>Go to {fallbackLabel}</Link>
          </Button>
        </div>
      </Panel>
    </main>
  )
}
