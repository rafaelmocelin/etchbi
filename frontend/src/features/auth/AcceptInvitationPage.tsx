import { EtchBILogo } from '@/components/EtchBILogo'
import { useEffect, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'

import {
  acceptInvitation,
  acceptInvitationAuthenticated,
  AuthApiError,
  AuthResponseUnreadableError,
  getInvitation,
  loadSession,
  switchWorkspace,
  type AuthSession,
  type InvitationDetails,
} from '@/features/auth/api'
import { newPasswordError, PASSWORD_RULE_HINT } from '@/features/auth/passwordPolicy'
import { SecondFactorField } from '@/features/auth/SecondFactorField'
import { isSecondFactorRequired } from '@/features/auth/secondFactor'
import { routePath } from '@/lib/routePolicy'

interface AcceptInvitationPageProps {
  /**
   * UX-004: the caller's current session, or `null` when signed out — or
   * under the dev bootstrap-auth fallback, which carries no session object
   * to compare an email against (see `@/lib/auth`'s `hasBootstrapAuth`).
   * `null` renders exactly the pre-existing signed-out acceptance form
   * below; a real session renders one of the new signed-in states instead.
   */
  session: AuthSession | null
  onLogin: (session: AuthSession) => void
  /** Signed-in acceptance is a Workspace transition, so App must run the
   * same cache/stream/session activation lifecycle as its switcher. */
  onWorkspaceActivated: (session: AuthSession) => void
  /** Required for the mismatched-account state's "sign out" action. Absent
   * only in tests that don't exercise that branch. */
  onSignOut?: () => void | Promise<void>
}

// UX-004: every recovery/error state maps to a backend error CODE, never to
// parsed `detail` copy — the backend's wire text is not a UI contract, and
// two near-identical strings for the same code ("invalid" vs "not valid")
// would be an accident of phrasing, not a decision. Shared between the
// invitation LOAD failure (unauthenticated-agnostic — the lookup happens
// before we know signed-in state) and the signed-in accept failure, since
// both surfaces reuse the same finite vocabulary
// (`backend/storage/invitations.py`'s `_accept_invitation_atomic`).
const INVITATION_ERROR_COPY: Record<string, string> = {
  InvalidInvitationToken: 'This invitation link is not valid.',
  InvitationExpired: 'This invitation has expired.',
  InvitationRevoked: 'This invitation has been revoked.',
  InvitationAlreadyAccepted: 'This invitation has already been accepted.',
}

const INVITATION_EXPIRY_FORMATTER = new Intl.DateTimeFormat('en-US', {
  year: 'numeric',
  month: 'short',
  day: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
  timeZone: 'UTC',
  timeZoneName: 'short',
})

function invitationErrorCopy(code: string | null): string {
  if (code !== null && code in INVITATION_ERROR_COPY) {
    return INVITATION_ERROR_COPY[code]
  }
  return 'Unable to load this invitation right now.'
}

function isTerminalInvitationError(code: string | null): code is string {
  return code !== null && code in INVITATION_ERROR_COPY
}

function normalizeEmail(email: string): string {
  return email.trim().toLowerCase()
}

type SignedInAcceptOutcome =
  | { kind: 'already_member' }
  | { kind: 'email_mismatch' }
  | { kind: 'invitation_error'; code: string }
  | { kind: 'unknown' }

function classifySignedInAcceptError(error: unknown): SignedInAcceptOutcome {
  if (!(error instanceof AuthApiError)) {
    return { kind: 'unknown' }
  }
  if (error.code === 'InvitationAlreadyMember') {
    return { kind: 'already_member' }
  }
  if (error.code === 'InvitationEmailMismatch') {
    return { kind: 'email_mismatch' }
  }
  if (error.code in INVITATION_ERROR_COPY) {
    return { kind: 'invitation_error', code: error.code }
  }
  return { kind: 'unknown' }
}

export function AcceptInvitationPage({
  session,
  onLogin,
  onWorkspaceActivated,
  onSignOut,
}: AcceptInvitationPageProps) {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const token = searchParams.get('token') ?? ''
  const [loadedInvitation, setLoadedInvitation] = useState<{
    token: string
    details: InvitationDetails
  } | null>(null)
  const [requestToken, setRequestToken] = useState(token)
  const tokenGenerationRef = useRef(0)
  const authMutationInFlightRef = useRef(false)
  const [displayName, setDisplayName] = useState('')
  const [password, setPassword] = useState('')
  const [showPasswordError, setShowPasswordError] = useState(false)
  // Existing accounts with an authenticator: the code step appears only after the
  // server asks for it, beside the password that is kept for the retry.
  const [code, setCode] = useState('')
  const [codeRequested, setCodeRequested] = useState(false)
  const [codeAttempt, setCodeAttempt] = useState(0)
  const codeInputRef = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (codeAttempt > 0) codeInputRef.current?.focus()
  }, [codeAttempt])
  const passwordInputRef = useRef<HTMLInputElement>(null)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [invitationErrorCode, setInvitationErrorCode] = useState<string | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [isAuthMutationInFlight, setIsAuthMutationInFlight] = useState(false)
  const invitation = loadedInvitation?.token === token ? loadedInvitation.details : null
  const isPageLoading = requestToken !== token || isLoading
  const isExistingAccount = invitation?.account_exists ?? false
  const passwordError =
    showPasswordError && !isExistingAccount ? newPasswordError(password) : undefined
  const passwordDescription = isExistingAccount
    ? undefined
    : passwordError
      ? 'invitation-password-error'
      : 'invitation-password-hint'

  // UX-004 signed-in path state — the confirm/submit cycle for
  // `acceptInvitationAuthenticated`, kept separate from the signed-out
  // form's own `isSubmitting`/`errorMessage` above so the two paths never
  // cross-contaminate each other's pending/error state.
  const [isAccepting, setIsAccepting] = useState(false)
  const [isSwitchingAlreadyMember, setIsSwitchingAlreadyMember] = useState(false)
  const [alreadyMemberSwitchError, setAlreadyMemberSwitchError] = useState(false)
  const [signedInFailure, setSignedInFailure] = useState<SignedInAcceptOutcome | null>(null)

  useEffect(() => {
    let cancelled = false

    async function loadInvitation() {
      tokenGenerationRef.current += 1
      setRequestToken(token)
      setLoadedInvitation(null)
      setDisplayName('')
      setPassword('')
      setCode('')
      setCodeRequested(false)
      setShowPasswordError(false)
      setErrorMessage(null)
      setInvitationErrorCode(null)
      setIsSubmitting(false)
      setIsAccepting(false)
      setIsSwitchingAlreadyMember(false)
      setAlreadyMemberSwitchError(false)
      setSignedInFailure(null)

      if (!token) {
        setInvitationErrorCode('InvalidInvitationToken')
        setIsLoading(false)
        return
      }

      setIsLoading(true)

      try {
        const details = await getInvitation(token)
        if (cancelled) return
        setLoadedInvitation({ token, details })
      } catch (error) {
        if (cancelled) return
        setInvitationErrorCode(error instanceof AuthApiError ? error.code : null)
      } finally {
        if (!cancelled) {
          setIsLoading(false)
        }
      }
    }

    void loadInvitation()

    return () => {
      cancelled = true
    }
  }, [token])

  function beginAuthMutation(): number | null {
    if (authMutationInFlightRef.current) return null
    authMutationInFlightRef.current = true
    setIsAuthMutationInFlight(true)
    return tokenGenerationRef.current
  }

  function finishAuthMutation() {
    authMutationInFlightRef.current = false
    setIsAuthMutationInFlight(false)
  }

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!token || !invitation) {
      setErrorMessage('Invitation token is invalid.')
      return
    }
    if (!isExistingAccount && newPasswordError(password) !== undefined) {
      setShowPasswordError(true)
      setErrorMessage(null)
      passwordInputRef.current?.focus()
      return
    }
    const mutationGeneration = beginAuthMutation()
    if (mutationGeneration === null) return

    setIsSubmitting(true)
    setErrorMessage(null)
    setInvitationErrorCode(null)

    try {
      const newSession = await runWorkspaceAuthMutation(
        () =>
          acceptInvitation(token, {
            password,
            ...(isExistingAccount ? { existingAccount: true } : { displayName }),
            ...(isExistingAccount && codeRequested ? { code } : {}),
          }),
        invitation.workspace_id,
      )
      setCode('')
      // Successful auth responses may already have rotated the cookie. The
      // global mutation lock guarantees no newer invitation mutation could
      // have raced this result, so activate that server truth even if the
      // visible token changed while the request was pending.
      onLogin(newSession)
      // UX-004 item 2: replace history so the invitation token is not
      // retained in back navigation.
      navigate(routePath('datasets'), { replace: true })
    } catch (error) {
      if (mutationGeneration !== tokenGenerationRef.current) {
        return
      }
      if (isSecondFactorRequired(error)) {
        setCodeRequested(true)
        setCode('')
        setCodeAttempt((attempt) => attempt + 1)
      } else if (error instanceof AuthApiError && error.code in INVITATION_ERROR_COPY) {
        setInvitationErrorCode(error.code)
      } else {
        if (codeRequested) {
          // A wrong code is spent. A throttle did not look at it, so it is kept.
          if (!(error instanceof AuthApiError && error.status === 429)) setCode('')
          setCodeAttempt((attempt) => attempt + 1)
        }
        setErrorMessage(
          error instanceof AuthApiError
            ? error.message
            : 'Unable to accept this invitation right now.',
        )
      }
    } finally {
      finishAuthMutation()
      if (mutationGeneration === tokenGenerationRef.current) {
        setIsSubmitting(false)
      }
    }
  }

  async function handleAcceptAuthenticated() {
    if (!token || !invitation) return
    const mutationGeneration = beginAuthMutation()
    if (mutationGeneration === null) return
    setIsAccepting(true)
    setSignedInFailure(null)

    try {
      const newSession = await runWorkspaceAuthMutation(
        () => acceptInvitationAuthenticated(token),
        invitation.workspace_id,
      )
      // See the signed-out path above: this result is serialized and may
      // already be the browser's live cookie, so it remains authoritative.
      onWorkspaceActivated(newSession)
      // UX-004 item 2: same replace-history contract as the signed-out path.
      navigate(routePath('datasets'), { replace: true })
    } catch (error) {
      if (mutationGeneration === tokenGenerationRef.current) {
        setSignedInFailure(classifySignedInAcceptError(error))
      }
    } finally {
      finishAuthMutation()
      if (mutationGeneration === tokenGenerationRef.current) {
        setIsAccepting(false)
      }
    }
  }

  async function handleSwitchToInvitationWorkspace() {
    if (!invitation) return
    const mutationGeneration = beginAuthMutation()
    if (mutationGeneration === null) return
    setIsSwitchingAlreadyMember(true)
    setAlreadyMemberSwitchError(false)
    try {
      const newSession = await runWorkspaceAuthMutation(
        () => switchWorkspace(invitation.workspace_id),
        invitation.workspace_id,
      )
      onWorkspaceActivated(newSession)
      navigate(routePath('datasets'), { replace: true })
    } catch {
      if (mutationGeneration === tokenGenerationRef.current) {
        setAlreadyMemberSwitchError(true)
      }
    } finally {
      finishAuthMutation()
      if (mutationGeneration === tokenGenerationRef.current) {
        setIsSwitchingAlreadyMember(false)
      }
    }
  }

  async function handleSignOutForInvitedAccount() {
    await onSignOut?.()
    // App re-renders with `session` now null; this component naturally
    // falls into the signed-out form below for the SAME token still in the
    // URL — no navigation needed, nothing else to do here.
  }

  const emailsMatch =
    session !== null &&
    invitation !== null &&
    normalizeEmail(session.user_email) === normalizeEmail(invitation.email)

  return (
    <main aria-label="Accept invitation page" className="auth-page">
      <section className="auth-surface auth-invitation-surface">
        <div style={{ display: 'grid', gap: 8 }}>
          <EtchBILogo />
          <h1 className="auth-heading">Accept invitation</h1>
          {invitation ? (
            <>
              <p className="auth-supporting-copy">
                Join {invitation.workspace_name} as {invitation.role} with {invitation.email}.
              </p>
              <time dateTime={invitation.expires_at} className="auth-expiry">
                Invitation expires{' '}
                {INVITATION_EXPIRY_FORMATTER.format(new Date(invitation.expires_at))}.
              </time>
            </>
          ) : (
            <p className="auth-supporting-copy">
              Create an account or sign in to enter the invited workspace.
            </p>
          )}
        </div>

        {isPageLoading ? <p className="auth-loading">Loading invitation...</p> : null}

        {!isPageLoading && !invitation ? (
          isTerminalInvitationError(invitationErrorCode) ? (
            <TerminalInvitationRecovery
              message={invitationErrorCopy(invitationErrorCode)}
              actionLabel={session === null ? 'Go to sign in' : 'Return to datasets'}
              onLeave={() =>
                navigate(session === null ? routePath('login') : routePath('datasets'), {
                  replace: true,
                })
              }
            />
          ) : (
            <Banner variant="negative" role="alert" className="auth-alert">
              {errorMessage ?? 'Unable to load this invitation right now.'}
            </Banner>
          )
        ) : null}

        {!isPageLoading && invitation && session !== null ? (
          <SignedInAcceptPanel
            invitation={invitation}
            sessionEmail={session.user_email}
            emailsMatch={emailsMatch}
            isAccepting={isAccepting}
            isAuthMutationInFlight={isAuthMutationInFlight}
            isSwitchingAlreadyMember={isSwitchingAlreadyMember}
            alreadyMemberSwitchError={alreadyMemberSwitchError}
            failure={signedInFailure}
            onAccept={() => void handleAcceptAuthenticated()}
            onSignOut={() => void handleSignOutForInvitedAccount()}
            onSwitchWorkspace={() => void handleSwitchToInvitationWorkspace()}
            onTerminalExit={() => navigate(routePath('datasets'), { replace: true })}
          />
        ) : null}

        {!isPageLoading && invitation && session === null && (
          <>
            {invitationErrorCode !== null ? (
              <TerminalInvitationRecovery
                message={invitationErrorCopy(invitationErrorCode)}
                actionLabel="Go to sign in"
                onLeave={() => navigate(routePath('login'), { replace: true })}
              />
            ) : (
              <>
                {errorMessage ? (
                  <Banner variant="negative" role="alert" className="auth-alert">
                    {errorMessage}
                  </Banner>
                ) : null}

                <form onSubmit={handleSubmit} style={{ display: 'grid', gap: 16, marginTop: 24 }}>
                  <label htmlFor="invitation-email" style={{ display: 'grid', gap: 6 }}>
                    <span className="auth-field-label">Email</span>
                    <Input
                      id="invitation-email"
                      aria-label="Invitation email"
                      disabled
                      readOnly
                      type="email"
                      value={invitation.email}
                      className="auth-input"
                    />
                  </label>

                  {!isExistingAccount ? (
                    <label htmlFor="invitation-display-name" style={{ display: 'grid', gap: 6 }}>
                      <span className="auth-field-label">Display name</span>
                      <Input
                        id="invitation-display-name"
                        aria-label="Display name"
                        autoComplete="name"
                        required
                        type="text"
                        value={displayName}
                        onChange={(event) => setDisplayName(event.target.value)}
                        className="auth-input"
                      />
                    </label>
                  ) : null}

                  {/* The rule and error sit outside the <label> so they describe the
                      input without becoming part of its accessible name. */}
                  <div style={{ display: 'grid', gap: 6 }}>
                    <label htmlFor="invitation-password" className="auth-field-label">
                      Password
                    </label>
                    <Input
                      id="invitation-password"
                      ref={passwordInputRef}
                      autoComplete={isExistingAccount ? 'current-password' : 'new-password'}
                      required
                      type="password"
                      value={password}
                      aria-invalid={passwordError ? true : undefined}
                      aria-describedby={passwordDescription}
                      onChange={(event) => setPassword(event.target.value)}
                      className="auth-input"
                    />
                    {!isExistingAccount && !passwordError ? (
                      <p id="invitation-password-hint" className="setup-field-hint">
                        {PASSWORD_RULE_HINT}
                      </p>
                    ) : null}
                    {passwordError ? (
                      <p id="invitation-password-error" className="setup-field-error">
                        {passwordError}
                      </p>
                    ) : null}
                  </div>

                  {isExistingAccount && codeRequested ? (
                    <SecondFactorField
                      id="invitation-code"
                      value={code}
                      onChange={setCode}
                      inputRef={codeInputRef}
                    />
                  ) : null}

                  <Button
                    type="submit"
                    disabled={isSubmitting || isAuthMutationInFlight}
                    className="auth-primary-button"
                  >
                    {isSubmitting
                      ? 'Joining workspace...'
                      : isExistingAccount
                        ? 'Sign in and join workspace'
                        : 'Create account and join workspace'}
                  </Button>
                </form>
              </>
            )}
          </>
        )}
      </section>
    </main>
  )
}

