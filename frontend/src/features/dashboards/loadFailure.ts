/**
 * UX-007 Slice C item 2 — one load failure, one identity.
 *
 * `DashboardPage` used to answer a failed load three different ways:
 *
 * - a dead SHARE link got a proper terminal screen that deliberately dropped
 *   all page chrome (UX-005);
 * - a 403 got an inline "Dashboard access denied" card rendered INSIDE that
 *   same chrome;
 * - everything else — an authenticated 404, a 500, a dropped socket — got a
 *   bare crimson `Could not load dashboard.` paragraph, also inside the chrome.
 *
 * The two inline treatments rendered under a header whose title resolved to the
 * literal string `Loading dashboard`, with breadcrumbs and a "Read-only viewer"
 * pill describing a dashboard that is not there. The share path's own comment
 * already said that chrome "neither belongs on a terminal state"; it just never
 * got applied to the authenticated path.
 *
 * These four kinds are the distinctions that change what the reader should DO,
 * and nothing finer:
 *
 * - `forbidden` — ask someone. Unlike a Dataset 403, a Dashboard 403 DOES imply
 *   the dashboard exists: `_get_dashboard_with_view_access`
 *   (`backend/api/routes/dashboards.py:1017-1034`) looks the row up and raises
 *   404 for an absent one BEFORE consulting `resolve_dashboard_view_access`,
 *   the opposite order from `evaluate_dataset_access`. That ordering is an
 *   accepted, documented property of this route, not a bug being papered over
 *   here, and it is why copy naming "this dashboard" is honest on this surface
 *   while the Dataset equivalent must stay silent about existence.
 * - `missing` — a genuinely absent row, a row in another workspace, or a
 *   soft-deleted one: `GET /dashboards/{id}` calls `get_dashboard` with
 *   `include_deleted=False`, so a deletion is one real cause among several.
 *   The copy offers deletion as a possibility and asserts none of them as fact.
 * - `invalid` — the route declares `dashboard_id: uuid.UUID`, so a malformed id
 *   is a FastAPI 422 before any dependency runs. It's the link that's wrong,
 *   not the permission and not the data.
 * - `retryable` — everything else, and the only kind that gets a Retry.
 *
 * There is deliberately NO `session` kind, unlike the Dataset Settings twin.
 * This route's 401 carries the typed code `membership_revoked`, which
 * `isSessionInvalidCode` (`frontend/src/lib/sessionRecovery.ts:27-31`)
 * recognises, so `authFetch` fires central session recovery before the page's
 * `catch` ever runs. A 401 branch here would be unreachable code that only
 * looked like coverage. Dataset Settings needed one because some of ITS 401s
 * are untyped and slip past that recovery.
 *
 * The `'share-unavailable'` sentinel is not a fifth kind: a 404 under a share
 * token is a different terminal state (a revoked or unknown link, or a signed-in
 * visitor who is not a member of the report's workspace; nothing to retry), and
 * it already has its own screen. Returning a sentinel keeps that routing decision in one
 * place instead of leaving the caller to re-test the status.
 *
 * Classification keys on the HTTP status, DUCK-TYPED rather than via
 * `instanceof DashboardsApiError`. `instanceof` would in fact work — the page
 * suite's `vi.mock('@/features/dashboards/api')` replaces the module for every
 * importer in the graph, so the class identities still agree (a claim an
 * earlier round got wrong and then corrected). The reason to duck-type is that
 * this module must classify rejections it did not construct and that genuinely
 * are not that class: a dropped socket throws a `TypeError` from `fetch`, and
 * `resp.json()` throws a `SyntaxError` on a truncated body — both inside the
 * same `try`. Reading the shape covers that whole space uniformly and keeps the
 * module free of any dependency on one feature's error class.
 */

export type DashboardLoadFailureKind = 'forbidden' | 'missing' | 'invalid' | 'retryable'

