import { useState } from 'react'

import { Button } from '@/components/ui/button'
import { SectionLabel } from '@/components/ui/section-label'
import { formatRelativeTime } from '@/features/dataset-settings/lib/profiling'
import { type DriftReport } from '@/features/dataset-settings/api'

interface DriftItem {
  column: string
  change_type: 'additive' | 'modifying' | 'destructive'
}

interface DriftBannerProps {
  busy: boolean
  needsConfiguration: boolean
  onAccept: () => Promise<void>
  onDismiss: (column: string, change_type: string) => Promise<void>
  report: DriftReport
}

const PREVIEW_COUNT = 8

const CHANGE_TYPE_CONFIG = {
  additive: { label: 'Added' },
  modifying: { label: 'Modified' },
  destructive: { label: 'Removed' },
} as const

function buildItems(report: DriftReport): DriftItem[] {
  return [
    ...report.additive.map((col) => ({ column: col, change_type: 'additive' as const })),
    ...report.modifying.map((col) => ({ column: col, change_type: 'modifying' as const })),
    ...report.destructive.map((col) => ({ column: col, change_type: 'destructive' as const })),
  ]
}

export function DriftBanner({
  report, onAccept, onDismiss, busy, needsConfiguration,
}: DriftBannerProps) {
  const [expanded, setExpanded] = useState(false)
  const items = buildItems(report)

  if (items.length === 0) {
    return null
  }

  const visibleItems =
    expanded || items.length <= PREVIEW_COUNT ? items : items.slice(0, PREVIEW_COUNT)
  const hiddenCount = items.length - visibleItems.length

  return (
    <div
      role="region"
      aria-label="Schema drift"
      className="ds-drift max-h-[min(40vh,22rem)] shrink-0 overflow-y-auto border border-[var(--rule)] bg-[var(--raised)] p-5"
    >
      <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
        <div>
          <SectionLabel>Schema drift</SectionLabel>
          <p className="mt-1 text-[length:var(--text-ui)] text-[var(--ink)]">
            Refreshing a Report doesn’t clear changes to the source. Check the columns below
            before accepting the current schema.
            {needsConfiguration
              ? ' Then choose Continue configuration to review the definitions before asking new questions.'
              : ' Dismiss a change if you expected it.'}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-3">
          <span className="text-[length:var(--text-meta)] text-[var(--ink-soft)]">
            Last checked {report.checked_at ? formatRelativeTime(report.checked_at) : 'unknown'}
          </span>
          <Button disabled={busy} onClick={() => void onAccept()} type="button">
            Accept current schema
          </Button>
        </div>
      </div>

      <ul className="space-y-2">
        {visibleItems.map((item) => {
          const config = CHANGE_TYPE_CONFIG[item.change_type]
          const key = `${item.column}:${item.change_type}`

          return (
            <li
              key={key}
              className="ds-drift__item flex items-center justify-between border px-4 py-2.5"
              data-change={item.change_type}
            >
              <div className="flex items-center gap-2.5">
                <SectionLabel className="ds-drift__label">{config.label}</SectionLabel>
                <code className="font-[var(--font-code)] text-[length:var(--text-ui)] text-[var(--ink)]">
                  {item.column}
                </code>
              </div>
              <Button
                aria-label={`Dismiss drift for ${item.column}`}
                disabled={busy}
                onClick={() => void onDismiss(item.column, item.change_type)}
                size="sm"
                type="button"
                variant="ghost"
                className="h-7 px-2.5 text-[length:var(--text-meta)] text-[var(--ink-soft)] hover:text-[var(--ink)]"
              >
                Dismiss
              </Button>
            </li>
          )
        })}
      </ul>
      {hiddenCount > 0 ? (
        <button
          className="mt-3 text-[length:var(--text-meta)] text-[var(--ink-soft)] underline-offset-2 hover:text-[var(--ink)] hover:underline"
          onClick={() => setExpanded(true)}
          type="button"
        >
          Show {hiddenCount} more
        </button>
      ) : null}
    </div>
  )
}