interface TerminalInvitationRecoveryProps {
  message: string
  actionLabel: string
  onLeave: () => void
}

function TerminalInvitationRecovery({
  message,
  actionLabel,
  onLeave,
}: TerminalInvitationRecoveryProps) {
  return (
    <div style={{ marginTop: 24, display: 'grid', gap: 12 }}>
      <Banner variant="negative" role="alert" className="auth-alert">
        {message}
      </Banner>
      <p className="auth-supporting-copy">Ask a Workspace admin for a new invitation.</p>
      <Button type="button" onClick={onLeave} className="auth-primary-button">
        {actionLabel}
      </Button>
    </div>
  )
}

async function runWorkspaceAuthMutation(
  mutation: () => Promise<AuthSession>,
  targetWorkspaceId: string,
): Promise<AuthSession> {
  try {
    return await mutation()
  } catch (error) {
    if (!(error instanceof AuthResponseUnreadableError)) {
      throw error
    }

    // Successful response headers may already have installed the target
    // cookie. Re-read server truth before declaring failure or leaving the
    // invitation token in the URL.
    try {
      const trueSession = await loadSession()
      if (trueSession?.workspace_id === targetWorkspaceId) {
        return trueSession
      }
    } catch {
      // Preserve the phase-aware original error below.
    }
    throw error
  }
}

