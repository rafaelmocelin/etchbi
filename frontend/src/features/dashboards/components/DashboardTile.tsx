import { Input } from '@/components/ui/input'
import { Button } from '@/components/ui/button'
import { useEffect, useMemo, useRef, useState } from 'react'

import { TraceModal } from '@/features/trace/TraceModal'
import { WidgetRenderer } from '@/widgets/WidgetRenderer'
import { widgetCaption } from '@/widgets/widgetCaption'

import type { HydratedLayoutItem } from '../api'
import {
  getBreakdown,
  resolveBreakdownSelection,
} from '../lib/breakdown'
import { canUpdateReading, isReportView, type ReadingView } from '../lib/reportPeriod'
import { useMoreBelow } from '../lib/useMoreBelow'
import { viewFigures } from '../lib/viewFigures'
import { viewInfoContent } from '../lib/viewInfo'
import { BreakdownSelect } from './BreakdownSelect'
import { TileMenu } from './TileMenu'
import { ViewInfo } from './ViewInfo'
import { TileFilterPill, type TileFilterPillState } from './TileFilterPill'

interface DashboardTileProps {
  workspaceId: string
  dashboardId: string
  dashboardVersion: number
  tile: HydratedLayoutItem
  datasetId: string
  isEditing: boolean
  canNavigateToPin: boolean
  isHoveredForSwap?: boolean
  filterScope: TileFilterPillState | null
  loadingSelection?: boolean
  emptyStateReason?: string | null
  /** The window on screen is this tile's saved one rather than the one the
   * control bar promises, because the filtered view could not be fetched. */
  savedResultNote?: string | null
  /** A report view's Reading and what it was written for (ADR 0024). Shown in
   * the view's info popover, never under the chart; absent for any tile that is
   * not a report view. */
  reading?: ReadingView | null
  /** Rewrite this view's Reading for the selection on screen. Provided only
   * where the viewer can edit the report (not the published viewer or the
   * share-link view); absent, the Reading offers no update. */
  onUpdateReading?: (tileId: string) => Promise<void>
  /** The breakdown column selected for this tile (session state); absent means
   * the declared default. Only used when the tile declares a breakdown. */
  breakdownSelected?: string | null
  /** Switch this tile's breakdown. Readers and editors alike; absent, the
   * header shows no breakdown control. */
  onBreakdownChange?: (tileId: string, column: string) => void
  onSwap: (spec: Record<string, unknown>) => void
  onRemove: () => void
  /** Rename the tile's headline (ADR 0010). Provided only when the viewer can
   * edit; the title is click-to-rename in edit mode. */
  onRename?: (title: string) => void | Promise<void>
  /** Edit-mode table column reorder. Omitted in view and for swapped widgets. */
  onReorderColumns?: (orderedKeys: string[]) => void
  /** Selected-tile context for the AI panel (PRD story 9): provided only
   * while the authoring panel is open; clicking the tile selects it. */
  onSelect?: () => void
  isSelected?: boolean
  /** Tile-menu AI actions (PRD stories 11-12, 49). */
  onAskAboutTile?: () => void
  tileMenuVariant?: 'dashboard' | 'canvas'
  showTileMenu?: boolean
  menuCanMutate?: boolean
  onRefreshTile?: () => void
  onWhyThisAnswer?: () => void
  onSelectWidget?: (widget: string) => Promise<void>
}

