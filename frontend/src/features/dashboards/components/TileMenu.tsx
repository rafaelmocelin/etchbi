import { Button } from '@/components/ui/button'
import { useState } from 'react'
import { setPinRefreshPaused } from '@/features/pins/api'
import { WidgetSwapMenu } from './WidgetSwapMenu'

interface TileMenuProps {
  workspaceId: string
  dashboardId: string
  tileId: string
  datasetId: string
  dashboardVersion?: number
  currentWidget: string
  /** Whether this tile's pin has had its scheduled refresh paused by a person.
   * Derived from the hydrated tile's `refresh_status`. */
  refreshPaused: boolean
  onSwap: (spec: Record<string, unknown>) => void
  onClose: () => void
  onRemove: () => void
  onAskAboutTile?: () => void
  /** Open the trace debugger on the turn that built this tile. Absent when the
   * tile has no turn to trace, such as a Kept Answer from before build turns
   * were recorded. */
  onViewTrace?: () => void
  /** Conversation canvas menu (Slice 5). Default keeps the dashboard menu. */
  variant?: 'dashboard' | 'canvas'
  onRename?: () => void
  onRefresh?: () => void
  onWhyThisAnswer?: () => void
  onSelectWidget?: (widget: string) => Promise<void>
  canMutate?: boolean
}

export function TileMenu({
  workspaceId,
  dashboardId,
  tileId,
  currentWidget,
  refreshPaused,
  onSwap,
  onClose,
  onRemove,
  onAskAboutTile,
  onViewTrace,
  variant = 'dashboard',
  onRename,
  onRefresh,
  onWhyThisAnswer,
  onSelectWidget,
  canMutate = true,
}: TileMenuProps) {
  const [showSwapMenu, setShowSwapMenu] = useState(false)
  // The write we just made, before the dashboard rehydrates. `null` means "no
  // local write yet, trust the hydrated tile".
  const [pausedOverride, setPausedOverride] = useState<boolean | null>(null)
  const [pauseError, setPauseError] = useState<string | null>(null)
  const paused = pausedOverride ?? refreshPaused

  async function handleTogglePause() {
    const next = !paused
    setPauseError(null)
    try {
      await setPinRefreshPaused(workspaceId, tileId, next)
      setPausedOverride(next)
    } catch {
      setPauseError(
        next ? 'Could not pause refresh.' : 'Could not resume refresh.',
      )
    }
  }

  return (
    <div
      role="menu"
      className="reports-canvas__menu"
      data-has-swap={showSwapMenu ? 'true' : undefined}
    >
      {showSwapMenu ? (
        <WidgetSwapMenu
          workspaceId={workspaceId}
          dashboardId={dashboardId}
          tileId={tileId}
          currentWidget={currentWidget}
          onBack={() => setShowSwapMenu(false)}
          onClose={onClose}
          onSwap={onSwap}
          onSelectWidget={onSelectWidget}
        />
      ) : variant === 'canvas' ? (
        <>
          {onAskAboutTile ? (
            <Button variant="ghost"
              type="button"
              role="menuitem"
              onClick={() => {
                onClose()
                onAskAboutTile()
              }}
              className="reports-canvas__menu-item"
            >
              Ask EtchBI about this
            </Button>
          ) : null}
          {onWhyThisAnswer || onViewTrace ? (
            <Button variant="ghost"
              type="button"
              role="menuitem"
              onClick={() => {
                onClose()
                ;(onWhyThisAnswer ?? onViewTrace)?.()
              }}
              className="reports-canvas__menu-item"
            >
              Why this answer
            </Button>
          ) : null}
          {onRefresh ? (
            <Button variant="ghost"
              type="button"
              role="menuitem"
              onClick={() => {
                onClose()
                onRefresh()
              }}
              className="reports-canvas__menu-item"
            >
              Refresh
            </Button>
          ) : null}
          {onRename && canMutate ? (
            <Button variant="ghost"
              type="button"
              role="menuitem"
              onClick={() => {
                onClose()
                onRename()
              }}
              className="reports-canvas__menu-item"
            >
              Rename
            </Button>
          ) : null}
          {canMutate ? (
            <Button variant="ghost"
              type="button"
              role="menuitem"
              onClick={() => setShowSwapMenu(true)}
              className="reports-canvas__menu-item"
            >
              Swap widget
            </Button>
          ) : null}
          {canMutate ? (
            <>
              <hr
                className="reports-canvas__menu-separator"
              />
              <Button variant="ghost"
                type="button"
                role="menuitem"
                onClick={onRemove}
                className="reports-canvas__menu-item reports-canvas__menu-item--destructive"
              >
                Remove
              </Button>
            </>
          ) : null}
        </>
      ) : (
        <>
          {onViewTrace && (
            <Button variant="ghost"
              type="button"
              role="menuitem"
              onClick={() => {
                onClose()
                onViewTrace()
              }}
              className="reports-canvas__menu-item"
            >
              View trace
            </Button>
          )}
          <Button variant="ghost"
            type="button"
            role="menuitem"
            onClick={() => setShowSwapMenu(true)}
            className="reports-canvas__menu-item"
          >
            Swap widget
          </Button>
          <Button variant="ghost"
            type="button"
            role="menuitem"
            onClick={() => {
              void handleTogglePause()
            }}
            className="reports-canvas__menu-item"
          >
            {paused ? 'Resume refresh' : 'Pause refresh'}
          </Button>
          {pauseError ? (
            <div
              role="alert"
              className="reports-canvas__menu-error"
            >
              {pauseError}
            </div>
          ) : null}
          <hr
            className="reports-canvas__menu-separator"
          />
          <Button variant="ghost"
            type="button"
            role="menuitem"
            onClick={onRemove}
            className="reports-canvas__menu-item reports-canvas__menu-item--destructive"
          >
            Remove tile
          </Button>
        </>
      )}
    </div>
  )
}
