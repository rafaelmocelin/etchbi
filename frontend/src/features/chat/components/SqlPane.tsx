import { Check, ChevronRight, Copy } from 'lucide-react'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { SectionLabel } from '@/components/ui/section-label'

interface SqlPaneProps {
  sql: string
  purpose: string
  rowCount?: number
  durationMs?: number
  rows: Record<string, unknown>[]
  errorCode?: string
  errorMessage?: string
  state?: 'running' | 'done' | 'failed'
  inline?: boolean
}

export function SqlPane({
  sql,
  purpose,
  rowCount,
  durationMs,
  rows,
  errorCode,
  errorMessage,
  state = errorMessage ? 'failed' : 'done',
  inline = false,
}: SqlPaneProps) {
  const [open, setOpen] = useState(false)
  const [copied, setCopied] = useState(false)
  const failed = state === 'failed' || Boolean(errorMessage)
  const previewRows = rows.slice(0, 3)
  const columns = previewRows.length > 0 ? Object.keys(previewRows[0]) : []

  async function handleCopy() {
    await navigator.clipboard?.writeText?.(sql)
    setCopied(true)
    window.setTimeout(() => setCopied(false), 1_200)
  }

  return (
    <div className={`chat-sql${inline ? ' chat-sql--inline' : ''}`}>
      <button
        type="button"
        aria-expanded={open}
        aria-label={open ? 'Hide query' : 'Show query'}
        onClick={() => setOpen((value) => !value)}
        className="chat-sql-toggle"
      >
        <span className="chat-sql-heading">
          <span className="chat-sql-toggle-label">
            <ChevronRight className={`chat-sql-chevron${open ? ' is-open' : ''}`} size={14} />
            {open ? 'Hide query' : 'Show query'}
          </span>
          <span className={`chat-sql-meta${failed ? ' is-failed' : ''}`}>
            {purpose ? `${purpose} ` : ''}
            {state === 'running'
              ? '· running'
              : failed
                ? `· ${durationMs ?? 0} ms · query failed`
                : durationMs === undefined || rowCount === undefined
                  ? '· completed'
                  : `· ${durationMs} ms · ${rowCount} ${rowCount === 1 ? 'row' : 'rows'}`}
          </span>
        </span>
      </button>

      {inline && failed && errorMessage ? (
        <p role="alert" className="chat-sql-inline-error">
          {errorCode ? `${errorCode}: ` : 'Query failed: '}
          {errorMessage}
        </p>
      ) : null}

      {open && (
        <div className="chat-sql-content">
          <div className="chat-sql-toolbar">
            <SectionLabel>SQL</SectionLabel>
            <Button type="button" variant="outline" size="sm" aria-label="Copy SQL" onClick={handleCopy} className="chat-sql-copy">
              {copied ? <Check size={14} /> : <Copy size={14} />}
              {copied ? 'Copied' : 'Copy'}
            </Button>
          </div>

          <pre className="chat-sql-code"><code>{sql}</code></pre>

          {failed && !inline && (
            <div role="alert" data-testid="sql-error" className="chat-sql-error">
              <span className="chat-sql-error-title">
                {errorCode ? `${errorCode}: ` : 'Query failed: '}
              </span>
              {errorMessage}
            </div>
          )}

          {previewRows.length > 0 && (
            <div className="chat-sql-table-wrap">
              <div className="chat-sql-table-head">
                {columns.map((col) => <div key={col} className="chat-sql-cell chat-sql-th">{col}</div>)}
              </div>
              {previewRows.map((row, i) => (
                <div key={i} data-testid="sql-result-row" className="chat-sql-table-row">
                  {columns.map((col) => (
                    <div key={col} className={`chat-sql-cell${typeof row[col] === 'number' ? ' chat-sql-td--num' : ''}`}>{String(row[col] ?? '')}</div>
                  ))}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
