/**
 * UX-004 — the pure decision + orchestration core behind the account-area
 * Workspace switcher (`Sidebar`'s footer, via `useWorkspaceSwitch`).
 *
 * Split out of the React hook so "what happens, in what order" is testable
 * without rendering anything: the in-flight duplicate-submission guard has
 * to live at component scope (a ref tied to the component's lifetime), but
 * everything else — the network call, the teardown-before-rehydrate-
 * before-route sequencing, and the "keep this destination or fall back to
 * the Datasets index" decision — lives here as plain, injectable-dependency
 * functions.
 */
import {
  AuthResponseUnreadableError,
  type AuthSession,
} from '@/features/auth/api'
import { buildCapabilityState } from '@/lib/capabilities'
import { resolveRouteAccess } from '@/lib/routePolicy'

type Fetcher = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>

function dashboardDestination(
  pathname: string,
): { datasetId: string; dashboardId: string } | null {
  const match = pathname.match(/^\/datasets\/([^/]+)\/(?:reports|dashboards)\/([^/]+)\/?$/)
  return match ? { datasetId: match[1], dashboardId: match[2] } : null
}

/**
 * A conversation id is Workspace-scoped. The Dataset in the path may exist
 * in the target Workspace, but the thread does not. Keep the Dataset's
 * conversations collection and drop the foreign id rather than fetching it
 * under the new cookie.
 */
function conversationCollectionDestination(pathname: string): string | null {
  const match = pathname.match(
    /^(\/datasets\/[^/]+)\/(?:conversations|chat)\/[^/]+\/?$/,
  )
  return match ? `${match[1]}/conversations` : null
}

/**
 * A Workspace-scoped entity id embedded in the current route is meaningless
 * in a DIFFERENT Workspace — a dataset/dashboard/connection id from
 * Workspace A does not exist in Workspace B. Returns the API path that
 * answers "does this id resolve in the TARGET Workspace", or `null` when
 * the current route carries no such id. Route capability authorization is
 * handled separately by `resolveSwitchDestination` before React receives
 * the target session.
 *
 * Order matters: a dashboard route is checked before the more general
 * dataset-id pattern, since `/datasets/:datasetId/dashboards/:dashboardId`
 * would otherwise also match the dataset pattern and validate the wrong id.
 */
export function destinationValidationPath(
  pathname: string,
  targetWorkspaceId: string,
): string | null {
  const dashboard = dashboardDestination(pathname)
  if (dashboard) {
    return `/api/workspaces/${targetWorkspaceId}/dashboards/${dashboard.dashboardId}`
  }

  const connectionMatch = pathname.match(/^\/connections\/([^/]+)\/?$/)
  if (connectionMatch) {
    return `/api/workspaces/${targetWorkspaceId}/connections/${connectionMatch[1]}`
  }

  const datasetMatch = pathname.match(/^\/datasets\/([^/]+)(?:\/|$)/)
  if (datasetMatch && datasetMatch[1] !== 'new') {
    return `/api/workspaces/${targetWorkspaceId}/datasets/${datasetMatch[1]}`
  }

  return null
}

/**
 * Decides the post-switch destination.
 *
 * No entity id in the path → always keep it. An entity id → re-validate it
 * against the TARGET Workspace with one lightweight GET; anything other
 * than a clean 2xx (404 "doesn't exist here", 403 "exists but you can't see
 * it from this Workspace", or a network failure) falls back to the new
 * Workspace's Datasets index rather than routing into a page that can only
 * ever render a foreign-Workspace error.
 */
