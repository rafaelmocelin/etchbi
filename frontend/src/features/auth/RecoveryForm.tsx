import { useRef, useState } from 'react'

import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { AuthApiError } from '@/features/auth/api'
import { NewPasswordFields } from '@/features/auth/NewPasswordFields'
import { newPasswordPairErrors } from '@/features/auth/passwordPolicy'
import { resetPassword } from '@/features/auth/securityApi'

interface RecoveryFormProps {
  initialEmail: string
  onCancel: () => void
  /** The password is reset. No session exists yet: the person signs in as usual. */
  onReset: (email: string) => void
}

/**
 * Inline "Forgot password?" on the sign-in page. This installation sends no email:
 * the person who runs it issues a short-lived single-use code after checking who is
 * asking. Resetting changes the password only. An authenticator stays on and still
 * asks for a code at sign-in.
 */
export function RecoveryForm({ initialEmail, onCancel, onReset }: RecoveryFormProps) {
  const [email, setEmail] = useState(initialEmail)
  const [resetCode, setResetCode] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [showErrors, setShowErrors] = useState(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const passwordRef = useRef<HTMLInputElement>(null)
  const confirmRef = useRef<HTMLInputElement>(null)

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (isSubmitting) return
    const problems = newPasswordPairErrors(password, confirm)
    if (problems.password || problems.confirm) {
      setShowErrors(true)
      setErrorMessage(null)
      ;(problems.password ? passwordRef : confirmRef).current?.focus()
      return
    }
    setIsSubmitting(true)
    setErrorMessage(null)
    try {
      await resetPassword(email, resetCode, password)
      // Nothing secret outlives the form.
      setResetCode('')
      setPassword('')
      setConfirm('')
      onReset(email)
    } catch (error) {
      setErrorMessage(
        error instanceof AuthApiError ? error.message : 'Unable to reset the password right now.',
      )
    } finally {
      setIsSubmitting(false)
    }
  }

  return (
    <>
      <div style={{ display: 'grid', gap: 8 }}>
        <h1 className="auth-heading">Reset your password</h1>
        <p className="auth-supporting-copy">
          This installation sends no email. Ask the person who runs it for a reset code. They
          issue one only after confirming who you are. It works once and expires soon.
        </p>
      </div>

      <form onSubmit={handleSubmit} className="auth-sign-in-form" aria-label="Reset password">
        <div style={{ display: 'grid', gap: 6 }}>
          <label htmlFor="recovery-email" className="auth-field-label">
            Email
          </label>
          <Input
            id="recovery-email"
            autoComplete="email"
            type="email"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            className="auth-input"
          />
        </div>

        <div style={{ display: 'grid', gap: 6 }}>
          <label htmlFor="recovery-code" className="auth-field-label">
            Reset code
          </label>
          <Input
            id="recovery-code"
            autoComplete="off"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            type="text"
            required
            value={resetCode}
            onChange={(event) => setResetCode(event.target.value)}
            className="auth-input"
          />
        </div>

        <NewPasswordFields
          idPrefix="recovery"
          password={password}
          confirm={confirm}
          onPassword={setPassword}
          onConfirm={setConfirm}
          showErrors={showErrors}
          passwordRef={passwordRef}
          confirmRef={confirmRef}
        />

        <p className="setup-field-hint">
          Resetting signs you out everywhere, including assistant connections. If you use an
          authenticator, it stays on and you will still enter a code to sign in.
        </p>

        {errorMessage ? (
          <Banner variant="negative" role="alert" className="auth-alert">
            {errorMessage}
          </Banner>
        ) : null}

        <Button type="submit" disabled={isSubmitting} className="auth-primary-button">
          {isSubmitting ? 'Resetting...' : 'Reset password'}
        </Button>
        <Button type="button" variant="ghost" disabled={isSubmitting} onClick={onCancel}>
          Back to sign in
        </Button>
      </form>
    </>
  )
}
