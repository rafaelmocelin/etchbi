/**
 * UX-004 — the React seam for the account-area Workspace switcher (used by
 * `Sidebar`'s footer). All ordering/decision logic lives in the pure
 * `@/lib/workspaceSwitch` module so it stays testable without rendering;
 * this hook wires in the real dependencies (network calls, real router
 * navigation) and owns the one thing that genuinely needs component
 * lifetime — the in-flight ref that blocks a duplicate submission from
 * firing a second `switch-workspace` request while the first is still
 * resolving (a fast double-click must produce exactly one request).
 */
import { useCallback, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'

import {
  AuthApiError,
  loadSession as apiLoadSession,
  switchWorkspace as apiSwitchWorkspace,
  type AuthSession,
} from '@/features/auth/api'
import { authFetch, bumpAuthEpoch, setAuthenticatedSession } from '@/lib/auth'
import { clearDatasetContextCache } from '@/lib/datasetContextCache'
import { abortAllSSEClients } from '@/lib/sseClient'
import { performWorkspaceSwitch, resolveSwitchDestination } from '@/lib/workspaceSwitch'

export interface WorkspaceSwitchError {
  code: string
  message: string
}

export interface UseWorkspaceSwitchResult {
  isSwitching: boolean
  error: WorkspaceSwitchError | null
  switchTo: (workspaceId: string) => Promise<WorkspaceSwitchOutcome>
  clearError: () => void
}

export type WorkspaceSwitchOutcome = 'switched' | 'rejected' | 'ignored'

function toWorkspaceSwitchError(error: unknown): WorkspaceSwitchError {
  if (error instanceof AuthApiError) {
    return { code: error.code, message: error.message }
  }
  return { code: 'unknown', message: 'Unable to switch workspace right now.' }
}

/**
 * @param onSessionRehydrated Called with the new session the moment it is
 * safe to render against — after SSE abort and cache clearing, before
 * routing. The caller (App.tsx) is expected to fold this into the same
 * React state update that feeds `CapabilityProvider` and the
 * Workspace-keyed remount, so capabilities and every mounted page pick up
 * the new Workspace atomically.
 */
export function useWorkspaceSwitch(
  onSessionRehydrated: (session: AuthSession) => void,
  onWorkspaceSwitchCompleted?: (session: AuthSession, destination: string) => void,
): UseWorkspaceSwitchResult {
  const [isSwitching, setIsSwitching] = useState(false)
  const [error, setError] = useState<WorkspaceSwitchError | null>(null)
  const inFlight = useRef(false)
  const location = useLocation()
  const navigate = useNavigate()

  const switchTo = useCallback(
    async (workspaceId: string) => {
      // Blocks a duplicate submission — a second click while the first
      // request is still in flight is a no-op, not a second request.
      if (inFlight.current) {
        return 'ignored' as const
      }
      inFlight.current = true
      setIsSwitching(true)
      setError(null)

      const currentPath = `${location.pathname}${location.search}${location.hash}`
      const result = await performWorkspaceSwitch(workspaceId, {
        switchWorkspace: apiSwitchWorkspace,
        abortAllSSEClients,
        clearDatasetContextCache,
        setAuthenticatedSession,
        bumpAuthEpoch,
        resolveDestination: (path, targetSession) =>
          resolveSwitchDestination(path, targetSession, authFetch),
        rehydrateSession: onSessionRehydrated,
        navigate: (path) => navigate(path),
        onNavigationRequested: onWorkspaceSwitchCompleted,
        currentPath,
        loadSession: apiLoadSession,
      })

      inFlight.current = false
      setIsSwitching(false)

      if (!result.ok) {
        // UX-004 item 7: a rejected switch throws before any teardown step
        // runs (see `performWorkspaceSwitch`), so the caller's existing
        // session/shell is already untouched by construction — this only
        // has to surface the message.
        setError(toWorkspaceSwitchError(result.error))
        return 'rejected' as const
      }
      return 'switched' as const
    },
    [
      location.hash,
      location.pathname,
      location.search,
      navigate,
      onSessionRehydrated,
      onWorkspaceSwitchCompleted,
    ],
  )

  return { isSwitching, error, switchTo, clearError: () => setError(null) }
}