export async function resolveSwitchDestination(
  currentPathWithSearch: string,
  targetSession: AuthSession,
  fetcher: Fetcher,
): Promise<string> {
  const pathname = currentPathWithSearch.split(/[?#]/, 1)[0] ?? currentPathWithSearch
  const access = resolveRouteAccess(pathname, buildCapabilityState(targetSession))
  if (!access.allowed) {
    return '/datasets'
  }

  const validationPath = destinationValidationPath(pathname, targetSession.workspace_id)
  if (validationPath === null) {
    return currentPathWithSearch
  }

  try {
    const response = await fetcher(validationPath)
    if (response.ok) {
      const dashboard = dashboardDestination(pathname)
      if (dashboard) {
        const hydratedDashboard = (await response.json()) as { dataset_id?: unknown }
        if (hydratedDashboard.dataset_id !== dashboard.datasetId) {
          return '/datasets'
        }
      }
      // Workspace CHAT_DATASET is necessary but not sufficient: the
      // dataset's own grant can still be view-only for this member. Dataset
      // detail already returns the authoritative effective `can_chat` bit,
      // so validate it before allowing a target-session Chat route to mount.
      if (access.rule?.capability === 'chat_dataset') {
        const dataset = (await response.json()) as { can_chat?: unknown }
        if (dataset.can_chat !== true) {
          return '/datasets'
        }
      }
      const collection = conversationCollectionDestination(pathname)
      if (collection !== null) {
        return collection
      }
      return currentPathWithSearch
    }
  } catch {
    // Network failure — fail safe to the index below rather than risk
    // committing to a destination we could not confirm.
  }
  return '/datasets'
}

export interface PerformWorkspaceSwitchDeps {
  switchWorkspace: (workspaceId: string) => Promise<AuthSession>
  abortAllSSEClients: () => void
  clearDatasetContextCache: () => void
  setAuthenticatedSession: (session: AuthSession) => void
  bumpAuthEpoch: () => number
  resolveDestination: (currentPath: string, targetSession: AuthSession) => Promise<string>
  /**
   * Fires the React-visible session update — this is what makes
   * `CapabilityProvider` recompute and (via App's workspace-keyed remount)
   * every mounted page discard stale Workspace-scoped state. Must run
   * BEFORE `navigate` is ever called: routing into the new Workspace's
   * content ahead of a capability/shell rehydrate is exactly the
   * stale-render window this ordering exists to close.
   */
  rehydrateSession: (session: AuthSession) => void
  navigate: (path: string) => void
  onNavigationRequested?: (session: AuthSession, destination: string) => void
  currentPath: string
  /**
   * Round 4 P2 follow-up: asks the server what session is ACTUALLY active
   * right now. Only called when `switchWorkspace` rejects with the typed
   * `AuthResponseUnreadableError`: response headers succeeded (and may have
   * rotated the cookie), but the response body could not be read.
   */
  loadSession: () => Promise<AuthSession | null>
}

// UX-004 item 7: a rejected switch needs a clear message, keyed off the
// backend's typed code — never off `error.message`'s free-text detail. Both
// codes below are `WorkspaceSwitchDenied`'s vocabulary (`backend/shared/
// errors.py`); anything else (a network failure, a generic 4xx/5xx) falls
// back to a generic retry prompt rather than surfacing raw wire text.
const WORKSPACE_SWITCH_ERROR_COPY: Record<string, string> = {
  membership_revoked: "You're no longer a member of that workspace.",
  workspace_unavailable: 'That workspace is no longer available.',
}

export function workspaceSwitchErrorCopy(code: string): string {
  return WORKSPACE_SWITCH_ERROR_COPY[code] ?? "Couldn't switch workspaces. Try again."
}

export type WorkspaceSwitchResult =
  | { ok: true; session: AuthSession }
  | { ok: false; error: unknown }

export interface ResolveWorkspaceSwitchSessionDeps {
  switchWorkspace: (workspaceId: string) => Promise<AuthSession>
  loadSession: () => Promise<AuthSession | null>
}

/**
 * Resolve the server's true target session without applying any client
 * state. Login's pre-activation Workspace chooser and the in-app switcher
 * share this response-phase rule: only a successful response whose body is
 * unreadable may have rotated the cookie and therefore merits a re-sync.
 */
export async function resolveWorkspaceSwitchSession(
  targetWorkspaceId: string,
  deps: ResolveWorkspaceSwitchSessionDeps,
): Promise<WorkspaceSwitchResult> {
  try {
    return { ok: true, session: await deps.switchWorkspace(targetWorkspaceId) }
  } catch (error) {
    if (!(error instanceof AuthResponseUnreadableError)) {
      return { ok: false, error }
    }

    let trueSession: AuthSession | null
    try {
      trueSession = await deps.loadSession()
    } catch {
      return { ok: false, error }
    }

    return trueSession?.workspace_id === targetWorkspaceId
      ? { ok: true, session: trueSession }
      : { ok: false, error }
  }
}

export interface PrepareWorkspaceSessionDeps {
  setAuthenticatedSession: (session: AuthSession) => void
  bumpAuthEpoch: () => number
  abortAllSSEClients: () => void
  clearDatasetContextCache: () => void
}

/** Shared transition boundary for every operation that rotates the active
 * Workspace cookie (switcher and signed-in invitation acceptance). */
export function prepareWorkspaceSession(
  session: AuthSession,
  deps: PrepareWorkspaceSessionDeps,
): void {
  deps.setAuthenticatedSession(session)
  deps.bumpAuthEpoch()
  deps.abortAllSSEClients()
  deps.clearDatasetContextCache()
}

/**
 * The ordered side-effect sequence for a successful switch:
 *
 *   1. call the switch endpoint
 *   2. update the in-memory session mirror (`@/lib/auth`) + bump the auth
 *      epoch — a new session generation, so a request issued under the
 *      PRE-switch cookie that resolves late with a 401 is recognized as
 *      stale rather than mistaken for the just-established session dying
 *   3. abort every live SSE stream
 *   4. clear the Workspace-scoped dataset-context cache
 *   5. authorize and validate the destination against the target session
 *   6. rehydrate the session (capabilities + shell), then navigate
 *
 * Nothing past step 1 runs unless `switchWorkspace` resolves, except when a
 * typed `AuthResponseUnreadableError` proves that response headers already
 * succeeded and the cookie may have moved. A denial (`AuthApiError`) or a
 * request failure before response headers still leaves the caller's existing
 * session, caches and rendered shell completely untouched (UX-004 item 7: a
 * rejected switch is not a sign-out and not a blank shell).
 */
export async function performWorkspaceSwitch(
  targetWorkspaceId: string,
  deps: PerformWorkspaceSwitchDeps,
): Promise<WorkspaceSwitchResult> {
  const resolved = await resolveWorkspaceSwitchSession(targetWorkspaceId, deps)
  if (!resolved.ok) return resolved
  const { session } = resolved

  prepareWorkspaceSession(session, deps)

  const destination = await deps.resolveDestination(deps.currentPath, session)
  deps.rehydrateSession(session)
  deps.navigate(destination)
  deps.onNavigationRequested?.(session, destination)

  return { ok: true, session }
}