interface SignedInAcceptPanelProps {
  invitation: InvitationDetails
  sessionEmail: string
  emailsMatch: boolean
  isAccepting: boolean
  isAuthMutationInFlight: boolean
  isSwitchingAlreadyMember: boolean
  alreadyMemberSwitchError: boolean
  failure: SignedInAcceptOutcome | null
  onAccept: () => void
  onSignOut: () => void
  onSwitchWorkspace: () => void
  onTerminalExit: () => void
}

/**
 * UX-004 item 1/2: the signed-in states — matching-account confirmation,
 * mismatched account (Sign out / use invited account), already-a-member,
 * and any invitation-state failure discovered only once the accept call
 * itself runs (expired/revoked/already-accepted-by-someone-else — the
 * initial lookup could have been stale by the time this fires).
 */
function SignedInAcceptPanel({
  invitation,
  sessionEmail,
  emailsMatch,
  isAccepting,
  isAuthMutationInFlight,
  isSwitchingAlreadyMember,
  alreadyMemberSwitchError,
  failure,
  onAccept,
  onSignOut,
  onSwitchWorkspace,
  onTerminalExit,
}: SignedInAcceptPanelProps) {
  if (!emailsMatch || failure?.kind === 'email_mismatch') {
    return (
      <div style={{ marginTop: 24, display: 'grid', gap: 12 }}>
        <Banner variant="negative" role="alert" className="auth-alert">
          You&rsquo;re signed in as {sessionEmail}, but this invitation is for {invitation.email}.
        </Banner>
        <Button
          type="button"
          onClick={onSignOut}
          disabled={isAuthMutationInFlight}
          className="auth-primary-button"
        >
          Sign out and use invited account
        </Button>
      </div>
    )
  }

  if (failure?.kind === 'already_member') {
    return (
      <div style={{ marginTop: 24, display: 'grid', gap: 12 }}>
        <p className="auth-supporting-copy">
          You&rsquo;re already a member of {invitation.workspace_name}. There is nothing left to
          accept.
        </p>
        {alreadyMemberSwitchError ? (
          <Banner variant="negative" role="alert" className="auth-alert">
            Unable to switch to this workspace right now.
          </Banner>
        ) : null}
        <Button
          type="button"
          onClick={onSwitchWorkspace}
          disabled={isSwitchingAlreadyMember || isAuthMutationInFlight}
          className="auth-primary-button"
        >
          {isSwitchingAlreadyMember
            ? 'Switching workspace...'
            : `Switch to ${invitation.workspace_name}`}
        </Button>
      </div>
    )
  }

  if (failure?.kind === 'invitation_error') {
    return (
      <TerminalInvitationRecovery
        message={invitationErrorCopy(failure.code)}
        actionLabel="Return to datasets"
        onLeave={onTerminalExit}
      />
    )
  }

  if (failure?.kind === 'unknown') {
    return (
      <div style={{ marginTop: 24, display: 'grid', gap: 12 }}>
        <Banner variant="negative" role="alert" className="auth-alert">
          Unable to accept this invitation right now.
        </Banner>
        <Button
          type="button"
          onClick={onAccept}
          disabled={isAccepting || isAuthMutationInFlight}
          className="auth-primary-button"
        >
          {isAccepting ? 'Joining workspace...' : 'Try again'}
        </Button>
      </div>
    )
  }

  return (
    <div style={{ marginTop: 24, display: 'grid', gap: 12 }}>
      <p className="auth-supporting-copy">You&rsquo;re signed in as {sessionEmail}.</p>
      <Button
        type="button"
        onClick={onAccept}
        disabled={isAccepting || isAuthMutationInFlight}
        className="auth-primary-button"
      >
        {isAccepting ? 'Joining workspace...' : `Join ${invitation.workspace_name}`}
      </Button>
    </div>
  )
}
