import { Button } from '@/components/ui/button'
import { useEffect, useState } from 'react'

import type { SwapOption } from '../api'
import { getSwapOptions, swapTileWidget } from '../api'

interface WidgetSwapMenuProps {
  workspaceId: string
  dashboardId: string
  tileId: string
  currentWidget: string
  onBack: () => void
  onClose: () => void
  onSwap: (spec: Record<string, unknown>) => void
  /** When set, persist through this callback instead of the dashboard swap route. */
  onSelectWidget?: (widget: string) => Promise<void>
}

function widgetLabel(widget: string): string {
  return widget.replace(/_/g, ' ')
}

function previewFor(widget: string) {
  switch (widget) {
    case 'tabular':
      return (
        <svg viewBox="0 0 120 44" width="100%" height="44" aria-hidden="true">
          <rect x="1" y="1" width="118" height="42" rx="0" fill="var(--raised)" stroke="var(--rule)" />
          <path d="M40 6v32M82 6v32M6 16h108M6 28h108" stroke="var(--muted)" strokeWidth="1" />
        </svg>
      )
    case 'time_trend':
      return (
        <svg viewBox="0 0 120 44" width="100%" height="44" aria-hidden="true">
          <rect x="1" y="1" width="118" height="42" rx="0" fill="var(--raised)" stroke="var(--rule)" />
          <path d="M10 30c10-2 16-10 27-9 8 0 12 4 18 4 10 0 14-13 27-13 9 0 16 5 28 5" fill="none" stroke="var(--series-1)" strokeWidth="2" />
        </svg>
      )
    case 'ranked_breakdown':
      return (
        <svg viewBox="0 0 120 44" width="100%" height="44" aria-hidden="true">
          <rect x="1" y="1" width="118" height="42" rx="0" fill="var(--raised)" stroke="var(--rule)" />
          <rect x="10" y="10" width="70" height="7" rx="0" fill="var(--series-1)" />
          <rect x="10" y="20" width="52" height="7" rx="0" fill="var(--ink-soft)" />
          <rect x="10" y="30" width="38" height="7" rx="0" fill="var(--muted)" />
        </svg>
      )
    case 'single_number':
      return (
        <svg viewBox="0 0 120 44" width="100%" height="44" aria-hidden="true">
          <rect x="1" y="1" width="118" height="42" rx="0" fill="var(--raised)" stroke="var(--rule)" />
          <text x="12" y="29" fill="var(--ink)" fontSize="20" fontWeight="700">
            42k
          </text>
        </svg>
      )
    default:
      return (
        <svg viewBox="0 0 120 44" width="100%" height="44" aria-hidden="true">
          <rect x="1" y="1" width="118" height="42" rx="0" fill="var(--raised)" stroke="var(--rule)" />
          <rect x="10" y="10" width="70" height="4" rx="0" fill="var(--muted)" />
          <rect x="10" y="19" width="98" height="4" rx="0" fill="var(--rule)" />
          <rect x="10" y="28" width="85" height="4" rx="0" fill="var(--rule)" />
        </svg>
      )
  }
}

export function WidgetSwapMenu({
  workspaceId,
  dashboardId,
  tileId,
  currentWidget,
  onBack,
  onClose,
  onSwap,
  onSelectWidget,
}: WidgetSwapMenuProps) {
  const [options, setOptions] = useState<SwapOption[]>([])
  const [error, setError] = useState<string | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [pendingWidget, setPendingWidget] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false

    getSwapOptions(workspaceId, dashboardId, tileId)
      .then((loaded) => {
        if (cancelled) return
        setOptions(loaded)
        setError(null)
      })
      .catch(() => {
        if (cancelled) return
        setError('Could not load swap options.')
      })
      .finally(() => {
        if (cancelled) return
        setIsLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [workspaceId, dashboardId, tileId])

  async function handleSwap(targetWidget: string) {
    setPendingWidget(targetWidget)
    try {
      if (onSelectWidget) {
        await onSelectWidget(targetWidget)
        onSwap({})
        onClose()
        return
      }
      const spec = await swapTileWidget(workspaceId, dashboardId, tileId, targetWidget)
      onSwap(spec)
      onClose()
    } catch {
      setError('Could not swap widget.')
    } finally {
      setPendingWidget(null)
    }
  }

  return (
    <div className="reports-canvas__swap-menu">
      <div className="reports-canvas__swap-header">
        <Button variant="ghost"
          type="button"
          onClick={onBack}
          className="reports-canvas__swap-back"
        >
          ← Back
        </Button>
        <span className="reports-canvas__swap-title">
          Swap widget
        </span>
        <span className="reports-canvas__swap-spacer" />
      </div>

      {isLoading ? (
        <p className="reports-canvas__swap-status">
          Loading options…
        </p>
      ) : null}

      {error ? (
        <p className="reports-canvas__swap-status reports-canvas__swap-status--error">
          {error}
        </p>
      ) : null}

      {!isLoading &&
        !error &&
        options.map((option) => {
          const isCurrent = option.widget === currentWidget
          const isPending = pendingWidget === option.widget

          return (
            <div key={option.widget} className="reports-canvas__swap-option" data-compatible={option.compatible || isCurrent ? 'true' : 'false'}>
              <div className="reports-canvas__swap-option-layout">
                <div>{previewFor(option.widget)}</div>
                <div>
                  <div className="reports-canvas__swap-option-heading">
                    <strong className="reports-canvas__swap-option-name">
                      {widgetLabel(option.widget)}
                    </strong>
                    {isCurrent ? (
                      <span className="reports-canvas__swap-current">
                        Current
                      </span>
                    ) : option.compatible ? (
                      <Button variant="ghost"
                        type="button"
                        onClick={() => void handleSwap(option.widget)}
                        disabled={isPending}
                        className="reports-canvas__swap-action"
                        data-pending={isPending ? 'true' : undefined}
                      >
                        {isPending ? 'Swapping…' : 'Swap →'}
                      </Button>
                    ) : null}
                  </div>
                  <p className="reports-canvas__swap-description" data-compatible={option.compatible ? 'true' : 'false'}>
                    {isCurrent
                      ? 'Already applied to this tile.'
                      : option.reason ?? 'Compatible with this pin.'}
                  </p>
                </div>
              </div>
            </div>
          )
        })}
    </div>
  )
}
