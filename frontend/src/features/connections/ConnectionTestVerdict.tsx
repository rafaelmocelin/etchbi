import { useState } from 'react'
import { AlertCircle, CheckCircle2, Copy, ShieldAlert } from 'lucide-react'

import { Button } from '@/components/ui/button'

import type { ConnectionDiagnosis, ConnectionDiagnosisActionId } from './connectionDiagnosis'

interface ConnectionTestVerdictProps {
  diagnosis: ConnectionDiagnosis
  /** Wired to whichever `id` the diagnosis's `actions` carry — the caller
   * owns what each one actually does (clearing a field, copying a grant
   * snippet against the live workspace), this component only renders them. */
  onAction: (actionId: ConnectionDiagnosisActionId) => void
  /** Set once the caller's own `copy-grant-sql` handler has completed, for
   * the transient "Snippet copied." confirmation. */
  copiedGrantSql?: boolean
}

/**
 * The test-before-save result panel — shared by the add-connection page
 * (comp 1b/1c) and the rotate-credentials dialog, so the two surfaces can
 * never drift on what a given health outcome is supposed to say.
 */
export function ConnectionTestVerdict({
  diagnosis,
  onAction,
  copiedGrantSql = false,
}: ConnectionTestVerdictProps) {
  const [copiedError, setCopiedError] = useState(false)

  const toneClass =
    diagnosis.tone === 'ok'
      ? 'cxi-test'
      : diagnosis.tone === 'warn'
        ? 'cxi-test cxi-test--warn'
        : 'cxi-test cxi-test--failed'

  const Icon =
    diagnosis.tone === 'ok' ? CheckCircle2 : diagnosis.tone === 'warn' ? ShieldAlert : AlertCircle

  async function handleCopyError() {
    if (!diagnosis.driverError) return
    try {
      await navigator.clipboard.writeText(diagnosis.driverError)
      setCopiedError(true)
    } catch {
      // Clipboard access can be denied by the browser — the error text stays
      // visible either way, so there's nothing further to recover.
    }
  }

  return (
    <div className={toneClass} role="status">
      <div className="cxi-test-head">
        <Icon aria-hidden="true" />
        <div className="cxi-test-headtext">
          <p className="cxi-test-headline">{diagnosis.headline}</p>
          {diagnosis.detail && <p className="cxi-test-detail">{diagnosis.detail}</p>}
        </div>
      </div>

      {diagnosis.driverError && <pre className="cxi-test-error">{diagnosis.driverError}</pre>}

      {(diagnosis.actions.length > 0 || diagnosis.driverError) && (
        <div className="cxi-test-acts">
          {diagnosis.actions.map((action) => (
            <Button
              variant="ghost"
              size={null}
              key={action.id}
              type="button"
              className="cxi-btn"
              onClick={() => onAction(action.id)}
            >
              {action.label}
            </Button>
          ))}
          {diagnosis.driverError && (
            <Button
              variant="ghost"
              size={null}
              type="button"
              className="cxi-btn"
              onClick={() => void handleCopyError()}
            >
              <Copy aria-hidden="true" />
              Copy error
            </Button>
          )}
          {copiedError && <p className="cxi-test-note">Copied.</p>}
          {copiedGrantSql && <p className="cxi-test-note">Snippet copied.</p>}
        </div>
      )}
    </div>
  )
}
