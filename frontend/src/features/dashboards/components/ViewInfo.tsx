import { Button } from '@/components/ui/button'
import { Fragment, useCallback, useEffect, useRef, useState, type PointerEvent } from 'react'
import { AlertTriangle, Info } from 'lucide-react'

import { Popover, PopoverAnchor, PopoverContent } from '@/components/ui/popover'

import type { ViewInfoContent } from '../lib/viewInfo'
import type { ViewFigure } from '../lib/viewFigures'

/** Hover opens after a short pause and closes after a longer one, so the
 * pointer can travel from the trigger into the popover. */
const HOVER_OPEN_MS = 150
const HOVER_CLOSE_MS = 200

interface ViewInfoProps {
  /** The view's headline, used for the accessible names. */
  title: string
  content: ViewInfoContent
  figures?: ViewFigure[]
  /** Rewrite this view's Reading for the selection on screen. Absent where the
   * viewer cannot edit (published report, share link): the popover then offers
   * no update. */
  onUpdateReading?: () => Promise<void>
}

/**
 * Everything that explains a report view, behind one control in its header
 * (AV-7): the Reading, what could not be drawn, what the Reading was written
 * for and the rows the view counts. Click, tap or Enter/Space opens it; a mouse
 * also opens it on hover. A view that counts different rows from the others
 * keeps a visible "Different rows" marker that opens the same popover.
 */
