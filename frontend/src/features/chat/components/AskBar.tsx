import { Button } from '@/components/ui/button'
import { ArrowUp, Database } from 'lucide-react'
import { useEffect, useId, useRef, useState } from 'react'
import type { ReactNode } from 'react'

interface AskBarProps {
  onSubmit: (text: string) => void
  isStreaming: boolean
  reportConversation?: boolean
  placeholder?: string
  /** Static display label for the dataset this conversation is scoped to.
   * Chat is inherently single-dataset (route-scoped) — this is a display
   * chip, not a switcher. */
  datasetLabel?: string
  prefillRequest?: {
    text: string
    nonce: number
  }
  focusNonce?: number
  selectedLabel?: string | null
  onClearSelected?: () => void
  artifactAction?: ReactNode
}

export function AskBar({
  onSubmit,
  isStreaming,
  reportConversation = false,
  placeholder = 'Ask anything about your data…',
  datasetLabel,
  prefillRequest,
  focusNonce,
  selectedLabel,
  onClearSelected,
  artifactAction,
}: AskBarProps) {
  const audienceId = useId()
  const [value, setValue] = useState('')
  const ref = useRef<HTMLTextAreaElement>(null)
  const trimmed = value.trim()
  const disabled = !trimmed || isStreaming

  function resizeToContent(textarea: HTMLTextAreaElement) {
    textarea.style.height = 'auto'
    textarea.style.height = Math.min(textarea.scrollHeight, 200) + 'px'
  }

  useEffect(() => {
    if (!prefillRequest || !ref.current) {
      return
    }

    setValue(prefillRequest.text)
    ref.current.focus()
    resizeToContent(ref.current)
    const cursor = prefillRequest.text.length
    ref.current.setSelectionRange(cursor, cursor)
  }, [prefillRequest])

  useEffect(() => {
    if (!focusNonce || !ref.current) return
    ref.current.focus()
  }, [focusNonce])

  function submit() {
    if (disabled) return
    onSubmit(trimmed)
    setValue('')
    if (ref.current) ref.current.style.height = 'auto'
  }

  function onKey(e: React.KeyboardEvent) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      submit()
    }
  }

  function autosize(e: React.ChangeEvent<HTMLTextAreaElement>) {
    setValue(e.target.value)
    resizeToContent(e.target)
  }

  return (
    <div className="cx-composer-wrap px-8 pb-6">
      <div style={{ maxWidth: 880, margin: '0 auto' }}>
        <div className="cx-composer">
          <textarea
            ref={ref}
            className="cx-ta"
            value={value}
            onChange={autosize}
            onKeyDown={onKey}
            placeholder={placeholder}
            rows={1}
            aria-label="Ask a question"
            aria-describedby={audienceId}
          />
          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 9, marginTop: 8 }}>
            {artifactAction}
            {datasetLabel ? (
              <span className="cx-scope">
                <Database size={14} aria-hidden="true" />
                {datasetLabel}
              </span>
            ) : null}
            {selectedLabel ? (
              <span className="cx-scope cx-scope--selected" title={`Asking about ${selectedLabel}`}>
                <span className="cx-scope__label">Asking about {selectedLabel}</span>
                {onClearSelected ? (
                  <Button variant="ghost"
                    type="button"
                    onClick={onClearSelected}
                    className="cx-clear"
                  >
                    Clear
                  </Button>
                ) : null}
              </span>
            ) : null}
            <div style={{ flex: 1 }} />
            <span className="cx-kbd">⏎ send</span>
            <span className="cx-kbd">⇧⏎ newline</span>
            <Button variant="ghost"
              type="button"
              className="cx-send"
              data-off={disabled ? '1' : '0'}
              onClick={submit}
              disabled={disabled}
              aria-label="Send"
            >
              <ArrowUp size={14} />
            </Button>
          </div>
        </div>
      </div>
      <div id={audienceId} className="cx-composer-note">
        {reportConversation
          ? 'Only report editors, including admins, can read this conversation.'
          : 'Admins and Members with access to this dataset can read this conversation.'}
      </div>
    </div>
  )
}
