import { ChevronDown, ChevronRight } from 'lucide-react'
import { useState } from 'react'

interface ThinkingEntry { text: string }

interface ThinkingTraceProps {
  entries: ThinkingEntry[]
  streaming: boolean
  /** Overrides the collapsed one-line summary for a finished trace. */
  summaryLabel?: string
}

export function ThinkingTrace({ entries, streaming, summaryLabel }: ThinkingTraceProps) {
  const [expanded, setExpanded] = useState(false)
  const visibleEntries = entries.filter((entry) => entry.text.trim().length > 0)
  if (!streaming && visibleEntries.length === 0) return null
  const showRephraseChip = visibleEntries.some((entry) => hasRephraseHint(entry.text))

  return (
    <div data-testid="thinking-trace" className="chat-thinking-trace">
      {showRephraseChip ? <span className="chat-thinking-hint">Agent suggested rephrasing</span> : null}
      {streaming ? (
        entries.length === 0 ? (
          <div data-testid="thinking-pulse" className="chat-thinking-pulse">
            {[0, 1, 2].map((i) => <span key={i} className="chat-thinking-pulse-dot" style={{ animationDelay: `${i * 150}ms` }} />)}
          </div>
        ) : (
          <div className="chat-thinking-stream">
            {entries.map((entry, i) => {
              const isLast = i === entries.length - 1
              return (
                <div key={i} className="dx-trace-in chat-thinking-entry">
                  <span aria-hidden="true" className="chat-thinking-dot" />
                  <span className={`chat-thinking-text${isLast ? ' is-current' : ''}`}>{entry.text}</span>
                </div>
              )
            })}
          </div>
        )
      ) : (
        <>
          <button data-testid="thinking-summary" onClick={() => setExpanded((v) => !v)} className="chat-thinking-summary">
            {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            {summaryLabel ?? `${visibleEntries.length} thinking ${visibleEntries.length === 1 ? 'step' : 'steps'}`}
          </button>
          {expanded && (
            <div className="chat-thinking-details">
              {visibleEntries.map((entry, i) => (
                <div key={i} className="chat-thinking-entry chat-thinking-detail-entry">
                  <span aria-hidden="true" className="chat-thinking-dot" />
                  <span className="chat-thinking-detail-text">{entry.text}</span>
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  )
}

function hasRephraseHint(text: string): boolean {
  const normalized = text.toLowerCase()
  return normalized.includes('still empty') || normalized.includes('widen the lens')
}
