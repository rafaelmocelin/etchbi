import { useEffect, useRef, useState } from 'react'
import { Check, Copy } from 'lucide-react'

import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { AuthApiError } from '@/features/auth/api'
import { announceAccountChange } from '@/features/auth/accountChange'
import { NewPasswordFields } from '@/features/auth/NewPasswordFields'
import { newPasswordPairErrors } from '@/features/auth/passwordPolicy'
import { QrCode } from '@/features/auth/QrCode'
import { SecondFactorField } from '@/features/auth/SecondFactorField'
import { isSecondFactorRequired } from '@/features/auth/secondFactor'
import {
  changePassword,
  confirmEnrollment,
  disableSecondFactor,
  getSecurityStatus,
  startEnrollment,
  type Enrollment,
  type SecurityStatus,
} from '@/features/auth/securityApi'

interface AccountSecurityDialogProps {
  email: string
  close: () => void
  restoreFocus: () => void
}

const ENDS_SESSIONS =
  'This signs you out on every device and disconnects every assistant connected to your account. You will sign in again.'

function messageFor(error: unknown, fallback: string): string {
  return error instanceof AuthApiError ? error.message : fallback
}

/** Groups of four, so a key typed by hand is easier to check. */
function groupKey(secret: string): string {
  return secret.replace(/\s+/g, '').replace(/(.{4})(?=.)/g, '$1 ')
}

function PasswordField({
  id,
  label,
  value,
  onChange,
  inputRef,
}: {
  id: string
  label: string
  value: string
  onChange: (value: string) => void
  inputRef?: React.Ref<HTMLInputElement>
}) {
  return (
    <div style={{ display: 'grid', gap: 6 }}>
      <label htmlFor={id} className="auth-field-label">
        {label}
      </label>
      <Input
        id={id}
        ref={inputRef}
        autoComplete="current-password"
        type="password"
        required
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="auth-input"
      />
    </div>
  )
}

