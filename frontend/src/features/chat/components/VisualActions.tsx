import { Button } from '@/components/ui/button'
import { Bookmark, Check, LayoutDashboard, MoreHorizontal } from 'lucide-react'
import { useState } from 'react'

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { keepTurn } from '@/features/conversations/api'
import type { AnswerVisual } from '@/lib/answerParts'
import type { AddToReportRef } from '@/features/chat/api'

interface VisualActionsProps {
  conversationId: string
  turnId: string
  visual: AnswerVisual
  /** The reader may keep answers; without it there is no Keep. */
  canKeep: boolean
  initiallyKept?: boolean
  /** Ask the model to add this visual to the report; absent where there is no report. */
  onAddToReport?: (ref: AddToReportRef) => void
  /** True while a turn streams: a new message cannot start until it ends. */
  addToReportDisabled?: boolean
}

/** The visual's own title, for naming its menu. */
function visualName(visual: AnswerVisual): string {
  const fromSpec = (key: string) => {
    const value = visual.spec[key]
    return typeof value === 'string' && value.trim() ? value.trim() : null
  }
  return visual.title?.trim() || fromSpec('title') || fromSpec('label') || 'this chart'
}

/**
 * Keep and Add to report for one visual of an answer. Keep's decision is the turn's
 * own `visual_keep`, so a visible Keep is never enabled and then refused; when a
 * visual cannot be kept the menu says why, in the backend's words.
 */
export function VisualActions({
  conversationId,
  turnId,
  visual,
  canKeep,
  initiallyKept = false,
  onAddToReport,
  addToReportDisabled = false,
}: VisualActionsProps) {
  const [keptThisSession, setKept] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const keep = visual.keep
  if (!keep || (!canKeep && !onAddToReport)) return null

  const name = visualName(visual)
  const kept = initiallyKept || keptThisSession
  const keepDisabled = busy || kept || !keep.eligible
  const addDisabled = addToReportDisabled || !keep.eligible

  function handleKeep() {
    setBusy(true)
    setError(null)
    void keepTurn(conversationId, turnId, { scope: 'visual', visualId: visual.id })
      .then(() => setKept(true))
      .catch((err: unknown) => {
        setError(err instanceof Error ? err.message : 'This chart cannot be kept yet.')
      })
      .finally(() => setBusy(false))
  }

  return (
    <>
      <div className="cx-vact" data-testid="visual-actions">
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="ghost"
              type="button"
              className="cx-vact__trigger"
              aria-label={`Actions for ${name}`}
            >
              {kept ? <Check size={14} /> : <MoreHorizontal size={14} />}
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="cx-vact__menu">
            {canKeep ? (
              <DropdownMenuItem disabled={keepDisabled} onSelect={handleKeep}>
                <Bookmark size={14} aria-hidden="true" />
                <span className="cx-vact__label">
                  {kept ? 'Kept' : 'Keep this visual'}
                  {!keep.eligible && keep.reason ? (
                    <span className="cx-vact__why">{keep.reason}</span>
                  ) : null}
                </span>
              </DropdownMenuItem>
            ) : null}
            {onAddToReport ? (
              <DropdownMenuItem
                disabled={addDisabled}
                onSelect={() => onAddToReport({ turn_id: turnId, scope: 'visual', visual_id: visual.id })}
              >
                <LayoutDashboard size={14} aria-hidden="true" />
                <span className="cx-vact__label">Add this visual to report</span>
              </DropdownMenuItem>
            ) : null}
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      {error ? (
        <p className="cv-why" role="alert">
          {error}
        </p>
      ) : null}
    </>
  )
}
