import type { ReactNode } from 'react'

import { Button } from '@/components/ui/button'
import { SectionLabel } from '@/components/ui/section-label'
import type { Pin } from './api'
import { FreshnessPill } from './FreshnessPill'
import { PinPreview } from './PinPreview'
import type { PinFreshness } from './pinLibrary'

export interface PinLibraryCardProps {
  pin: Pin
  freshness: PinFreshness
  /** Uppercase widget-type eyebrow, e.g. "Ranked breakdown" / "Table · 42 rows". */
  eyebrow: string
  /** Capped preview height in px (default 122; the flat view passes 92). */
  previewHeight?: number
  selected?: boolean
  /** Lifecycle views (Archived/Trash) are not bulk-selectable. */
  selectable?: boolean
  onToggleSelected?: () => void
  /** Failed-state primary action (Retry refresh button). */
  onRetryRefresh?: () => void
  /** Right-hand footer slot: flat-view group label, staging "+ Add", etc. */
  footerAction?: ReactNode
  /** Interactive ⋯ menu trigger element, provided by the page (Radix). */
  menuSlot?: ReactNode
  testId?: string
}

function CheckIcon() {
  return (
    <svg aria-hidden="true" height="9" viewBox="0 0 11 9" width="11">
      <path
        className="pl-check-icon"
        d="M1 4.5L4 7.5L10 1"
        fill="none"
      />
    </svg>
  )
}

function FailureIcon() {
  return (
    <svg aria-hidden="true" height="22" viewBox="0 0 24 24" width="22">
      <path
        className="pl-failure-icon"
        d="M12 3L1 21h22L12 3z"
        fill="none"
      />
      <line
        className="pl-failure-icon"
        x1="12"
        x2="12"
        y1="9.5"
        y2="14"
      />
      <circle className="pl-failure-icon" cx="12" cy="17" r="1" />
    </svg>
  )
}

export function PinLibraryCard({
  pin,
  freshness,
  eyebrow,
  previewHeight = 122,
  selected = false,
  selectable = true,
  onToggleSelected,
  onRetryRefresh,
  footerAction,
  menuSlot,
  testId,
}: PinLibraryCardProps): JSX.Element {
  const isFailed = freshness.tier === 'failed'

  return (
    <div
      className="pl-card"
      data-failed={isFailed ? '1' : undefined}
      data-selected={selected ? '1' : undefined}
      data-testid={testId ?? 'pin-card'}
    >
      <div className="pl-card-header">
        <div className="pl-card-heading">
          {selectable ? (
            <button
              aria-checked={selected}
              aria-label={`Select ${pin.title}`}
              className="pl-cb"
              data-on={selected ? '1' : undefined}
              onClick={onToggleSelected}
              role="checkbox"
              type="button"
            >
              {selected ? <CheckIcon /> : null}
            </button>
          ) : null}
          <div style={{ minWidth: 0 }}>
            <div
              className="pl-clamp1 pl-card-title"
              title={pin.title}
            >
              {pin.title}
            </div>
            <SectionLabel className="pl-card-eyebrow">
              {eyebrow}
            </SectionLabel>
          </div>
        </div>
        {menuSlot}
      </div>

      {isFailed ? (
        <div className="pl-failed-content" data-compact={previewHeight < 122 || undefined} style={{ height: previewHeight }}>
          <FailureIcon />
          <div>
            <div className="pl-failed-message">Last refresh failed.</div>
            <div className="pl-failed-detail">
              {pin.last_refresh_error}
            </div>
          </div>
          {onRetryRefresh ? (
            <Button onClick={onRetryRefresh} size="sm" variant="outline">
              Retry refresh
            </Button>
          ) : null}
        </div>
      ) : (
        <PinPreview height={previewHeight ?? 122} pin={pin} />
      )}

      {!isFailed && pin.comparison_unavailable_reason ? (
        <p
          className="pl-comparison-note"
        >
          {pin.comparison_unavailable_reason}
        </p>
      ) : null}

      <div className="pl-card-footer">
        <FreshnessPill freshness={freshness} />
        {footerAction}
      </div>
    </div>
  )
}