function ChangePasswordSection({ mfaEnabled }: { mfaEnabled: boolean }) {
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [confirm, setConfirm] = useState('')
  const [code, setCode] = useState('')
  const [codeRequested, setCodeRequested] = useState(mfaEnabled)
  const [showErrors, setShowErrors] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const newRef = useRef<HTMLInputElement>(null)
  const confirmRef = useRef<HTMLInputElement>(null)
  const codeRef = useRef<HTMLInputElement>(null)

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const problems = newPasswordPairErrors(next, confirm)
    if (problems.password || problems.confirm) {
      setShowErrors(true)
      setError(null)
      ;(problems.password ? newRef : confirmRef).current?.focus()
      return
    }
    setBusy(true)
    setError(null)
    try {
      await changePassword(current, next, codeRequested ? code : undefined)
      announceAccountChange({ kind: 'password_changed' })
    } catch (cause) {
      if (isSecondFactorRequired(cause)) {
        setCodeRequested(true)
        setTimeout(() => codeRef.current?.focus(), 0)
      } else {
        if (codeRequested && !(cause instanceof AuthApiError && cause.status === 429)) setCode('')
        setError(messageFor(cause, 'Could not change the password. Try again.'))
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <section aria-labelledby="security-password-heading" className="grid gap-3 border-t border-rule pt-3">
      <h3 id="security-password-heading" className="font-semibold">
        Password
      </h3>
      <form onSubmit={submit} className="grid gap-3" aria-label="Change password">
        <PasswordField
          id="security-current-password"
          label="Current password"
          value={current}
          onChange={setCurrent}
        />
        <NewPasswordFields
          idPrefix="security"
          password={next}
          confirm={confirm}
          onPassword={setNext}
          onConfirm={setConfirm}
          showErrors={showErrors}
          passwordRef={newRef}
          confirmRef={confirmRef}
        />
        {codeRequested ? (
          <SecondFactorField
            id="security-password-code"
            value={code}
            onChange={setCode}
            inputRef={codeRef}
          />
        ) : null}
        <p className="text-[length:var(--text-small)] text-muted">{ENDS_SESSIONS}</p>
        {error ? (
          <Banner variant="negative" role="alert">
            {error}
          </Banner>
        ) : null}
        <div>
          <Button type="submit" disabled={busy}>
            {busy ? 'Changing…' : 'Change password'}
          </Button>
        </div>
      </form>
    </section>
  )
}

function SetupKey({ secret }: { secret: string }) {
  const [result, setResult] = useState<'copied' | 'failed' | null>(null)
  useEffect(() => {
    if (result !== 'copied') return
    const timer = setTimeout(() => setResult(null), 2500)
    return () => clearTimeout(timer)
  }, [result])

  async function copy() {
    try {
      await navigator.clipboard.writeText(secret)
      setResult('copied')
    } catch {
      setResult('failed')
    }
  }

  return (
    <div className="grid gap-1">
      <div className="flex min-w-0 items-center gap-2">
        <code className="setup-key min-w-0 flex-1" aria-label="Setup key">
          {groupKey(secret)}
        </code>
        <Button type="button" variant="ghost" size="sm" onClick={() => void copy()}>
          {result === 'copied' ? <Check aria-hidden /> : <Copy aria-hidden />}
          <span aria-live="polite">{result === 'copied' ? 'Copied' : 'Copy key'}</span>
        </Button>
      </div>
      {result === 'failed' ? (
        <p role="alert" className="text-negative">
          Could not copy. Select the key and copy it manually.
        </p>
      ) : null}
    </div>
  )
}

function EnableAuthenticator() {
  const [step, setStep] = useState<'idle' | 'password' | 'confirm'>('idle')
  const [password, setPassword] = useState('')
  const [enrollment, setEnrollment] = useState<Enrollment | null>(null)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const passwordRef = useRef<HTMLInputElement>(null)
  const codeRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (step === 'password') passwordRef.current?.focus()
    if (step === 'confirm') codeRef.current?.focus()
  }, [step])

  function cancel() {
    setStep('idle')
    setPassword('')
    setEnrollment(null)
    setCode('')
    setError(null)
  }

  async function begin(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      setEnrollment(await startEnrollment(password))
      setStep('confirm')
    } catch (cause) {
      setError(messageFor(cause, 'Could not start setup. Try again.'))
    } finally {
      setBusy(false)
    }
  }

  async function confirm(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      const backupCodes = await confirmEnrollment(password, code)
      // The server has ended every session. The codes move to a holder outside
      // this dialog before anything can unmount it.
      announceAccountChange({ kind: 'authenticator_enabled', backupCodes })
    } catch (cause) {
      if (!(cause instanceof AuthApiError && cause.status === 429)) setCode('')
      setError(messageFor(cause, 'Could not turn on the authenticator. Try again.'))
      codeRef.current?.focus()
    } finally {
      setBusy(false)
    }
  }

  if (step === 'idle') {
    return (
      <div className="grid justify-items-start gap-2">
        <p className="text-ink-soft">
          Optional. Add a second step to sign-in with an authenticator app on your phone.
        </p>
        <Button type="button" variant="outline" onClick={() => setStep('password')}>
          Set up authenticator
        </Button>
      </div>
    )
  }

  if (step === 'password') {
    return (
      <form onSubmit={begin} className="grid gap-3" aria-label="Start authenticator setup">
        <PasswordField
          id="security-enroll-password"
          label="Current password"
          value={password}
          onChange={setPassword}
          inputRef={passwordRef}
        />
        {error ? (
          <Banner variant="negative" role="alert">
            {error}
          </Banner>
        ) : null}
        <div className="flex flex-wrap gap-2">
          <Button type="submit" disabled={busy}>
            {busy ? 'Starting…' : 'Continue'}
          </Button>
          <Button type="button" variant="ghost" disabled={busy} onClick={cancel}>
            Cancel
          </Button>
        </div>
      </form>
    )
  }

  return (
    <form onSubmit={confirm} className="grid gap-3" aria-label="Turn on authenticator">
      <ol className="grid list-decimal gap-3 pl-5 text-ink-soft marker:text-muted">
        <li className="pl-1">
          <p>Scan this code with your authenticator app, or enter the key by hand.</p>
          <div className="mt-2 grid justify-items-start gap-2">
            {enrollment ? (
              <QrCode value={enrollment.uri} label="QR code for your authenticator app" />
            ) : null}
            {enrollment ? <SetupKey secret={enrollment.secret} /> : null}
            <p className="text-[length:var(--text-small)] text-muted">
              This key is shown on this device only and expires in ten minutes.
            </p>
          </div>
        </li>
        <li className="pl-1">
          <p>Enter the six-digit code the app shows.</p>
        </li>
      </ol>
      <SecondFactorField
        id="security-enroll-code"
        label="Code from your app"
        hint="The code changes every 30 seconds."
        value={code}
        onChange={setCode}
        inputRef={codeRef}
      />
      <Banner variant="warning" role="status">
        Turning on the authenticator ends every sign-in and assistant connection, on every
        device. Next you will see ten one-time backup codes. They are shown once, so save them
        before you continue.
      </Banner>
      {error ? (
        <Banner variant="negative" role="alert">
          {error}
        </Banner>
      ) : null}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>
          {busy ? 'Turning on…' : 'Turn on authenticator'}
        </Button>
        <Button type="button" variant="ghost" disabled={busy} onClick={cancel}>
          Cancel
        </Button>
      </div>
    </form>
  )
}

