import { useEffect, useMemo, useState } from 'react'
import { useLocation } from 'react-router-dom'

import { CommandPalette } from '@/components/CommandPalette'
import { Sidebar } from '@/components/Sidebar'
import type { AuthSession } from '@/features/auth/api'
import { useRouteDatasetId } from '@/lib/useDatasetContext'
import { useWorkspaceIdentity } from '@/lib/useWorkspaceIdentity'
import {
  WorkspaceSwitchGuardContext,
  type WorkspaceSwitchGuard,
} from '@/lib/workspaceSwitchGuard'

interface AppShellProps {
  children: React.ReactNode
  onSignOut?: () => void | Promise<void>
  /**
   * UX-004: the caller's real session, when one exists — `undefined`/`null`
   * under the dev bootstrap-auth fallback, which carries no session object
   * at all. When present, identity (Workspace name, email, role) is read
   * straight off it instead of the separate `/me` fetch below, and the
   * account-area footer gets the Workspace switcher; when absent, `AppShell`
   * falls back to `useWorkspaceIdentity`'s own fetch exactly as before.
   */
  session?: AuthSession | null
  /** Folded into the same session-rehydration App owns — see
   * `useWorkspaceSwitch`'s `onSessionRehydrated`. */
  onWorkspaceSwitched?: (session: AuthSession) => void
  onWorkspaceSwitchCompleted?: (session: AuthSession, destination: string) => void
  workspaceSwitchingEnabled?: boolean
  focusWorkspaceMenuOnMount?: boolean
  onWorkspaceMenuFocused?: () => void
}

import {
  CanvasPresenceProvider,
  readCollapsePreference,
} from './canvasPresence'

const STORAGE_KEY = 'sidebar-collapsed'

function readStoredPref(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEY) === 'true'
  } catch {
    return false
  }
}

export function AppShell({
  children,
  onSignOut,
  session,
  onWorkspaceSwitched,
  onWorkspaceSwitchCompleted,
  workspaceSwitchingEnabled = false,
  focusWorkspaceMenuOnMount = false,
  onWorkspaceMenuFocused,
}: AppShellProps) {
  const { pathname } = useLocation()
  const datasetId = useRouteDatasetId()
  const [isNarrow, setIsNarrow] = useState(
    () => window.matchMedia('(max-width: 1023px)').matches,
  )
  const [userPrefCollapsed, setUserPrefCollapsed] = useState(readStoredPref)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [canvasOpen, setCanvasOpen] = useState(false)
  const canvasPresenceValue = useMemo(
    () => ({ canvasOpen, setCanvasOpen }),
    [canvasOpen],
  )
  const [workspaceSwitchGuard, setWorkspaceSwitchGuard] =
    useState<WorkspaceSwitchGuard | null>(null)
  const workspaceSwitchGuardValue = useMemo(
    () => ({ guard: workspaceSwitchGuard, setGuard: setWorkspaceSwitchGuard }),
    [workspaceSwitchGuard],
  )
  // Only fetch the separate `/me` identity when there is no real session to
  // read it off already (see the `session` prop doc above).
  const fetchedIdentity = useWorkspaceIdentity(!session)
  const workspaceName = session ? session.workspace_name ?? '' : fetchedIdentity?.workspaceName
  const userEmail = session ? session.user_email : fetchedIdentity?.userEmail

  useEffect(() => {
    const mq = window.matchMedia('(max-width: 1023px)')
    const handler = (e: MediaQueryListEvent) => setIsNarrow(e.matches)
    mq.addEventListener('change', handler)
    return () => mq.removeEventListener('change', handler)
  }, [])

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setPaletteOpen(true)
      }
    }

    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [])

  function handleToggle() {
    // Toggling from an auto-collapsed state should expand, not re-collapse.
    const next = !collapsed
    setUserPrefCollapsed(next)
    try {
      localStorage.setItem(STORAGE_KEY, String(next))
    } catch {
      // localStorage unavailable in some private-browsing modes
    }
  }

  // A canvas sharing the viewport collapses the app sidebar *by default*, and
  // only for someone who has never touched the toggle — `readCollapsePreference`
  // returns null in exactly that case. An explicit choice, either way, wins.
  const hasSidebarPreference = readCollapsePreference(STORAGE_KEY) !== null
  const collapsed =
    isNarrow || userPrefCollapsed || (canvasOpen && !hasSidebarPreference)

  return (
    <WorkspaceSwitchGuardContext.Provider value={workspaceSwitchGuardValue}>
      <CanvasPresenceProvider value={canvasPresenceValue}>
      <div className="app-shell" style={{ display: 'flex', height: '100vh' }}>
        {paletteOpen && (
          <CommandPalette
            currentDatasetId={datasetId}
            open
            onOpenChange={setPaletteOpen}
          />
        )}
        <Sidebar
          activePath={pathname}
          collapsed={collapsed}
          onToggle={isNarrow ? undefined : handleToggle}
          workspaceName={workspaceName}
          userEmail={userEmail}
          role={session?.role}
          session={session ?? null}
          onSignOut={onSignOut}
          onWorkspaceSwitched={onWorkspaceSwitched}
          onWorkspaceSwitchCompleted={onWorkspaceSwitchCompleted}
          workspaceSwitchingEnabled={workspaceSwitchingEnabled}
          focusWorkspaceMenuOnMount={focusWorkspaceMenuOnMount}
          onWorkspaceMenuFocused={onWorkspaceMenuFocused}
        />
        <div style={{ flex: 1, minWidth: 0, overflow: 'auto' }}>{children}</div>
      </div>
      </CanvasPresenceProvider>
    </WorkspaceSwitchGuardContext.Provider>
  )
}
