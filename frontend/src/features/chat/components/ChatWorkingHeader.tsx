import { Square } from 'lucide-react'

import { elapsedLabel } from '../chatIndex'
import { Button } from '@/components/ui/button'

interface ChatWorkingHeaderProps {
  elapsedMs: number
  onStop?: () => void
  label?: string
  stopAriaLabel?: string
  stopLabel?: string
}

/**
 * The header shown above the work-steps disclosure while a turn is
 * streaming: a stable phase label, an elapsed clock, and Stop. The detailed
 * current step belongs to the timeline immediately below this header; reading
 * it here as well would render the same streamed trace entry twice.
 */
export function ChatWorkingHeader({
  elapsedMs,
  onStop,
  label = 'Thinking…',
  stopAriaLabel = 'Stop generating',
  stopLabel = 'Stop',
}: ChatWorkingHeaderProps) {
  return (
    <div className="cx-working">
      <span className="cx-dot" data-live="1" style={{ margin: 0 }} />
      <span className="cx-working__label">{label}</span>
      <span className="cx-meta chat-working-time">
        {elapsedLabel(elapsedMs)}
      </span>
      <div className="chat-working-spacer" />
      {onStop ? (
        <Button type="button" variant="ghost" size="sm" className="chat-stop-button" aria-label={stopAriaLabel} onClick={onStop}>
          <Square size={14} />
          {stopLabel}
        </Button>
      ) : null}
    </div>
  )
}
