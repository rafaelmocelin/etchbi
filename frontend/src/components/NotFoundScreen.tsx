import { Link, useLocation, useNavigate } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { Panel } from '@/components/ui/panel'
import { SectionLabel } from '@/components/ui/section-label'
import { routePath } from '@/lib/routePolicy'

/**
 * UX-007 Slice C — the named Not Found state.
 *
 * The authenticated route set mounts `AppShell` from an outer `/*`, but its
 * INNER `<Routes>` had no catch-all, so an unknown path rendered the chrome
 * around an empty `main`: nothing to read, nothing to click, no way to tell a
 * typo from an outage. That blank shell is the finding's original evidence and
 * was confirmed still live by driving the real UI.
 *
 * Deliberately distinct from `ForbiddenRouteScreen`. The two states answer
 * different questions — "this page does not exist" versus "this page exists and
 * is not yours" — and the delivery contract requires unknown, forbidden, and
 * missing-entity to stay distinguishable. They share a visual shape so the
 * product still feels like one system, and nothing more.
 *
 * Back is offered only when there is somewhere to go back TO. On a cold load
 * straight into a bad URL the history stack has no in-app entry, and a Back
 * button would either do nothing or eject the user to whatever preceded the
 * app — so it is omitted rather than shown broken.
 */
export interface NotFoundScreenProps {
  /** Where the primary action goes. Defaults to the Datasets index, the one
   * route every authenticated role can reach. */
  homeHref?: string
  homeLabel?: string
}

export function NotFoundScreen({
  homeHref = routePath('datasets'),
  homeLabel = 'Datasets',
}: NotFoundScreenProps) {
  const navigate = useNavigate()
  const location = useLocation()
  // `idx` is react-router's own position in the history stack; > 0 means there
  // is an in-app entry behind this one.
  const historyIndex = (location as { idx?: number }).idx
  const canGoBack = typeof historyIndex === 'number' && historyIndex > 0

  return (
    <main
      aria-label="Not found"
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
          <SectionLabel className="system-screen__eyebrow">Not found</SectionLabel>
          <h1 className="system-screen__heading">We couldn&apos;t find that page</h1>
          <p className="system-screen__body">
            The link may be mistyped, or it may point at something that has since been renamed or
            removed.
          </p>
        </div>

        <div style={{ marginTop: 24, display: 'grid', gap: 8 }}>
          <Button asChild className="system-screen__action">
            <Link to={homeHref}>Go to {homeLabel}</Link>
          </Button>
          {canGoBack ? (
            <Button
              type="button"
              variant="secondary"
              onClick={() => navigate(-1)}
              className="system-screen__action system-screen__action--secondary"
            >
              Go back
            </Button>
          ) : null}
        </div>
      </Panel>
    </main>
  )
}
