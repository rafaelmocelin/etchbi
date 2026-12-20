import { useId } from 'react'
import { Select } from '@/components/ui/select'
import type { TlsFields } from './connectionEngine'

const modes = [
  { value: 'verify_identity', label: 'Verify certificate' },
  { value: 'required', label: 'Encrypted (private network)' },
  { value: 'disabled', label: 'None (unencrypted)' },
] as const

interface ConnectionTlsFieldProps extends TlsFields {
  onChange: (fields: TlsFields) => void
}

export function ConnectionTlsField({ tls, tls_mode: mode, tls_ca_pem: ca, onChange }: ConnectionTlsFieldProps) {
  const hintId = useId()
  const id = useId()
  if (mode) {
    return (
      <div className="grid gap-3">
        <div>
          <label className="cxa-lbl" htmlFor={id}>TLS mode</label>
          <Select
            id={id}
            aria-describedby={hintId}
            options={modes}
            value={mode}
            onValueChange={(value) => {
              const choice = modes.find((option) => option.value === value)
              if (choice) onChange({ tls_mode: choice.value })
            }}
          />
          <p className="cxa-help" id={hintId}>
            {mode === 'verify_identity'
              ? 'EtchBI verifies the server certificate and host name.'
              : mode === 'required'
                ? 'Encrypts traffic without verifying the server certificate. Use only on a trusted private network or VPN.'
                : 'Credentials and queries travel without encryption. Use only for local testing.'}
          </p>
        </div>
        {mode === 'verify_identity' && (
          <div>
            <label className="cxa-lbl" htmlFor={id + '-ca'}>Custom CA certificate (PEM, optional)</label>
            <textarea
              id={id + '-ca'}
              className="w-full border border-rule bg-raised p-2 font-code text-ink focus:border-ink"
              rows={3}
              spellCheck={false}
              value={ca ?? ''}
              onChange={(event) => onChange({ tls_mode: mode, tls_ca_pem: event.target.value || null })}
            />
          </div>
        )}
      </div>
    )
  }
  return (
    <div>
      <label className="flex items-center gap-2 text-ink-soft">
        <input
          type="checkbox"
          className="accent-ink"
          checked={tls}
          aria-describedby={hintId}
          onChange={(event) => onChange({ tls: event.target.checked })}
        />
        Require verified TLS
      </label>
      <p id={hintId} className="cxa-help">
        EtchBI checks the server name and certificate. Turn this off only for a trusted private connection.
      </p>
    </div>
  )
}
