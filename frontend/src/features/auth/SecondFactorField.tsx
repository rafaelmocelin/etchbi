import { useEffect, type Ref } from 'react'

import { Input } from '@/components/ui/input'
import { SECOND_FACTOR_PROMPT } from '@/features/auth/secondFactor'

interface SecondFactorFieldProps {
  id: string
  value: string
  onChange: (value: string) => void
  inputRef: React.RefObject<HTMLInputElement | null>
  label?: string
  hint?: string
  invalid?: boolean
  /** Move focus here when it first appears, so the prompt is announced and typed into. */
  focusOnMount?: boolean
}

/**
 * One field for the authenticator code or a single-use backup code. Not a numeric
 * input: backup codes contain letters, and the browser may offer a one-time code.
 */
export function SecondFactorField({
  id,
  value,
  onChange,
  inputRef,
  label = 'Authenticator or backup code',
  hint = SECOND_FACTOR_PROMPT,
  invalid,
  focusOnMount,
}: SecondFactorFieldProps) {
  useEffect(() => {
    if (focusOnMount) inputRef.current?.focus()
  }, [focusOnMount, inputRef])

  return (
    <div style={{ display: 'grid', gap: 6 }}>
      <label htmlFor={id} className="auth-field-label">
        {label}
      </label>
      <Input
        id={id}
        ref={inputRef as Ref<HTMLInputElement>}
        autoComplete="one-time-code"
        autoCapitalize="none"
        autoCorrect="off"
        spellCheck={false}
        type="text"
        required
        value={value}
        aria-invalid={invalid ? true : undefined}
        aria-describedby={`${id}-hint`}
        onChange={(event) => onChange(event.target.value)}
        className="auth-input"
      />
      <p id={`${id}-hint`} className="setup-field-hint">
        {hint}
      </p>
    </div>
  )
}
