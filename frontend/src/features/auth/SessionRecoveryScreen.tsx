import { EtchBILogo } from '@/components/EtchBILogo'
import type { OtherWorkspace, SessionInvalidCode } from '@/lib/sessionRecovery'
import { Button } from '@/components/ui/button'
import { Panel } from '@/components/ui/panel'

interface SessionRecoveryScreenProps {
  code: SessionInvalidCode
  otherWorkspaces: OtherWorkspace[]
  onSignIn: () => void
}

const HEADINGS: Record<SessionInvalidCode, string> = {
  membership_revoked: 'Access revoked',
  session_invalid: 'Your session has ended',
  workspace_unavailable: 'Workspace unavailable',
}

function primaryCopy(code: SessionInvalidCode): string {
  switch (code) {
    case 'membership_revoked':
      return 'Your access to this workspace has been removed.'
    case 'workspace_unavailable':
      return 'This workspace is no longer available.'
    case 'session_invalid':
    default:
      return 'Sign in again to continue.'
  }
}

function otherWorkspacesCopy(otherWorkspaces: OtherWorkspace[]): string {
  const names = otherWorkspaces.map((workspace) => workspace.workspace_name)
  const list =
    names.length === 1
      ? names[0]
      : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
  const noun = otherWorkspaces.length === 1 ? 'workspace' : 'workspaces'
  return `You still belong to ${otherWorkspaces.length} other ${noun} (${list}). Sign in again to continue there.`
}

export function SessionRecoveryScreen({
  code,
  otherWorkspaces,
  onSignIn,
}: SessionRecoveryScreenProps) {
  const hasOtherWorkspaces = otherWorkspaces.length > 0

  return (
    <main
      aria-label="Session recovery page"
      style={{
        minHeight: '100vh',
        display: 'grid',
        placeItems: 'center',
        padding: 24,
      }}
      className="system-screen system-screen--recovery"
    >
      <Panel className="system-screen__panel system-screen__panel--recovery">
        <div style={{ display: 'grid', gap: 8 }}>
          <EtchBILogo />
          <h1 className="system-screen__heading system-screen__heading--recovery">
            {HEADINGS[code]}
          </h1>
          <p className="system-screen__body">{primaryCopy(code)}</p>
          {hasOtherWorkspaces ? (
            <p className="system-screen__body">{otherWorkspacesCopy(otherWorkspaces)}</p>
          ) : null}
        </div>

        <div style={{ display: 'grid', gap: 12, marginTop: 24 }}>
          <Button type="button" onClick={onSignIn} className="system-screen__action">
            Sign in again
          </Button>
          <p className="system-screen__note">
            {code === 'membership_revoked'
              ? 'Think this is a mistake? Contact your workspace admin to request access.'
              : 'If this keeps happening, contact your workspace admin for help.'}
          </p>
        </div>
      </Panel>
    </main>
  )
}
