import { useEffect, useState } from 'react'
import { authFetch, getActiveWorkspaceId } from '@/lib/auth'

export interface WorkspaceIdentity {
  workspaceName: string
  userEmail: string
}

/**
 * @param enabled Defaults to `true`. `AppShell` passes `false` when it
 * already has a real `AuthSession` to source identity from (UX-004) — that
 * session already carries `workspace_name`/`user_email`/`role`, so hitting
 * this separate `/me` endpoint too would be a redundant round trip on every
 * mount. Left `true` for `WorkspaceSettingsPage` and for `AppShell`'s own
 * dev-bootstrap-auth fallback, where no session object exists to read from.
 */
export function useWorkspaceIdentity(enabled: boolean = true): WorkspaceIdentity | null {
  const [identity, setIdentity] = useState<WorkspaceIdentity | null>(null)

  useEffect(() => {
    if (!enabled) return

    let cancelled = false
    const workspaceId = getActiveWorkspaceId()

    authFetch(`/api/workspaces/${workspaceId}/me`)
      .then((r) => (r.ok ? (r.json() as Promise<{ workspace_name: string; user_email: string }>) : null))
      .then((data) => {
        if (cancelled || !data) return
        setIdentity({ workspaceName: data.workspace_name, userEmail: data.user_email })
      })
      .catch(() => {/* silently degrade — footer shows nothing */})

    return () => {
      cancelled = true
    }
  }, [enabled])

  return identity
}
