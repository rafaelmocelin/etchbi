import { EtchBILogo } from '@/components/EtchBILogo'
import { useEffect, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { RecoveryForm } from '@/features/auth/RecoveryForm'
import { SecondFactorField } from '@/features/auth/SecondFactorField'
import { isSecondFactorRequired, LAST_BACKUP } from '@/features/auth/secondFactor'
import { announceAccountChange } from '@/features/auth/accountChange'
import { replaceBackupCodes } from '@/features/auth/securityApi'

import {
  AuthApiError,
  AuthResponseUnreadableError,
  listMemberships,
  loadSession,
  login,
  switchWorkspace,
  type AuthSession,
  type Membership,
} from '@/features/auth/api'
import { loadRolloutFlags } from '@/features/rollout/api'
import { getSetupStatus } from '@/features/setup/api'
import { shouldRedirectLoginToSetup } from '@/features/setup/setupForm'
import { routePath } from '@/lib/routePolicy'
import { loginReturnPath } from '@/lib/sessionRecovery'
import {
  resolveWorkspaceSwitchSession,
  resolveSwitchDestination,
  workspaceSwitchErrorCopy,
} from '@/lib/workspaceSwitch'

interface LoginPageProps {
  onLogin: (session: AuthSession, destination?: string) => void
}

export function LoginPage({ onLogin }: LoginPageProps) {
  const navigate = useNavigate()
  const location = useLocation()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  // The second step appears only after the server asks for it. The password stays
  // in memory so the retry carries both, and the entered fields survive a failure.
  const [code, setCode] = useState('')
  const [lastBackup, setLastBackup] = useState(false)
  const [codeRequested, setCodeRequested] = useState(false)
  const [codeAttempt, setCodeAttempt] = useState(0)
  const codeInputRef = useRef<HTMLInputElement>(null)
  const [recovering, setRecovering] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [workspaceChoice, setWorkspaceChoice] = useState<{
    session: AuthSession
    memberships: Membership[] | null
    loadFailed: boolean
  } | null>(null)
  const workspaceChoiceHeadingRef = useRef<HTMLHeadingElement>(null)
  const showsWorkspaceChoice = workspaceChoice !== null

  useEffect(() => {
    if (showsWorkspaceChoice) {
      workspaceChoiceHeadingRef.current?.focus()
    }
  }, [showsWorkspaceChoice])

  // A fresh install has no usable admin yet, so send the visitor to first-run
  // setup. A failed status check stays on login without a message.
  useEffect(() => {
    let cancelled = false
    getSetupStatus()
      .then((status) => {
        if (!cancelled && shouldRedirectLoginToSetup(status)) {
          navigate(routePath('setup'), { replace: true })
        }
      })
      .catch(() => {
        // Stay on the sign-in form.
      })
    return () => {
      cancelled = true
    }
  }, [navigate])

  async function resolveMembershipSession(workspaceId: string): Promise<AuthSession> {
    const resolved = await resolveWorkspaceSwitchSession(workspaceId, {
      switchWorkspace,
      loadSession,
    })
    if (!resolved.ok) throw resolved.error
    return resolved.session
  }

  async function activateSession(session: AuthSession) {
    const path = loginReturnPath(location.state, session) ?? routePath('datasets')
    const destination = await resolveSwitchDestination(path, session, fetch)
    onLogin(session, destination)
    navigate(destination, { replace: true })
  }

  useEffect(() => {
    if (codeAttempt > 0) codeInputRef.current?.focus()
  }, [codeAttempt])

  async function renewCodes() {
    if (!lastBackup || isSubmitting) return
    setIsSubmitting(true)
    setErrorMessage(null)
    try {
      const backupCodes = await replaceBackupCodes(email, password, code)
      setCode('')
      setPassword('')
      announceAccountChange({ kind: 'backup_codes_replaced', backupCodes })
    } catch (error) {
      setErrorMessage(error instanceof AuthApiError ? error.message : 'Could not replace your codes.')
    } finally {
      setIsSubmitting(false)
    }
  }

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (lastBackup || isSubmitting) return
    setIsSubmitting(true)
    setErrorMessage(null)
    setNotice(null)

    try {
      const session = await loginAndResync(email, password, codeRequested ? code : undefined)
      setCode('')
      let workspaceChoiceEnabled = false
      try {
        const flags = await loadRolloutFlags()
        workspaceChoiceEnabled = flags.active_workspace_switching
      } catch {
        // The server-controlled session-identity rollout fails closed: keep
        // the server-selected current Workspace and do not expose the choice.
      }

      if (workspaceChoiceEnabled) {
        setPassword('')
        setCodeRequested(false)
        setWorkspaceChoice({ session, memberships: null, loadFailed: false })
        try {
          const memberships = await listMemberships()
          if (memberships.length > 1) {
            setWorkspaceChoice({ session, memberships, loadFailed: false })
            return
          }
          const authoritativeSession = memberships[0]
            ? await resolveMembershipSession(memberships[0].workspace_id)
            : await requireCurrentSession()
          setWorkspaceChoice(null)
          await activateSession(authoritativeSession)
          return
        } catch {
          setWorkspaceChoice({ session, memberships: null, loadFailed: true })
          return
        }
      }
      const destination = loginReturnPath(location.state, session) ?? routePath('datasets')
      onLogin(session, destination)
      navigate(destination, { replace: true })
    } catch (error) {
      if (error instanceof AuthApiError && error.code === LAST_BACKUP) {
        setLastBackup(true)
      } else if (isSecondFactorRequired(error)) {
        // A correct password that needs a code. The prompt sits beside the field,
        // so no error banner.
        setCodeRequested(true)
        setCode('')
        setCodeAttempt((attempt) => attempt + 1)
      } else {
        // A wrong code is spent. A throttle did not look at it, so it is kept.
        if (codeRequested && !(error instanceof AuthApiError && error.status === 429)) {
          setCode('')
        }
        if (codeRequested) setCodeAttempt((attempt) => attempt + 1)
        setErrorMessage(
          error instanceof AuthApiError ? error.message : 'Unable to sign in right now.',
        )
      }
    } finally {
      setIsSubmitting(false)
    }
  }

  async function handleWorkspaceSelect(membership: Membership) {
    if (!workspaceChoice || isSubmitting) return
    setIsSubmitting(true)
    setErrorMessage(null)
    try {
      // `is_current` and the Login response are snapshots taken before this
      // click. The cookie can change in another tab or after an unreadable
      // response, so every explicit choice — including the row labelled
      // Current — is revalidated by the server before client activation.
      const selectedSession = await resolveMembershipSession(membership.workspace_id)
      await activateSession(selectedSession)
    } catch (error) {
      setErrorMessage(
        error instanceof AuthApiError
          ? workspaceSwitchErrorCopy(error.code)
          : "Couldn't switch workspaces. Try again.",
      )
    } finally {
      setIsSubmitting(false)
    }
  }

  async function retryMemberships() {
    if (!workspaceChoice || isSubmitting) return
    const { session } = workspaceChoice
    setIsSubmitting(true)
    setErrorMessage(null)
    setWorkspaceChoice({ session, memberships: null, loadFailed: false })
    try {
      const memberships = await listMemberships()
      if (memberships.length <= 1) {
        const authoritativeSession = memberships[0]
          ? await resolveMembershipSession(memberships[0].workspace_id)
          : await requireCurrentSession()
        await activateSession(authoritativeSession)
        return
      }
      setWorkspaceChoice({ session, memberships, loadFailed: false })
    } catch {
      setWorkspaceChoice({ session, memberships: null, loadFailed: true })
    } finally {
      setIsSubmitting(false)
    }
  }

  if (workspaceChoice) {
    return (
      <LoginShell>
        <div style={{ display: 'grid', gap: 8 }}>
          <EtchBILogo />
          <h1 ref={workspaceChoiceHeadingRef} tabIndex={-1} className="auth-heading">
            Choose a workspace
          </h1>
          <p className="auth-supporting-copy">
            You belong to more than one workspace. Choose where to continue.
          </p>
        </div>

        <div
          aria-busy={isSubmitting || undefined}
          style={{ display: 'grid', gap: 10, marginTop: 24 }}
        >
          {workspaceChoice.loadFailed ? (
            <>
              <Banner variant="negative" role="alert" className="auth-alert">
                You're signed in, but we couldn't load your workspaces.
              </Banner>
              <Button
                variant="outline"
                type="button"
                disabled={isSubmitting}
                onClick={() => void retryMemberships()}
                className="auth-workspace-button"
              >
                Retry
              </Button>
              <Button
                variant="outline"
                type="button"
                disabled={isSubmitting}
                onClick={() =>
                  void handleWorkspaceSelect({
                    workspace_id: workspaceChoice.session.workspace_id,
                    workspace_name: workspaceChoice.session.workspace_name,
                    role: workspaceChoice.session.role,
                    is_current: true,
                  })
                }
                className="auth-workspace-button"
              >
                Continue with {workspaceChoice.session.workspace_name}
              </Button>
            </>
          ) : workspaceChoice.memberships === null ? (
            <p role="status" className="auth-supporting-copy">
              Loading workspaces…
            </p>
          ) : (
            workspaceChoice.memberships.map((membership) => (
              <Button
                variant="outline"
                key={membership.workspace_id}
                type="button"
                title={membership.workspace_name}
                disabled={isSubmitting}
                onClick={() => void handleWorkspaceSelect(membership)}
                className="auth-workspace-button"
              >
                <span className="auth-workspace-name">{membership.workspace_name}</span>
                <span className="auth-workspace-role">
                  {membership.role}
                  {membership.is_current ? ' · Current' : ''}
                </span>
              </Button>
            ))
          )}

          {errorMessage ? (
            <Banner variant="negative" role="alert" className="auth-alert">
              {errorMessage}
            </Banner>
          ) : null}
        </div>
      </LoginShell>
    )
  }

  if (recovering) {
    return (
      <LoginShell>
        <EtchBILogo />
        <RecoveryForm
          initialEmail={email}
          onCancel={() => setRecovering(false)}
          onReset={(resetEmail) => {
            setEmail(resetEmail)
            setPassword('')
            setCode('')
            setCodeRequested(false)
            setNotice(
              'Password reset. Every sign-in and assistant connection for this account has ended. Sign in with your new password.',
            )
            setRecovering(false)
          }}
        />
      </LoginShell>
    )
  }

  return (
    <LoginShell>
      <div style={{ display: 'grid', gap: 8 }}>
        <EtchBILogo />
        <h1 className="auth-heading">Sign in</h1>
        <p className="auth-supporting-copy">Use your existing workspace member account.</p>
      </div>

      <form onSubmit={handleSubmit} className="auth-sign-in-form">
        <label htmlFor="login-email" style={{ display: 'grid', gap: 6 }}>
          <span className="auth-field-label">Email</span>
          <Input
            id="login-email"
            aria-label="Email"
            autoComplete="email"
            type="email"
            value={email}
            onChange={(event) => {
              setEmail(event.target.value)
              setLastBackup(false)
              // A different account may not need a code.
              setCodeRequested(false)
              setCode('')
            }}
            required
            className="auth-input"
          />
        </label>

        <label htmlFor="login-password" style={{ display: 'grid', gap: 6 }}>
          <span className="auth-field-label">Password</span>
          <Input
            id="login-password"
            aria-label="Password"
            autoComplete="current-password"
            type="password"
            value={password}
            onChange={(event) => {
              setLastBackup(false)
              setPassword(event.target.value)
            }}
            required
            className="auth-input"
          />
        </label>

        {codeRequested ? (
          <SecondFactorField
            id="login-code"
            value={code}
            onChange={(value) => {
              setLastBackup(false)
              setCode(value)
            }}
            inputRef={codeInputRef}
          />
        ) : null}

        {notice ? (
          <Banner variant="positive" role="status" className="auth-alert">
            {notice}
          </Banner>
        ) : null}

        {errorMessage ? (
          <Banner variant="negative" role="alert" className="auth-alert">
            {errorMessage}
          </Banner>
        ) : null}

        {lastBackup ? (
          <>
            <Banner variant="warning" role="status" className="auth-alert">
              This is your last backup code. Replace it with ten new ones, then sign in
              again. This ends all sign-ins and assistant connections. Your authenticator
              stays on. You can also enter a code from your app instead.
            </Banner>
            <Button type="button" disabled={isSubmitting} onClick={() => void renewCodes()}>
              {isSubmitting ? 'Replacing codes…' : 'Get new backup codes'}
            </Button>
          </>
        ) : (
          <Button type="submit" disabled={isSubmitting} className="auth-primary-button">
            {isSubmitting ? 'Signing in...' : 'Sign in'}
          </Button>
        )}
        <button
          type="button"
          className="auth-link"
          disabled={isSubmitting}
          onClick={() => {
            setErrorMessage(null)
            setNotice(null)
            setLastBackup(false)
            setCode('')
            setRecovering(true)
          }}
        >
          Forgot password?
        </button>
      </form>
    </LoginShell>
  )
}

async function loginAndResync(
  email: string,
  password: string,
  code?: string,
): Promise<AuthSession> {
  try {
    // The code is a third argument only once one was requested, so a plain
    // sign-in is the same two-argument call it has always been.
    return code === undefined ? await login(email, password) : await login(email, password, code)
  } catch (error) {
    if (!(error instanceof AuthResponseUnreadableError)) throw error

    try {
      const trueSession = await loadSession()
      if (trueSession) return trueSession
    } catch {
      // Preserve the response-phase error below. A raw network failure does
      // not enter this branch and never triggers speculative session sync.
    }
    throw error
  }
}

async function requireCurrentSession(): Promise<AuthSession> {
  const session = await loadSession()
  if (!session) {
    throw new Error('No active session is available.')
  }
  return session
}

function LoginShell({ children }: { children: React.ReactNode }) {
  return (
    <main aria-label="Login page" className="auth-page">
      <section className="auth-surface auth-login-surface">{children}</section>
    </main>
  )
}