export interface DashboardLoadFailure {
  kind: DashboardLoadFailureKind
  /**
   * The rejection's own text, carried for diagnosis and for tests. The page
   * does NOT print it: `DashboardsApiError` messages are call-site labels
   * (`getDashboard: 500`), not server prose, so showing one would be noise
   * where the kind's copy already says the true thing. This is where the
   * Dataset Settings twin diverges — its messages are server-supplied.
   */
  message: string
}

/** Returned instead of a kind when the caller should keep routing to the
 * existing, unchanged share-unavailable screen. */
export type DashboardLoadFailureOutcome = DashboardLoadFailure | 'share-unavailable'

const FALLBACK_MESSAGE = 'Could not load dashboard.'

/**
 * Only statuses whose meaning we can actually stand behind get a named kind.
 * Anything absent — 401 included, for the reason in the module docstring —
 * falls through to `retryable`, which is both the honest answer and the one
 * with a recovery action.
 */
const KIND_BY_STATUS: Readonly<Record<number, DashboardLoadFailureKind>> = {
  403: 'forbidden',
  404: 'missing',
  422: 'invalid',
}

/**
 * The message for a load failure that arrives while a dashboard is still on
 * screen. It says what actually happened — a RELOAD failed, not the page — and
 * says what the reader is looking at, because the alternative is a reader who
 * silently trusts stale numbers. Deliberately not "refresh": this surface
 * already spends that word on pin refresh ("Refreshing tiles…", "Tile refresh
 * finished."), and reusing it here would read as a tile-data failure.
 */
export const RELOAD_FAILURE_MESSAGE =
  'Could not reload this dashboard. Showing the version that last loaded.'

/**
 * UX-018 Slice B item 3 — "Preserve last usable data during polling/refetch
 * unless invalidated for security/Workspace change".
 *
 * `loadDashboard` is not only the mount load. A refresh-status poll (up to six
 * attempts), a report edit and a section retry all reload
 * through it while a fully-rendered report — possibly carrying unsaved
 * layout edits — is on screen. Answering every one of
 * those with the terminal screen means a single transient 500 on a background
 * poll destroys work the reader cannot get back.
 *
 * The question is therefore not "was this failure bad?" but "would continuing
 * to show what is already on screen be WRONG?":
 *
 * - `retryable` — no. A 500 or a dropped socket says nothing about the
 *   dashboard the reader is looking at; it says the network trip failed. Keep
 *   the content and report the failure inline.
 * - `forbidden` — yes. Access was revoked while the dashboard was open;
 *   continuing to render it keeps showing data the viewer may no longer see.
 * - `missing` — yes. Deleted, or moved out of this workspace, while open.
 * - `invalid` — yes. The address cannot name a dashboard, so whatever is on
 *   screen is not the thing this route claims to be showing.
 *
 * When nothing is on screen the caller does not consult this at all: every
 * kind is terminal, because there is nothing to preserve.
 */
export function invalidatesRenderedDashboard(failure: DashboardLoadFailure): boolean {
  return failure.kind !== 'retryable'
}

export function classifyDashboardLoadFailure(
  error: unknown,
  options: { shareToken: boolean },
): DashboardLoadFailureOutcome {
  const status = readStatus(error)
  const message = readMessage(error) ?? FALLBACK_MESSAGE
  if (status === null) {
    return { kind: 'retryable', message }
  }
  // A dead share denies with 404 and nothing else: 403 stays `forbidden` on
  // both paths, exactly as the page has always treated it.
  if (status === 404 && options.shareToken) {
    return 'share-unavailable'
  }
  return { kind: KIND_BY_STATUS[status] ?? 'retryable', message }
}

function readStatus(error: unknown): number | null {
  if (typeof error !== 'object' || error === null || !('status' in error)) {
    return null
  }
  const { status } = error as { status: unknown }
  return typeof status === 'number' ? status : null
}

function readMessage(error: unknown): string | null {
  if (typeof error !== 'object' || error === null || !('message' in error)) {
    return null
  }
  const { message } = error as { message: unknown }
  return typeof message === 'string' && message.length > 0 ? message : null
}
