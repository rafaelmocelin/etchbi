import { useEffect, useRef, useState } from 'react'

import { EtchBILogo } from '@/components/EtchBILogo'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import type { AccountChange } from '@/features/auth/accountChange'

interface AccountChangeScreenProps {
  change: AccountChange
  /** Leave for sign-in. Called only after the codes, if any, are confirmed saved. */
  onContinue: () => void
}

const COPY: Record<AccountChange['kind'], { heading: string; body: string }> = {
  authenticator_enabled: {
    heading: 'Save your backup codes',
    body: 'Your authenticator is on. Use each backup code once. The last one lets you get a new set. They are shown only now and cannot be shown again.',
  },
  backup_codes_replaced: {
    heading: 'Save your new backup codes',
    body: 'Your old codes no longer work. Your authenticator is still on. Save these codes now, then sign in with a new code.',
  },
  authenticator_disabled: {
    heading: 'Authenticator turned off',
    body: 'Signing in needs only your password again.',
  },
  password_changed: {
    heading: 'Password changed',
    body: 'Sign in with your new password.',
  },
}

/**
 * Shown after a security change succeeds. The change has already ended every
 * session, so this page does not depend on one: it is rendered by App ahead of the
 * session recovery screen and stays until the person moves on.
 */
export function AccountChangeScreen({ change, onContinue }: AccountChangeScreenProps) {
  const copy = COPY[change.kind]
  const codes = 'backupCodes' in change ? change.backupCodes : null
  const [saved, setSaved] = useState(false)
  const [copyResult, setCopyResult] = useState<'copied' | 'failed' | null>(null)
  const headingRef = useRef<HTMLHeadingElement>(null)

  useEffect(() => {
    headingRef.current?.focus()
  }, [])

  // Reloading or closing the tab would discard codes that cannot be shown again.
  useEffect(() => {
    if (!codes || saved) return
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault()
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [codes, saved])

  async function copyCodes() {
    if (!codes) return
    try {
      await navigator.clipboard.writeText(codes.join('\n'))
      setCopyResult('copied')
    } catch {
      setCopyResult('failed')
    }
  }

  function downloadCodes() {
    if (!codes || typeof URL.createObjectURL !== 'function') return
    const url = URL.createObjectURL(new Blob([`${codes.join('\n')}\n`], { type: 'text/plain' }))
    const link = document.createElement('a')
    link.href = url
    link.download = 'etchbi-backup-codes.txt'
    link.click()
    URL.revokeObjectURL(url)
  }

  return (
    <main aria-label="Account change page" className="auth-page">
      <section className="auth-surface auth-login-surface" style={{ display: 'grid', gap: 16 }}>
        <div style={{ display: 'grid', gap: 8 }}>
          <EtchBILogo />
          <h1 ref={headingRef} tabIndex={-1} className="auth-heading">
            {copy.heading}
          </h1>
          <p className="auth-supporting-copy">{copy.body}</p>
        </div>

        <Banner variant="warning" role="status" className="auth-alert">
          Every sign-in and assistant connection for your account has ended, on every device.
        </Banner>

        {codes ? (
          <>
            <ul className="backup-codes" aria-label="Backup codes">
              {codes.map((code) => (
                <li key={code}>{code}</li>
              ))}
            </ul>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
              <Button type="button" variant="outline" size="sm" onClick={() => void copyCodes()}>
                Copy codes
              </Button>
              <Button type="button" variant="outline" size="sm" onClick={downloadCodes}>
                Download as text
              </Button>
            </div>
            <p role="status" className="setup-field-hint">
              {copyResult === 'copied'
                ? 'Copied. Paste them into your password manager.'
                : copyResult === 'failed'
                  ? 'Could not copy. Select the codes and copy them manually.'
                  : 'Keep them in a password manager or another safe place, apart from your phone.'}
            </p>
            <label
              style={{ display: 'flex', alignItems: 'flex-start', gap: 8, cursor: 'pointer' }}
              className="auth-field-label"
            >
              <input
                type="checkbox"
                className="accent-ink"
                checked={saved}
                onChange={(event) => setSaved(event.target.checked)}
                style={{ marginTop: 3 }}
              />
              I have saved these backup codes
            </label>
          </>
        ) : null}

        <Button
          type="button"
          className="auth-primary-button"
          disabled={codes !== null && !saved}
          onClick={onContinue}
        >
          Continue to sign in
        </Button>
      </section>
    </main>
  )
}
