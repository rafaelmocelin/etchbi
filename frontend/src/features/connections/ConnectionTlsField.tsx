import { useId } from 'react'

interface ConnectionTlsFieldProps {
  checked: boolean
  onChange: (checked: boolean) => void
}

export function ConnectionTlsField({ checked, onChange }: ConnectionTlsFieldProps) {
  const hintId = useId()
  return (
    <div>
      <label className="flex items-center gap-2 text-ink-soft">
        <input
          type="checkbox"
          className="accent-ink"
          checked={checked}
          aria-describedby={hintId}
          onChange={(event) => onChange(event.target.checked)}
        />
        Require verified TLS
      </label>
      <p id={hintId} className="cxa-help">
        EtchBI checks the server name and certificate. Turn this off only for a trusted private connection.
      </p>
    </div>
  )
}