function DisableAuthenticator({ status }: { status: SecurityStatus }) {
  const [open, setOpen] = useState(false)
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const passwordRef = useRef<HTMLInputElement>(null)
  const codeRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (open) passwordRef.current?.focus()
  }, [open])

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      await disableSecondFactor(password, code)
      announceAccountChange({ kind: 'authenticator_disabled' })
    } catch (cause) {
      if (!(cause instanceof AuthApiError && cause.status === 429)) setCode('')
      setError(messageFor(cause, 'Could not turn off the authenticator. Try again.'))
      codeRef.current?.focus()
    } finally {
      setBusy(false)
    }
  }

  const remaining = status.backup_codes_remaining
  return (
    <div className="grid gap-3">
      <p>
        <span className="font-medium">On.</span>{' '}
        <span className="text-ink-soft">
          {remaining === 1 ? '1 backup code left.' : `${remaining} backup codes left.`}
        </span>
      </p>
      {remaining <= 2 ? (
        <Banner variant="warning" role="status">
          {remaining > 0
            ? 'Keep a backup code for recovery. At sign-in, your last code lets you get a new set.'
            : 'You have no backup codes. While you have your phone, turn the authenticator off and set it up again to get new codes.'}
        </Banner>
      ) : null}
      {!open ? (
        <div>
          <Button type="button" variant="outline" onClick={() => setOpen(true)}>
            Turn off authenticator
          </Button>
        </div>
      ) : (
        <form onSubmit={submit} className="grid gap-3" aria-label="Turn off authenticator">
          <p className="text-ink-soft">Confirm with your password and a code.</p>
          <PasswordField
            id="security-disable-password"
            label="Current password"
            value={password}
            onChange={setPassword}
            inputRef={passwordRef}
          />
          <SecondFactorField
            id="security-disable-code"
            value={code}
            onChange={setCode}
            inputRef={codeRef}
          />
          <p className="text-[length:var(--text-small)] text-muted">{ENDS_SESSIONS}</p>
          {error ? (
            <Banner variant="negative" role="alert">
              {error}
            </Banner>
          ) : null}
          <div className="flex flex-wrap gap-2">
            <Button type="submit" variant="destructive" disabled={busy}>
              {busy ? 'Turning off…' : 'Turn off authenticator'}
            </Button>
            <Button type="button" variant="ghost" disabled={busy} onClick={() => setOpen(false)}>
              Cancel
            </Button>
          </div>
        </form>
      )}
    </div>
  )
}

/**
 * Every signed-in role can open this: it changes only the caller's own sign-in.
 * Each change asks for the current password and, with an authenticator on, a code.
 * A successful change ends every session, so each hands its outcome to
 * `announceAccountChange` instead of continuing in this dialog.
 */
export function AccountSecurityDialog({ email, close, restoreFocus }: AccountSecurityDialogProps) {
  const [status, setStatus] = useState<SecurityStatus | null>(null)
  const [loadFailed, setLoadFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let active = true
    getSecurityStatus().then(
      (value) => {
        if (!active) return
        setStatus(value)
        setLoadFailed(false)
      },
      () => {
        if (active) setLoadFailed(true)
      },
    )
    return () => {
      active = false
    }
  }, [attempt])

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) close()
      }}
    >
      <DialogContent
        className="max-h-[calc(100dvh-1rem)] w-[calc(100%-1rem)] grid-cols-1 overflow-y-auto p-4 text-[length:var(--text-ui)] sm:max-w-xl sm:p-6"
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          restoreFocus()
        }}
      >
        <DialogHeader className="pr-6 text-left">
          <DialogTitle className="text-[length:var(--text-title)] font-extrabold">
            Account security
          </DialogTitle>
          <DialogDescription className="[overflow-wrap:anywhere]">
            Sign-in settings for {email}. Changes apply to you, not to your workspace.
          </DialogDescription>
        </DialogHeader>

        {status === null ? (
          loadFailed ? (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p role="alert" className="text-negative">
                Could not load your security settings.
              </p>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  setLoadFailed(false)
                  setAttempt((value) => value + 1)
                }}
              >
                Try again
              </Button>
            </div>
          ) : (
            <p role="status" className="text-muted">
              Loading…
            </p>
          )
        ) : (
          <>
            <ChangePasswordSection mfaEnabled={status.mfa_enabled} />
            <section
              aria-labelledby="security-authenticator-heading"
              className="grid gap-3 border-t border-rule pt-3"
            >
              <h3 id="security-authenticator-heading" className="font-semibold">
                Authenticator
              </h3>
              {status.mfa_enabled ? <DisableAuthenticator status={status} /> : <EnableAuthenticator />}
            </section>
          </>
        )}

        <div className="flex justify-end">
          <Button type="button" variant="ghost" onClick={close}>
            Done
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
