import { Input } from '@/components/ui/input'
import { PASSWORD_RULE_HINT, newPasswordPairErrors } from '@/features/auth/passwordPolicy'

interface NewPasswordFieldsProps {
  idPrefix: string
  password: string
  confirm: string
  onPassword: (value: string) => void
  onConfirm: (value: string) => void
  /** Show problems only after a submit attempt, not while typing. */
  showErrors: boolean
  passwordRef?: React.Ref<HTMLInputElement>
  confirmRef?: React.Ref<HTMLInputElement>
  label?: string
}

/** A new password typed twice, with the rule before entry and one error at a time. */
export function NewPasswordFields({
  idPrefix,
  password,
  confirm,
  onPassword,
  onConfirm,
  showErrors,
  passwordRef,
  confirmRef,
  label = 'New password',
}: NewPasswordFieldsProps) {
  const errors = showErrors ? newPasswordPairErrors(password, confirm) : {}
  const passwordId = `${idPrefix}-new-password`
  const confirmId = `${idPrefix}-confirm-password`
  return (
    <>
      <div style={{ display: 'grid', gap: 6 }}>
        <label htmlFor={passwordId} className="auth-field-label">
          {label}
        </label>
        <Input
          id={passwordId}
          ref={passwordRef}
          autoComplete="new-password"
          type="password"
          required
          value={password}
          aria-invalid={errors.password ? true : undefined}
          aria-describedby={errors.password ? `${passwordId}-error` : `${passwordId}-hint`}
          onChange={(event) => onPassword(event.target.value)}
          className="auth-input"
        />
        {errors.password ? (
          <p id={`${passwordId}-error`} className="setup-field-error">
            {errors.password}
          </p>
        ) : (
          <p id={`${passwordId}-hint`} className="setup-field-hint">
            {PASSWORD_RULE_HINT}
          </p>
        )}
      </div>
      <div style={{ display: 'grid', gap: 6 }}>
        <label htmlFor={confirmId} className="auth-field-label">
          Confirm {label.toLowerCase()}
        </label>
        <Input
          id={confirmId}
          ref={confirmRef}
          autoComplete="new-password"
          type="password"
          required
          value={confirm}
          aria-invalid={errors.confirm ? true : undefined}
          aria-describedby={errors.confirm ? `${confirmId}-error` : undefined}
          onChange={(event) => onConfirm(event.target.value)}
          className="auth-input"
        />
        {errors.confirm ? (
          <p id={`${confirmId}-error`} className="setup-field-error">
            {errors.confirm}
          </p>
        ) : null}
      </div>
    </>
  )
}