export function DashboardTile({
  workspaceId,
  dashboardId,
  dashboardVersion,
  tile,
  datasetId,
  isEditing,
  canNavigateToPin,
  isHoveredForSwap = false,
  filterScope,
  loadingSelection = false,
  emptyStateReason = null,
  savedResultNote = null,
  reading = null,
  onUpdateReading,
  breakdownSelected = null,
  onBreakdownChange,
  onSwap,
  onRemove,
  onRename,
  onReorderColumns,
  onSelect,
  isSelected = false,
  onAskAboutTile,
  tileMenuVariant = 'dashboard',
  showTileMenu,
  menuCanMutate = true,
  onRefreshTile,
  onWhyThisAnswer,
  onSelectWidget,
}: DashboardTileProps) {
  const [menuOpen, setMenuOpen] = useState(false)
  const [renaming, setRenaming] = useState(false)
  const canRename =
    Boolean(onRename) && !tile.pin_unavailable && (isEditing || tileMenuVariant === 'canvas')
  const [traceOpen, setTraceOpen] = useState(false)
  const [widgetEl, setWidgetEl] = useState<HTMLDivElement | null>(null)
  const { moreBelow, scrollDown } = useMoreBelow(widgetEl)

  const isDecoration = tile.item_type === 'decoration'
  const breakdown = isDecoration ? null : getBreakdown(tile)
  const menuVisible = (showTileMenu ?? isEditing) && !isDecoration
  const selectable = Boolean(onSelect) && !isDecoration
  // "Why does this tile say that" is answerable only when the tile carries the
  // turn that built it. Older Kept Answers may carry neither id, so the menu
  // offers no trace rather than a link to someone else's.
  const traceTarget =
    !isDecoration && tile.source_conversation_id && tile.source_turn_id
      ? {
          conversationId: tile.source_conversation_id,
          turnId: tile.source_turn_id,
        }
      : null

  function isMenuTarget(target: EventTarget | null): boolean {
    return (
      target instanceof HTMLElement &&
      Boolean(
        target.closest(
          '.dashboard-tile-menu-button, button.dashboard-tile-title, input.dashboard-tile-title, [role="menu"], .dashboard-tile-info, .dashboard-tile-breakdown, .dx-tile__more, [data-view-info-popover]',
        ),
      )
    )
  }

  // A report view keeps its Reading, its caption and its provenance behind one
  // info control in the header, so the chart is the only thing in the card
  // body (AV-7). Chat answers and Kept Answers keep their caption inline.
  const isReportTile = Boolean(reading) || isReportView(tile)
  // An undated import has a label even without an authored Reading.
  const showViewInfo = (isReportTile || tile.reading_label != null)
    && !isDecoration && !emptyStateReason && !loadingSelection
  const figures = useMemo(
    () => showViewInfo ? viewFigures(tile.widget_spec) : [],
    [showViewInfo, tile.widget_spec],
  )
  const viewInfo = showViewInfo
    ? viewInfoContent({ reading, caption: isReportTile ? widgetCaption(tile.widget_spec) : null })
    : null

  const hasDrift = tile.drift_status.length > 0
  const isFailed = tile.refresh_status === 'failed'
  const isRefreshing = tile.refresh_status === 'refreshing'
  const hasRenderableWidget = Boolean(tile.widget_spec)
  const showStaleWarning = isFailed && !hasDrift && hasRenderableWidget
  const showRefreshingWarning = isRefreshing && hasRenderableWidget
  const tileClassName = [
    'dashboard-tile',
    isEditing ? 'is-editing' : null,
    isHoveredForSwap ? 'is-hovered-for-swap' : null,
    menuOpen ? 'is-menu-open' : null,
  ]
    .filter(Boolean)
    .join(' ')

  return (
    <div
      className={tileClassName}
      aria-busy={loadingSelection || undefined}
      data-selected={isSelected ? 'true' : undefined}
      role={selectable ? 'button' : undefined}
      tabIndex={selectable ? 0 : undefined}
      aria-pressed={selectable ? isSelected : undefined}
      aria-label={
        selectable
          ? `Select tile ${tile.pin_title ?? tile.i} for AI editing`
          : undefined
      }
      onClick={
        selectable
          ? (event) => {
              if (isMenuTarget(event.target)) return
              onSelect?.()
            }
          : undefined
      }
      onKeyDown={
        selectable
          ? (event) => {
              if (event.key !== 'Enter' && event.key !== ' ') return
              if (isMenuTarget(event.target)) return
              if (event.target !== event.currentTarget) return
              event.preventDefault()
              onSelect?.()
            }
          : undefined
      }
      data-decoration={isDecoration ? 'true' : undefined}
      data-selected-state={isSelected ? 'true' : undefined}
      style={{ height: '100%', position: 'relative', display: 'flex', flexDirection: 'column', overflow: 'hidden' }}
    >
      {isDecoration ? (
        <div className="dashboard-tile-drag-handle" style={{ minHeight: 8 }} />
      ) : null}

      {/* Tile body wrapper: header stays draggable; content below cancels drag. */}
      <div
        className="dashboard-tile-body"
        style={{ position: 'relative', zIndex: 1, display: 'flex', flexDirection: 'column', flex: 1, overflow: 'hidden' }}
      >
        {/* The single agent-authored headline (ADR 0010). It replaces the
            widget body's redundant title metadata and, in edit mode, remains
            the drag grip. */}
        {!isDecoration ? (
          <div className="dashboard-tile-header">
            <TileTitle
              title={tile.pin_title}
              editing={renaming}
              setEditing={setRenaming}
              onRename={canRename ? onRename : undefined}
            />
            {breakdown && onBreakdownChange ? (
              <BreakdownSelect
                declaration={breakdown}
                value={resolveBreakdownSelection(breakdown, breakdownSelected)}
                onChange={(column) => onBreakdownChange(tile.i, column)}
              />
            ) : null}
            {viewInfo && tile.widget_spec ? (
              <ViewInfo
                title={tile.pin_title?.trim() || 'Untitled tile'}
                content={viewInfo}
                figures={figures}
                onUpdateReading={
                  onUpdateReading && canUpdateReading(reading, true, tile)
                    ? () => onUpdateReading(tile.i)
                    : undefined
                }
              />
            ) : null}
            {menuVisible ? (
              <div style={{ position: 'relative', flexShrink: 0 }}>
                  <Button variant="ghost"
                  type="button"
                  className="dashboard-tile-menu-button"
                  aria-label="Tile options"
                  onClick={() => setMenuOpen((v) => !v)}
                >
                  ···
                </Button>
                {menuOpen && (
                  <TileMenu
                    workspaceId={workspaceId}
                    dashboardId={dashboardId}
                    tileId={tile.i}
                    datasetId={datasetId}
                    dashboardVersion={dashboardVersion}
                    currentWidget={String(tile.widget_spec?.widget ?? '')}
                    refreshPaused={tile.refresh_status === 'paused'}
                    variant={tileMenuVariant}
                    canMutate={menuCanMutate}
                    onSwap={(spec) => {
                      setMenuOpen(false)
                      onSwap(spec)
                    }}
                    onClose={() => setMenuOpen(false)}
                    onRemove={() => {
                      setMenuOpen(false)
                      onRemove()
                    }}
                    onAskAboutTile={onAskAboutTile}
                    onViewTrace={
                      traceTarget ? () => setTraceOpen(true) : undefined
                    }
                    onWhyThisAnswer={
                      onWhyThisAnswer ??
                      (traceTarget ? () => setTraceOpen(true) : undefined)
                    }
                    onRefresh={onRefreshTile}
                    onRename={canRename ? () => setRenaming(true) : undefined}
                    onSelectWidget={onSelectWidget}
                  />
                )}
              </div>
            ) : null}
          </div>
        ) : null}

        <div
          className="dashboard-tile-content"
          style={{
            display: 'flex',
            flexDirection: 'column',
            flex: 1,
            minHeight: 0,
            overflow: 'hidden',
          }}
        >
          {!isDecoration && !loadingSelection && filterScope ? (
            <div
              style={{
                padding: '8px 12px 0',
              }}
            >
              <TileFilterPill scope={filterScope} />
            </div>
          ) : null}

          {/* Falling back to the saved result silently is the tile claiming to
              answer the question the control bar asked. Checkpoint 4 read
              all-time numbers under "Last 30 days" that way. */}
          {!isDecoration && !loadingSelection && savedResultNote && !emptyStateReason ? (
              <p className="reports-canvas__notice reports-canvas__notice--warning">
              {savedResultNote}
            </p>
          ) : null}

          {!isDecoration && !loadingSelection && showStaleWarning ? (
            <p className="reports-canvas__notice reports-canvas__notice--warning">
              {tile.last_refresh_error
                ? `Last refresh failed — showing last successful result. ${tile.last_refresh_error}`
                : 'Last refresh failed — showing last successful result.'}
            </p>
          ) : null}

          {!isDecoration && !loadingSelection && showRefreshingWarning ? (
            <p className="reports-canvas__notice reports-canvas__notice--muted reports-canvas__notice--flush">
              Refreshing tile — showing last successful result.
            </p>
          ) : null}

          {/* Content: text states are padded; the widget renders flush inside
              .dx-tile__widget (its own card chrome is stripped by CSS so the tile
              is the single bordered card — no card-in-card). */}
          {!isDecoration && tile.pin_unavailable ? (
            <p className="reports-canvas__notice reports-canvas__notice--muted">
              This Kept Answer has been deleted.
            </p>
          ) : !isDecoration && loadingSelection ? (
            <p className="reports-canvas__notice reports-canvas__notice--muted">
              Loading selection…
            </p>
          ) : !isDecoration && emptyStateReason ? (
            <p className="reports-canvas__notice reports-canvas__notice--secondary">
              {emptyStateReason}
            </p>
          ) : !isDecoration && isFailed && hasDrift ? (
            <div style={{ padding: '8px 12px' }}>
              <TileStateRefreshFailedWithDrift
                driftedColumns={tile.drift_status}
                pinId={tile.i}
                datasetId={datasetId}
                canNavigateToPin={canNavigateToPin}
              />
            </div>
          ) : !isDecoration && isFailed && !hasRenderableWidget ? (
            <div style={{ padding: '8px 12px' }}>
              <TileStateRefreshFailed
                error={tile.last_refresh_error}
                pinId={tile.i}
                datasetId={datasetId}
                canNavigateToPin={canNavigateToPin}
              />
            </div>
          ) : !isDecoration && isRefreshing && !hasRenderableWidget ? (
              <p className="reports-canvas__notice reports-canvas__notice--muted">
              Refreshing…
            </p>
          ) : tile.widget_spec ? (
            isDecoration ? (
              <div style={{ flex: 1, padding: '4px 0', overflow: 'auto' }}>
                <WidgetRenderer spec={tile.widget_spec} suppressTitle />
              </div>
            ) : (
              <div className="dx-tile__frame">
                <div className="dx-tile__widget" ref={setWidgetEl}>
                  <WidgetRenderer
                    spec={tile.widget_spec}
                    suppressTitle
                    hideCaption={isReportTile}
                    noteLabel="Note stays fixed"
                    onReorderColumns={
                      isEditing && !tile.widget_override && onReorderColumns
                        ? onReorderColumns
                        : undefined
                    }
                  />
                </div>
                {moreBelow ? (
                  <>
                    <div className="dx-tile__fade" aria-hidden="true" />
                    <Button variant="ghost"
                      type="button"
                      className="dx-tile__more"
                      data-testid="tile-more-below"
                      onClick={scrollDown}
                    >
                      More below
                    </Button>
                  </>
                ) : null}
              </div>
            )
          ) : (
            <p className="reports-canvas__notice reports-canvas__notice--secondary">
              Widget unavailable.
            </p>
          )}
        </div>
      </div>
      {traceTarget ? (
        <TraceModal
          conversationId={traceTarget.conversationId}
          turnId={traceTarget.turnId}
          open={traceOpen}
          onOpenChange={setTraceOpen}
        />
      ) : null}
    </div>
  )
}