export function ViewInfo({ title, content, figures = [], onUpdateReading }: ViewInfoProps) {
  const [open, setOpen] = useState(false)
  const [updating, setUpdating] = useState(false)
  const [updateError, setUpdateError] = useState<string | null>(null)
  // Opened by hovering (not focused, closes when the pointer leaves) until a
  // click, tap or key press pins it open.
  const pinnedRef = useRef(false)
  const hoverOpenedRef = useRef(false)
  const timerRef = useRef<number | null>(null)
  const lastTriggerRef = useRef<HTMLButtonElement | null>(null)
  // Focus went into the popover when it opened, so it returns to the trigger
  // when the popover closes, unless the person clicked elsewhere meanwhile.
  const restoreFocusRef = useRef(false)
  const interactedOutsideRef = useRef(false)
  const mountedRef = useRef(true)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      if (timerRef.current !== null) window.clearTimeout(timerRef.current)
    }
  }, [])

  const clearTimer = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current)
      timerRef.current = null
    }
  }, [])

  const setOpenState = useCallback(
    (next: boolean) => {
      clearTimer()
      if (!next) {
        pinnedRef.current = false
        hoverOpenedRef.current = false
      }
      setOpen(next)
    },
    [clearTimer],
  )

  function onTriggerPointerEnter(event: PointerEvent<HTMLButtonElement>) {
    if (event.pointerType !== 'mouse' || pinnedRef.current) return
    lastTriggerRef.current = event.currentTarget
    clearTimer()
    if (open) return
    timerRef.current = window.setTimeout(() => {
      hoverOpenedRef.current = true
      setOpen(true)
    }, HOVER_OPEN_MS)
  }

  function onHoverLeave(event: PointerEvent<HTMLElement>) {
    if (event.pointerType !== 'mouse' || pinnedRef.current) return
    clearTimer()
    timerRef.current = window.setTimeout(() => setOpenState(false), HOVER_CLOSE_MS)
  }

  function onHoverEnterContent(event: PointerEvent<HTMLElement>) {
    if (event.pointerType === 'mouse') clearTimer()
  }

  function onTriggerClick(button: HTMLButtonElement) {
    lastTriggerRef.current = button
    clearTimer()
    if (open && hoverOpenedRef.current && !pinnedRef.current) {
      // The popover is already showing because of the hover: a click keeps it
      // there rather than toggling it shut under the pointer.
      pinnedRef.current = true
      hoverOpenedRef.current = false
      return
    }
    if (open) {
      setOpenState(false)
      return
    }
    pinnedRef.current = true
    hoverOpenedRef.current = false
    setOpen(true)
  }

  async function handleUpdate() {
    if (!onUpdateReading || updating) return
    setUpdating(true)
    setUpdateError(null)
    try {
      await onUpdateReading()
    } catch (error) {
      if (mountedRef.current) {
        setUpdateError(
          error instanceof Error && error.message
            ? error.message
            : 'Could not update this reading.',
        )
      }
    } finally {
      if (mountedRef.current) setUpdating(false)
    }
  }

  if (!content.show && !figures.length) return null

  const triggerLabel = content.triggerNote
    ? `About ${title} — ${content.triggerNote}`
    : `About ${title}`
  const showUpdate = Boolean(onUpdateReading) && content.mismatched

  return (
    <Popover open={open} onOpenChange={setOpenState}>
      <PopoverAnchor asChild>
        <span className="dx-viewinfo dashboard-tile-info" data-view-info-root>
          <Button variant="ghost"
            type="button"
            className="dx-viewinfo__trigger"
            data-testid="view-info-trigger"
            aria-label={triggerLabel}
            aria-haspopup="dialog"
            aria-expanded={open}
            data-mismatched={content.mismatched ? 'true' : undefined}
            onClick={(event) => onTriggerClick(event.currentTarget)}
            onPointerEnter={onTriggerPointerEnter}
            onPointerLeave={onHoverLeave}
          >
            <Info size={14} aria-hidden="true" />
            {content.mismatched ? (
              <span className="dx-viewinfo__dot" data-testid="view-info-dot" aria-hidden="true" />
            ) : null}
          </Button>
          {content.rowsDiffer ? (
            <Button variant="ghost"
              type="button"
              className="dx-viewinfo__marker"
              data-testid="view-info-different-rows"
              aria-haspopup="dialog"
              aria-expanded={open}
              aria-label={`${title}: different rows from the other views`}
              onClick={(event) => onTriggerClick(event.currentTarget)}
              onPointerEnter={onTriggerPointerEnter}
              onPointerLeave={onHoverLeave}
            >
              <AlertTriangle size={14} aria-hidden="true" />
              <span>Different rows</span>
            </Button>
          ) : null}
        </span>
      </PopoverAnchor>
      <PopoverContent
        className="dx-viewinfo__content"
        align="end"
        collisionPadding={16}
        aria-label={`About ${title}`}
        data-testid="view-info-content"
        data-view-info-popover
        data-mismatched={content.mismatched ? 'true' : undefined}
        onPointerEnter={onHoverEnterContent}
        onPointerLeave={onHoverLeave}
        onOpenAutoFocus={(event) => {
          // A hover must not steal focus; a click, tap or key press moves it in.
          interactedOutsideRef.current = false
          restoreFocusRef.current = !hoverOpenedRef.current
          if (hoverOpenedRef.current) event.preventDefault()
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          if (restoreFocusRef.current && !interactedOutsideRef.current) {
            lastTriggerRef.current?.focus()
          }
        }}
        onInteractOutside={(event) => {
          // A click on the trigger is handled by the trigger, not as "outside".
          const target = event.target
          if (target instanceof Element && target.closest('[data-view-info-root]')) {
            event.preventDefault()
            return
          }
          interactedOutsideRef.current = true
        }}
      >
        {figures.length > 0 && <Figures rows={figures} />}
        {content.sections.map((section) => {
          switch (section.kind) {
            case 'refresh':
              return <p key="refresh" className="dx-viewinfo__meta">{section.text}</p>
            case 'reading':
              return (
                <p key="reading" className="dx-viewinfo__reading" data-testid="view-info-reading">
                  {section.text}
                </p>
              )
            case 'caption':
              return (
                <p key="caption" className="dx-viewinfo__note" data-testid="view-info-caption">
                  {section.text}
                </p>
              )
            case 'label':
              return (
                <p key="label" className="dx-viewinfo__meta" data-testid="view-info-label">
                  {section.text}
                </p>
              )
            case 'mismatch':
              return (
                <div key="mismatch" className="dx-viewinfo__stale" data-testid="view-info-mismatch">
                  <p className="dx-viewinfo__meta dx-viewinfo__meta--warn">{section.text}</p>
                  {showUpdate ? (
                    <Button variant="ghost"
                      type="button"
                      className="dx-viewinfo__action"
                      data-testid="view-info-update"
                      disabled={updating}
                      onClick={() => void handleUpdate()}
                    >
                      {updating ? 'Updating…' : 'Update reading'}
                    </Button>
                  ) : null}
                  {updateError ? (
                    <p className="dx-viewinfo__error" role="alert" data-testid="view-info-error">
                      {updateError}
                    </p>
                  ) : null}
                </div>
              )
            case 'rows':
              return (
                <p
                  key="rows"
                  className="dx-viewinfo__meta"
                  data-testid="view-info-rows"
                  data-differs={content.rowsDiffer ? 'true' : undefined}
                >
                  {section.text}
                </p>
              )
          }
        })}
      </PopoverContent>
    </Popover>
  )
}

function Figures({ rows }: { rows: ViewFigure[] }) {
  const list = (
    <dl className="dx-viewinfo__figures" aria-label="Figures shown">
      {rows.map(({ label, value, detail }, index) => (
        <Fragment key={index}>
          <dt>{label}</dt>
          <dd className="figures">{value}</dd>
          {detail && <dd className="dx-viewinfo__detail figures">{detail}</dd>}
        </Fragment>
      ))}
    </dl>
  )
  // A long ranking should not push the Reading and its warning out of sight.
  return rows.length > 6 ? (
    <details className="dx-viewinfo__list">
      <summary>Figures shown ({rows.length})</summary>
      {list}
    </details>
  ) : list
}
