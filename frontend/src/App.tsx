import { useEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { Navigate, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom'

import { AppShell } from '@/components/AppShell'
import { NotFoundScreen } from '@/components/NotFoundScreen'
import { ProtectedRoute } from '@/components/ProtectedRoute'
import { AcceptInvitationPage } from '@/features/auth/AcceptInvitationPage'
import { AccountChangeScreen } from '@/features/auth/AccountChangeScreen'
import { acknowledgeAccountChange, useAccountChange } from '@/features/auth/accountChange'
import { AssistantConsentPage } from '@/features/auth/AssistantConsentPage'
import { LoginPage } from '@/features/auth/LoginPage'
import { SessionRecoveryScreen } from '@/features/auth/SessionRecoveryScreen'
import { loadSession, logout, revalidateSession, type AuthSession } from '@/features/auth/api'
import { SetupPage } from '@/features/setup/SetupPage'
import { ConversationWorkspace } from '@/features/conversations/ConversationWorkspace'
import { ConfiguratorPage } from '@/features/configurator/ConfiguratorPage'
import { AddConnectionPage } from '@/features/connections/AddConnectionPage'
import { ConnectionDetailPage } from '@/features/connections/ConnectionDetailPage'
import { ConnectionsPage } from '@/features/connections/ConnectionsPage'
import { DashboardPage } from '@/features/dashboards/DashboardPage'
import { parseReaderView } from '@/features/dashboards/lib/readerView'
import { DashboardsListPage } from '@/features/dashboards/DashboardsListPage'
import { DatasetSettingsPage } from '@/features/dataset-settings/DatasetSettingsPage'
import { DatasetsListPage } from '@/features/datasets/DatasetsListPage'
import { HealthPage } from '@/features/health/HealthPage'
import { JobsPage } from '@/features/jobs/JobsPage'
import { CLOSED_ROLLOUT_FLAGS, loadRolloutFlags, type RolloutFlags } from '@/features/rollout/api'
import { VersionsPage } from '@/features/versions/VersionsPage'
import { PinsPage } from '@/features/pins/PinsPage'
import { WidgetCatalogPage } from '@/features/widget-catalog/WidgetCatalogPage'
import { WorkspaceSettingsPage } from '@/features/workspace-settings/WorkspaceSettingsPage'
import {
  bumpAuthEpoch,
  clearAuthState,
  enableBootstrapAuth,
  getActiveWorkspaceId,
  getAuthEpoch,
  hasBootstrapAuth,
  setAuthenticatedSession,
} from '@/lib/auth'
import { CapabilityProvider } from '@/lib/CapabilityContext'
import { clearDatasetContextCache } from '@/lib/datasetContextCache'
import {
  classifyLocation,
  parseShareTokenQuery,
  resolveDatasetPrimaryDestination,
  routePath,
  ruleForId,
  type RouteId,
  type RouteRule,
} from '@/lib/routePolicy'
import {
  getSessionRecoveryState,
  loginReturnPath,
  resetSessionRecovery,
  sanitizeIntendedPath,
  useSessionRecoveryState,
} from '@/lib/sessionRecovery'
import { abortAllSSEClients } from '@/lib/sseClient'
import { prepareWorkspaceSession } from '@/lib/workspaceSwitch'
import { useCapabilities } from '@/lib/useCapabilities'
import { ReportDatasetContext, type ReportDataset } from '@/lib/useDatasetContext'

function protectedManifestElement(rule: RouteRule, element: React.ReactNode): React.ReactNode {
  if (rule.capability === null) return element
  return (
    <ProtectedRoute capability={rule.capability} fallback={rule.fallback} label={rule.label}>
      {element}
    </ProtectedRoute>
  )
}

function registrationRule(
  id: RouteId,
  adapter: 'publicRoute' | 'sessionDependentRoute' | 'appShellRoute',
): RouteRule {
  const rule = ruleForId(id)
  const compatible =
    (adapter === 'publicRoute' && rule.access === 'public' && rule.shell === 'bare') ||
    (adapter === 'sessionDependentRoute' &&
      rule.access === 'authenticated' &&
      rule.shell === 'session-dependent') ||
    (adapter === 'appShellRoute' &&
      rule.shell === 'app' &&
      (rule.access === 'authenticated' || rule.access === 'internal'))
  if (!compatible) {
    throw new Error(
      `Route '${id}' (${rule.access}/${rule.shell}) cannot register through ${adapter}`,
    )
  }
  return rule
}

/** Manifest-backed bare audience registration. Called directly inside `<Routes>`. */
// eslint-disable-next-line react-refresh/only-export-components -- App's route-registration API.
export function publicRoute(id: RouteId, element: React.ReactNode): React.ReactNode {
  const rule = registrationRule(id, 'publicRoute')
  return <Route path={rule.pattern} element={element} />
}

/** Manifest-backed special route registration. Called directly inside `<Routes>`. */
// eslint-disable-next-line react-refresh/only-export-components -- App's route-registration API.
export function sessionDependentRoute(
  id: RouteId,
  render: (rule: RouteRule) => React.ReactNode,
): React.ReactNode {
  const rule = registrationRule(id, 'sessionDependentRoute')
  return <Route path={rule.pattern} element={render(rule)} />
}

/** Manifest-backed AppShell registration with manifest-derived capability gating. */
// eslint-disable-next-line react-refresh/only-export-components -- App's route-registration API.
export function appShellRoute(id: RouteId, element: React.ReactNode): React.ReactNode {
  const rule = registrationRule(id, 'appShellRoute')
  // `/conversations` and `/conversations/:id` must share one mounted
  // workspace. Sibling `<Route>`s remounted ChatPage on the first send,
  // so D2's URL replace created the thread and dropped the question.
  if (id === 'datasetChat') {
    const conversationIdSegment = ':conversationId'
    return (
      <Route path={rule.pattern} element={protectedManifestElement(rule, element)}>
        <Route index element={null} />
        <Route path={conversationIdSegment} element={null} />
      </Route>
    )
  }
  if (id === 'datasetConversation') {
    return null
  }
  return <Route path={rule.pattern} element={protectedManifestElement(rule, element)} />
}

type AuthState =
  | { status: 'loading' }
  | {
      status: 'authenticated'
      session: AuthSession | null
      loginDestination?: string
    }
  | { status: 'unauthenticated'; leavingKey?: string }

const SESSION_REVALIDATE_INTERVAL_MS = 30_000

/**
 * UX-004 item 6: a `<Navigate to="/login" replace />` that DISCARDS the
 * route the visitor was actually trying to reach is exactly the gap the
 * doc's own Browser test plan calls out ("paste a protected deep link
 * before Login... intended route"). This captures the current location as
 * router state before bouncing, so `LoginPage`'s existing
 * `sanitizeIntendedPath`-driven `redirectTo` handling (already shipped for
 * the UX-016 recovery flow) lands the visitor back where they meant to go
 * post-login — reusing that one sanitizer rather than writing a second.
 */
function RedirectToLogin() {
  const location = useLocation()
  const redirectTo = sanitizeIntendedPath(`${location.pathname}${location.search}${location.hash}`)
  return (
    <Navigate to={routePath('login')} replace state={redirectTo ? { redirectTo } : undefined} />
  )
}

/**
 * UX-007 Slice B — the Dataset destination policy for a bare
 * `/datasets/:datasetId`.
 *
 * Not a declared route, but a plausible bookmark and one of the generated
 * links the audit caught Jobs emitting. With the catch-all in place it would
 * otherwise render Not Found, which is worse than the blank shell it replaced:
 * the Dataset genuinely exists and the actor may well be allowed to see it.
 *
 * Redirects — with `replace`, so Back does not bounce off this shim — to
 * whatever `resolveDatasetPrimaryDestination` decides the actor's first
 * permitted Dataset route is. That is the same decision the Datasets index
 * makes for its row targets, so a deep link and a click land identically.
 *
 * Per-Dataset grants are deliberately not consulted here: this component
 * cannot know them without a fetch, and the destination route performs its own
 * entity check on arrival (proved by the real-UI pass, where a Member reaching
 * another Dataset's Chat got the named no-access state).
 */
function DatasetIndexRedirect() {
  const { datasetId } = useParams<{ datasetId: string }>()
  const { hasCapability } = useCapabilities()
  if (!datasetId) {
    return <NotFoundScreen />
  }
  const destination = resolveDatasetPrimaryDestination(datasetId, hasCapability, true)
  return <Navigate to={destination.path} replace />
}

function LegacyChatRedirect() {
  const { datasetId } = useParams<{ datasetId: string }>()
  if (!datasetId) return <NotFoundScreen />
  return <Navigate to={routePath('datasetChat', { datasetId })} replace />
}

function LegacyConversationRedirect() {
  const { datasetId, conversationId } = useParams<{
    datasetId: string
    conversationId: string
  }>()
  if (!datasetId || !conversationId) return <NotFoundScreen />
  return (
    <Navigate
      to={routePath('datasetConversation', { datasetId, conversationId })}
      replace
    />
  )
}

function LegacyArtifactRedirect({ kind }: { kind: 'answers' | 'reports' | 'report' }) {
  const { datasetId, dashboardId } = useParams<{
    datasetId: string
    dashboardId?: string
  }>()
  const location = useLocation()
  if (!datasetId) return <NotFoundScreen />
  const target =
    kind === 'answers'
      ? routePath('datasetPins', { datasetId })
      : kind === 'report' && dashboardId
        ? routePath('dashboardDetail', { datasetId, dashboardId })
        : routePath('datasetDashboards', { datasetId })
  return <Navigate to={`${target}${location.search}${location.hash}`} replace />
}

// A new Report or authorization scope starts without Dataset navigation.
function ReportShell(props: React.ComponentProps<typeof AppShell>) {
  const dataset = useState<ReportDataset | null>(null)
  return (
    <ReportDatasetContext.Provider value={dataset}>
      <AppShell {...props} />
    </ReportDatasetContext.Provider>
  )
}

function DashboardRouteGate({
  route,
  isAuthenticated,
  workspaceId,
  session,
  onSignOut,
  onWorkspaceSwitched,
  onWorkspaceSwitchCompleted,
  workspaceSwitchingEnabled,
  focusWorkspaceMenuOnMount,
  onWorkspaceMenuFocused,
}: {
  route: RouteRule
  isAuthenticated: boolean
  workspaceId: string
  session: AuthSession | null
  onSignOut: () => Promise<void>
  onWorkspaceSwitched: (session: AuthSession) => void
  onWorkspaceSwitchCompleted: (session: AuthSession, destination: string) => void
  workspaceSwitchingEnabled: boolean
  focusWorkspaceMenuOnMount: boolean
  onWorkspaceMenuFocused: () => void
}) {
  const location = useLocation()
  const { hasCapability } = useCapabilities()
  // A share link opens for signed-in members only. It is still a
  // consumption-only context: the token grants viewing, so ambient session
  // capabilities never turn a shared view into an editing surface.
  const isShareView = parseShareTokenQuery(location.search).kind !== 'absent'
  const canEditDashboard = isAuthenticated && !isShareView && hasCapability('dashboard_edit')
  const canRefreshDashboard = isAuthenticated && !isShareView && hasCapability('pin_create')
  const dashboardAuthorizationVersion = session
    ? `${session.role}:${session.capabilities_version}`
    : 'bootstrap'

  // Signed out: sign in, then come back to this exact link (`RedirectToLogin`
  // carries the path and query, so the share token survives the round trip).
  if (isAuthenticated) {
    return (
      // UX-004/UX-006: keyed on Workspace plus the authorization generation
      // so a switch or same-Workspace role rehydration remounts the entire
      // authenticated subtree and its mount-time effects refetch.
      <ReportShell
        key={`${workspaceId}:${dashboardAuthorizationVersion}:${location.pathname}:${parseReaderView(location.search) ?? 'edit'}:${isShareView}:${canEditDashboard}:${canRefreshDashboard}`}
        onSignOut={onSignOut}
        session={session}
        onWorkspaceSwitched={onWorkspaceSwitched}
        onWorkspaceSwitchCompleted={onWorkspaceSwitchCompleted}
        workspaceSwitchingEnabled={workspaceSwitchingEnabled}
        focusWorkspaceMenuOnMount={focusWorkspaceMenuOnMount}
        onWorkspaceMenuFocused={onWorkspaceMenuFocused}
      >
        {protectedManifestElement(
          route,
          <DashboardPage
            workspaceId={workspaceId}
            canEdit={canEditDashboard}
            canRefresh={canRefreshDashboard}
            authorizationVersion={dashboardAuthorizationVersion}
          />,
        )}
      </ReportShell>
    )
  }

  return <RedirectToLogin />
}

function App() {
  const location = useLocation()
  const navigate = useNavigate()
  const [authState, setAuthState] = useState<AuthState>({ status: 'loading' })
  const [rolloutFlags, setRolloutFlags] = useState<RolloutFlags>({
    ...CLOSED_ROLLOUT_FLAGS,
  })
  const [workspaceMenuFocusRequest, setWorkspaceMenuFocusRequest] = useState<{
    workspaceId: string
    destination: string
    fromKey: string
  } | null>(null)
  const [sessionContextTransitioning, setSessionContextTransitioning] = useState(false)
  const rolloutLoadGeneration = useRef(0)
  const locationClassification = classifyLocation(location.pathname)
  const suppressBootstrapAuth = locationClassification === 'public'
  const recovery = useSessionRecoveryState()
  // A security change ends every session, this one included. Its notice and any
  // one-time backup codes must outlive the session recovery screen that follows.
  const accountChange = useAccountChange()
  const sessionChanges = useRef<BroadcastChannel | null>(null)

  // A tab only tells its peers to recheck the shared cookie. No session
  // data travels on this channel. Focus and polling also work without it.
  useEffect(() => {
    if (!window.BroadcastChannel) return
    try {
      sessionChanges.current = new BroadcastChannel('etchbi-session')
    } catch {
      return
    }
    return () => {
      sessionChanges.current?.close()
      sessionChanges.current = null
    }
  }, [])

  useEffect(() => {
    let cancelled = false

    async function bootstrapAuth() {
      const rolloutGeneration = ++rolloutLoadGeneration.current
      try {
        const session = await loadSession()
        if (cancelled) return

        if (session) {
          let flags: RolloutFlags = { ...CLOSED_ROLLOUT_FLAGS }
          try {
            flags = await loadRolloutFlags()
          } catch {
            // Server-controlled rollout gates fail closed.
          }
          if (cancelled || rolloutGeneration !== rolloutLoadGeneration.current) return
          setAuthenticatedSession(session)
          setRolloutFlags(flags)
          setAuthState({ status: 'authenticated', session })
          return
        }
      } catch {
        if (cancelled) return
      }

      clearAuthState()
      setRolloutFlags({ ...CLOSED_ROLLOUT_FLAGS })
      if (hasBootstrapAuth() && !suppressBootstrapAuth) {
        enableBootstrapAuth()
        setAuthState({ status: 'authenticated', session: null })
        return
      }
      setAuthState({ status: 'unauthenticated' })
    }

    void bootstrapAuth()

    return () => {
      cancelled = true
    }
  }, [suppressBootstrapAuth])

  const isAuthenticated = authState.status === 'authenticated'
  const activeSession = authState.status === 'authenticated' ? authState.session : null
  const workspaceId = activeSession?.workspace_id ?? getActiveWorkspaceId()
  const appSessionScopeKey =
    authState.status === 'authenticated' && authState.session
      ? `${workspaceId}:${authState.session.role}:${authState.session.capabilities_version}`
      : `${workspaceId}:bootstrap`
  const currentLocationPath = `${location.pathname}${location.search}${location.hash}`
  const switching = workspaceMenuFocusRequest?.workspaceId === workspaceId
  const shouldFocusWorkspaceMenu =
    switching && workspaceMenuFocusRequest.destination === currentLocationPath
  // React Router can commit a navigation after the new session renders.
  // Never mount the previous Report under the destination workspace.
  const leavingWorkspaceRoute =
    switching && !shouldFocusWorkspaceMenu && workspaceMenuFocusRequest.fromKey === location.key

  async function handleLogout() {
    await logout()
    sessionChanges.current?.postMessage(null)
    clearAuthState()
    // UX-016 (P1): a fresh session generation, so any request still in
    // flight under the session just signed out of cannot re-arm recovery
    // (or worse, tear down a later session) if its 401 resolves late.
    bumpAuthEpoch()
    abortAllSSEClients()
    clearDatasetContextCache()
    rolloutLoadGeneration.current += 1
    setRolloutFlags({ ...CLOSED_ROLLOUT_FLAGS })
    setAuthState({ status: 'unauthenticated' })
  }

  function handleLogin(session: AuthSession, loginDestination?: string) {
    // Login and signed-out invitation acceptance can follow a prior session
    // in the same tab. Treat them as full Workspace activation boundaries,
    // not just identity assignments, so no old stream or dataset cache can
    // survive an account transition.
    prepareWorkspaceSession(session, {
      setAuthenticatedSession,
      bumpAuthEpoch,
      abortAllSSEClients,
      clearDatasetContextCache,
    })
    const rolloutGeneration = ++rolloutLoadGeneration.current
    setRolloutFlags({ ...CLOSED_ROLLOUT_FLAGS })
    setAuthState({ status: 'authenticated', session, loginDestination })
    sessionChanges.current?.postMessage(null)
    void loadRolloutFlags()
      .then((flags) => {
        if (rolloutGeneration === rolloutLoadGeneration.current) {
          setRolloutFlags(flags)
        }
      })
      .catch(() => {
        // The default-off state installed above is the safe fallback.
      })
  }

  /**
   * UX-004: the `onSessionRehydrated` App hands to every `useWorkspaceSwitch`
   * call (via `AppShell`/`Sidebar`). By the time this fires,
   * `useWorkspaceSwitch`/`performWorkspaceSwitch` has already updated the
   * `@/lib/auth` session mirror, bumped the auth epoch, aborted every live
   * SSE stream, and cleared the dataset-context cache (in that order) — see
   * `@/lib/workspaceSwitch.ts`. This is the LAST step before routing: it
   * folds the new session into React state, which does three things in one
   * render — `CapabilityProvider` recomputes for the new Workspace,
   * `workspaceId` changes, and the authenticated subtree's Workspace +
   * authorization key remounts every page underneath it so nothing renders
   * against stale Workspace- or role-scoped state.
   */
  function handleWorkspaceSwitched(session: AuthSession) {
    setAuthState({ status: 'authenticated', session })
    sessionChanges.current?.postMessage(null)
  }

  function handleWorkspaceSwitchCompleted(session: AuthSession, destination: string) {
    setWorkspaceMenuFocusRequest({ workspaceId: session.workspace_id, destination, fromKey: location.key })
  }

  function handleWorkspaceMenuFocused() {
    setWorkspaceMenuFocusRequest(null)
  }

  function handleWorkspaceActivated(session: AuthSession) {
    prepareWorkspaceSession(session, {
      setAuthenticatedSession,
      bumpAuthEpoch,
      abortAllSSEClients,
      clearDatasetContextCache,
    })
    handleWorkspaceSwitched(session)
  }

  function handleRecoverySignIn() {
    // The invalid session is already over. A logout request here could
    // revoke a newer sign-in established by another tab.
    const intendedPath = recovery?.code === 'session_invalid' ? recovery.intendedPath : null
    clearAuthState()
    bumpAuthEpoch()
    rolloutLoadGeneration.current += 1
    setRolloutFlags({ ...CLOSED_ROLLOUT_FLAGS })
    // Retire this location until the login navigation commits. Otherwise
    // RedirectToLogin can issue a second redirect without the account scope.
    flushSync(() => setAuthState({ status: 'unauthenticated', leavingKey: location.key }))
    resetSessionRecovery()
    navigate(routePath('login'), {
      replace: true,
      state: intendedPath && activeSession
        ? {
            redirectTo: intendedPath,
            returnUser: activeSession.user_id,
            returnWorkspace: activeSession.workspace_id,
          }
        : null,
    })
  }

  function handleAccountChangeContinue() {
    // The server already ended the session, so no logout request: it could
    // revoke a newer sign-in made in another tab.
    clearAuthState()
    bumpAuthEpoch()
    abortAllSSEClients()
    clearDatasetContextCache()
    rolloutLoadGeneration.current += 1
    setRolloutFlags({ ...CLOSED_ROLLOUT_FLAGS })
    sessionChanges.current?.postMessage(null)
    flushSync(() => setAuthState({ status: 'unauthenticated', leavingKey: location.key }))
    resetSessionRecovery()
    acknowledgeAccountChange()
    navigate(routePath('login'), { replace: true })
  }

  // A Workspace administrator can change another member's role while that
  // member's app is open. Re-read the signed session on focus/visibility and
  // periodically while active so the server's capabilities_version reaches
  // React without requiring a password login or Workspace switch.
  useEffect(() => {
    if (!activeSession) return
    const sessionSnapshot = activeSession
    let cancelled = false
    let refreshing: number | null = null

    async function refreshSessionContext() {
      const epoch = getAuthEpoch()
      if (refreshing === epoch) return
      refreshing = epoch
      const recovering = getSessionRecoveryState() !== null
      try {
        const latest = await revalidateSession()
        if (cancelled || latest === null || epoch !== getAuthEpoch()) return
        const sameIdentityAndWorkspace =
          latest.user_id === sessionSnapshot.user_id &&
          latest.workspace_id === sessionSnapshot.workspace_id
        if (!sameIdentityAndWorkspace || recovering) {
          // Remove the old Workspace/entity tree synchronously. The cookie
          // has already rotated outside this tab, so neither the source nor
          // target session may render against the foreign entity URL while
          // the safe destination is installed.
          flushSync(() => setSessionContextTransitioning(true))
          prepareWorkspaceSession(latest, {
            setAuthenticatedSession,
            bumpAuthEpoch,
            abortAllSSEClients,
            clearDatasetContextCache,
          })
          // Retire the foreign entity route before exposing the externally
          // rotated session to React. Navigating after setAuthState allows a
          // render of the target Workspace against the source entity ids.
          navigate(routePath('datasets'), { replace: true, flushSync: true })
          setAuthState({ status: 'authenticated', session: latest })
          resetSessionRecovery()
          window.setTimeout(() => setSessionContextTransitioning(false), 0)
          return
        }
        if (
          latest.role === sessionSnapshot.role &&
          latest.capabilities_version === sessionSnapshot.capabilities_version
        )
          return

        prepareWorkspaceSession(latest, {
          setAuthenticatedSession,
          bumpAuthEpoch,
          abortAllSSEClients,
          clearDatasetContextCache,
        })
        setAuthState((current) =>
          current.status === 'authenticated' ? { ...current, session: latest } : current,
        )
      } catch {
        // Protected requests retain ownership of typed 401/session recovery.
        // A transient background refresh must not replace the current UI.
      } finally {
        if (refreshing === epoch) refreshing = null
      }
    }

    const channel = sessionChanges.current
    const handleChange = () => {
      // Discard a previous session check, including a late 401 from it.
      bumpAuthEpoch()
      void refreshSessionContext()
    }
    channel?.addEventListener('message', handleChange)
    const handleFocus = () => void refreshSessionContext()
    const handleVisibilityChange = () => {
      if (document.visibilityState === 'visible') void refreshSessionContext()
    }
    const intervalId = window.setInterval(
      () => void refreshSessionContext(),
      SESSION_REVALIDATE_INTERVAL_MS,
    )
    window.addEventListener('focus', handleFocus)
    document.addEventListener('visibilitychange', handleVisibilityChange)

    return () => {
      cancelled = true
      window.clearInterval(intervalId)
      channel?.removeEventListener('message', handleChange)
      window.removeEventListener('focus', handleFocus)
      document.removeEventListener('visibilitychange', handleVisibilityChange)
    }
  }, [activeSession, navigate])

  // Ahead of every other screen, including loading and session recovery: nothing
  // that happens to the dead session may replace codes that cannot be shown again.
  if (accountChange) {
    return <AccountChangeScreen change={accountChange} onContinue={handleAccountChangeContinue} />
  }

  const leavingRecovery = authState.status === 'unauthenticated' && authState.leavingKey === location.key
  if (authState.status === 'loading' || sessionContextTransitioning || leavingWorkspaceRoute || leavingRecovery) {
    return <main aria-label="Loading app" />
  }

  // Central UX-016 recovery transition: one typed 401 (from any of the
  // concurrent requests that might discover it) replaces the whole screen
  // with the terminal state below, rather than letting each failing
  // request's own feature render a page-local error.
  if (recovery) {
    return (
      <SessionRecoveryScreen
        code={recovery.code}
        otherWorkspaces={recovery.otherWorkspaces}
        onSignIn={handleRecoverySignIn}
      />
    )
  }

  // UX-006 Slice B: `null` here is the dev bootstrap-auth escape hatch
  // (`authState.session` stays `null` under `status: 'authenticated'` only
  // via App's own bootstrap fallback below) — `CapabilityProvider` grants
  // every capability in that case. An 'unauthenticated' status also passes
  // `null`, but no `ProtectedRoute` renders on that branch (it's all
  // `Navigate to /login`), so it is inert there.
  const sessionForCapabilities = activeSession

  return (
    <CapabilityProvider session={sessionForCapabilities}>
      <Routes>
        {publicRoute(
          'login',
          (
            // UX-004 item 6: a hard-coded `<Navigate to="/datasets"/>` here
            // used to race `LoginPage`'s own `redirectTo`-aware navigate —
            // `handleLogin` flips `isAuthenticated` the instant a submit
            // resolves, which can swap THIS ternary to the Navigate branch
            // before `LoginPage`'s own navigation commits. `LoginPage`
            // therefore passes the destination it has already sanitized and,
            // for a chosen Workspace, capability/entity-validated. Both
            // branches use that exact result, so an unsafe pre-choice route
            // cannot briefly mount under the selected session.
            isAuthenticated ? (
              <Navigate
                to={
                  authState.loginDestination ??
                  loginReturnPath(location.state, activeSession) ??
                  routePath('datasets')
                }
                replace
              />
            ) : (
              <LoginPage onLogin={handleLogin} />
            )
          ),
        )}
        {publicRoute(
          'setup',
          // First-run setup renders whether or not a session exists: creating
          // the admin account activates a session here, and the model step
          // must stay on screen after that. The page itself leaves for
          // login once setup is done (see SetupPage).
          <SetupPage onLogin={handleLogin} />,
        )}
        {publicRoute(
          'acceptInvitation',
          (
            // UX-004 item 1: no blanket redirect for an authenticated
            // visitor — the page itself now renders the matching/mismatched/
            // already-member/invalid-invitation states for a signed-in
            // caller. `sessionForCapabilities` is `null` for BOTH a genuine
            // signed-out visitor and the dev bootstrap-auth fallback (which
            // carries no session object to compare an email against), and
            // the page already treats `null` as "render the signed-out
            // form" — exactly the fallback bootstrap needs too.
            sessionForCapabilities !== null && !rolloutFlags.active_workspace_switching ? (
              <Navigate to={routePath('datasets')} replace />
            ) : (
              <AcceptInvitationPage
                session={sessionForCapabilities}
                onLogin={handleLogin}
                onWorkspaceActivated={handleWorkspaceActivated}
                onSignOut={handleLogout}
              />
            )
          ),
        )}

        {sessionDependentRoute(
          'dashboardDetail',
          (route) => (
            <DashboardRouteGate
              route={route}
              isAuthenticated={isAuthenticated}
              workspaceId={workspaceId}
              session={sessionForCapabilities}
              onSignOut={handleLogout}
              onWorkspaceSwitched={handleWorkspaceSwitched}
              onWorkspaceSwitchCompleted={handleWorkspaceSwitchCompleted}
              workspaceSwitchingEnabled={rolloutFlags.active_workspace_switching}
              focusWorkspaceMenuOnMount={shouldFocusWorkspaceMenu}
              onWorkspaceMenuFocused={handleWorkspaceMenuFocused}
            />
          ),
        )}
        {sessionDependentRoute(
          'dashboardDetailLegacy',
          () => <LegacyArtifactRedirect kind="report" />,
        )}

        {sessionDependentRoute('assistantConsent', () =>
          isAuthenticated ? (
            <AssistantConsentPage key={appSessionScopeKey} session={activeSession} />
          ) : (
            <RedirectToLogin />
          ),
        )}
        {/* All other routes: wrapped in AppShell */}
        <Route
          path="/*"
          element={
            isAuthenticated ? (
              // UX-004/UX-006: keyed on the active Workspace and server
              // authorization generation — see `DashboardRouteGate` above.
              // Both Workspace switches and same-Workspace role changes must
              // retire stale entity access across this subtree.
              <AppShell
                key={appSessionScopeKey}
                onSignOut={handleLogout}
                session={sessionForCapabilities}
                onWorkspaceSwitched={handleWorkspaceSwitched}
                onWorkspaceSwitchCompleted={handleWorkspaceSwitchCompleted}
                workspaceSwitchingEnabled={rolloutFlags.active_workspace_switching}
                focusWorkspaceMenuOnMount={shouldFocusWorkspaceMenu}
                onWorkspaceMenuFocused={handleWorkspaceMenuFocused}
              >
                <Routes>
                  {appShellRoute('root', <Navigate to={routePath('datasets')} replace />)}
                  {appShellRoute('datasets', <DatasetsListPage workspaceId={workspaceId} />)}
                  {appShellRoute('datasetNew', <ConfiguratorPage />)}
                  {appShellRoute('datasetConfigure', <ConfiguratorPage />)}
                  {appShellRoute('connections', <ConnectionsPage />)}
                  {appShellRoute('connectionNew', <AddConnectionPage />)}
                  {appShellRoute('connectionDetail', <ConnectionDetailPage />)}
                  {appShellRoute('datasetIndex', <DatasetIndexRedirect />)}
                  {appShellRoute('datasetSettings', <DatasetSettingsPage />)}
                  {appShellRoute('datasetChat', <ConversationWorkspace />)}
                  {appShellRoute('datasetConversation', <ConversationWorkspace />)}
                  {appShellRoute('datasetChatLegacy', <LegacyChatRedirect />)}
                  {appShellRoute('datasetConversationLegacy', <LegacyConversationRedirect />)}
                  {appShellRoute('datasetPins', <PinsPage workspaceId={workspaceId} />)}
                  {appShellRoute('datasetPinsLegacy', <LegacyArtifactRedirect kind="answers" />)}
                  {appShellRoute(
                    'datasetDashboards',
                    <DashboardsListPage workspaceId={workspaceId} />,
                  )}
                  {appShellRoute('datasetDashboardsLegacy', <LegacyArtifactRedirect kind="reports" />)}
                  {appShellRoute('workspaceSettings', <WorkspaceSettingsPage />)}
                  {appShellRoute('adminJobs', <JobsPage />)}
                  {appShellRoute('adminVersions', <VersionsPage />)}
                  {appShellRoute('adminWidgetCatalog', <WidgetCatalogPage />)}
                  {import.meta.env.DEV && appShellRoute('health', <HealthPage />)}
                  {/* UX-007 Slice C — the authenticated catch-all. Without it
                      an unknown path matched the outer '/*', mounted this
                      shell, and then matched nothing here: chrome around an
                      empty main. Kept LAST so it can never shadow a real
                      route. */}
                  {appShellRoute('notFound', <NotFoundScreen />)}
                </Routes>
              </AppShell>
            ) : (
              <RedirectToLogin />
            )
          }
        />
      </Routes>
    </CapabilityProvider>
  )
}

export default App