/** The title button and the canvas menu open the same inline editor. */
function TileTitle({
  title,
  editing,
  setEditing,
  onRename,
}: {
  title: string | null
  editing: boolean
  setEditing: (editing: boolean) => void
  onRename?: (title: string) => void | Promise<void>
}) {
  const display = title?.trim() || 'Untitled tile'
  const inputRef = useRef<HTMLInputElement>(null)
  const buttonRef = useRef<HTMLButtonElement>(null)
  const returnFocus = useRef(false)

  useEffect(() => {
    if (editing) {
      inputRef.current?.focus()
      inputRef.current?.select()
    } else if (returnFocus.current) {
      returnFocus.current = false
      buttonRef.current?.focus()
    }
  }, [editing])

  if (!onRename) {
    return (
      <p className="dashboard-tile-title" title={display}>
        {display}
      </p>
    )
  }

  if (editing) {
    return (
      <Input
        ref={inputRef}
        className="dashboard-tile-title"
        aria-label="Tile title"
        defaultValue={display}
        onMouseDown={(event) => event.stopPropagation()}
        onBlur={(event) => {
          setEditing(false)
          const next = event.currentTarget.value.trim()
          if (next && next !== display) void onRename(next)
        }}
        onKeyDown={(event) => {
          if (event.nativeEvent.isComposing) return
          if (event.key !== 'Enter' && event.key !== 'Escape') return
          event.preventDefault()
          event.stopPropagation()
          returnFocus.current = true
          if (event.key === 'Escape') event.currentTarget.value = display
          event.currentTarget.blur()
        }}
      />
    )
  }

  return (
    <Button
      ref={buttonRef}
      variant="ghost"
      type="button"
      className="dashboard-tile-title"
      title="Rename tile"
      onMouseDown={(event) => event.stopPropagation()}
      onClick={() => setEditing(true)}
    >
      {display}
    </Button>
  )
}

function TileStateRefreshFailedWithDrift({
  driftedColumns,
  pinId,
  datasetId,
  canNavigateToPin,
}: {
  driftedColumns: string[]
  pinId: string
  datasetId: string
  canNavigateToPin: boolean
}) {
  return (
    <div>
      <p className="reports-canvas__failure-copy">
        Column{driftedColumns.length > 1 ? 's' : ''}{' '}
        <strong>{driftedColumns.join(', ')}</strong>{' '}
        {driftedColumns.length > 1 ? 'were' : 'was'} removed or changed —
        this Kept Answer may need updating.
      </p>
      {canNavigateToPin ? (
        <a
          href={`/datasets/${datasetId}/kept-answers?pin=${pinId}`}
          className="reports-canvas__source-link"
        >
          Open Kept Answer →
        </a>
      ) : (
        <p className="reports-canvas__muted-copy">
          Ask a Workspace editor to update the source Kept Answer.
        </p>
      )}
    </div>
  )
}

function TileStateRefreshFailed({
  error,
  pinId,
  datasetId,
  canNavigateToPin,
}: {
  error: string | null
  pinId: string
  datasetId: string
  canNavigateToPin: boolean
}) {
  return (
    <div>
      <p className="reports-canvas__failure-copy">
        {error ?? 'Refresh failed.'}
      </p>
      {canNavigateToPin ? (
        <a
          href={`/datasets/${datasetId}/kept-answers?pin=${pinId}`}
          className="reports-canvas__source-link"
        >
          Open Kept Answer →
        </a>
      ) : (
        <p className="reports-canvas__muted-copy">
          Ask a Workspace editor to update the source Kept Answer.
        </p>
      )}
    </div>
  )
}
