import { useRef, useState } from 'react'
import { Responsive, WidthProvider } from 'react-grid-layout'
import type { Layout } from 'react-grid-layout'


import type { HydratedLayoutItem } from '../api'
import {
  GRID_BREAKPOINTS,
  GRID_COLS_BY_BREAKPOINT,
  GRID_COLUMNS,
  layoutsForAllBreakpoints,
} from '../lib/canvasLayout'
import { defaultTileSize, getWidgetMinSize, narrowReaderHeight, widgetTypeFromSpec } from '../lib/widgetSizing'
import { DashboardDragGuides } from './DashboardDragGuides'
import type { ReadingView } from '../lib/reportPeriod'
import { DashboardTile } from './DashboardTile'
import type { TileFilterPillState } from './TileFilterPill'

const ResponsiveGridLayout = WidthProvider(Responsive)
const GRID_ROW_HEIGHT = 24
const GRID_MARGIN: [number, number] = [8, 8]
const GRID_PADDING: [number, number] = [16, 16]

interface DragState {
  activeX: number
  activeY: number
  isActive: boolean
  hoveredSwapTileId: string | null
  mode: 'drag' | 'resize' | null
}

function cloneLayoutItems(layout: Layout[]): Layout[] {
  return layout.map((item) => ({ ...item }))
}

function swapTilePositions(
  layout: Layout[],
  originLayout: Layout[],
  draggedTileId: string,
  targetTileId: string,
): Layout[] {
  const draggedOrigin = originLayout.find((item) => item.i === draggedTileId)
  const targetOrigin = originLayout.find((item) => item.i === targetTileId)

  if (!draggedOrigin || !targetOrigin) {
    return layout
  }

  return layout.map((item) => {
    if (item.i === draggedTileId) {
      return {
        ...item,
        x: targetOrigin.x,
        y: targetOrigin.y,
      }
    }

    if (item.i === targetTileId) {
      return {
        ...item,
        x: draggedOrigin.x,
        y: draggedOrigin.y,
      }
    }

    return item
  })
}

function findTileUnderCenter(layout: Layout[], draggedItem: Layout): Layout | undefined {
  const cx = draggedItem.x + draggedItem.w / 2
  const cy = draggedItem.y + draggedItem.h / 2

  return layout.find(
    (tile) =>
      tile.i !== draggedItem.i &&
      cx >= tile.x &&
      cx < tile.x + tile.w &&
      cy >= tile.y &&
      cy < tile.y + tile.h,
  )
}

function doItemsOverlap(left: Layout, right: Layout): boolean {
  return (
    left.i !== right.i &&
    left.x < right.x + right.w &&
    left.x + left.w > right.x &&
    left.y < right.y + right.h &&
    left.y + left.h > right.y
  )
}

function getOverlapArea(left: Layout, right: Layout): number {
  const overlapWidth = Math.max(0, Math.min(left.x + left.w, right.x + right.w) - Math.max(left.x, right.x))
  const overlapHeight = Math.max(0, Math.min(left.y + left.h, right.y + right.h) - Math.max(left.y, right.y))
  return overlapWidth * overlapHeight
}

const SWAP_OVERLAP_RATIO = 0.5

function findMajorityOverlapTile(layout: Layout[], draggedItem: Layout): Layout | undefined {
  const draggedArea = draggedItem.w * draggedItem.h
  if (draggedArea <= 0) return undefined

  let bestTile: Layout | undefined
  let bestRatio = SWAP_OVERLAP_RATIO

  for (const tile of layout) {
    if (tile.i === draggedItem.i) continue
    const ratio = getOverlapArea(tile, draggedItem) / draggedArea
    if (ratio > bestRatio) {
      bestRatio = ratio
      bestTile = tile
    }
  }

  return bestTile
}

function findSwapTarget(originLayout: Layout[], droppedItem: Layout): Layout | undefined {
  return (
    findTileUnderCenter(originLayout, droppedItem) ??
    findMajorityOverlapTile(originLayout, droppedItem)
  )
}

function applyDroppedItem(layout: Layout[], droppedItem: Layout): Layout[] {
  return layout.map((item) =>
    item.i === droppedItem.i
      ? {
          ...item,
          x: droppedItem.x,
          y: droppedItem.y,
          w: droppedItem.w,
          h: droppedItem.h,
        }
      : item,
  )
}

function pushCollidingNeighborsDown(layout: Layout[], anchorIds: string[]): Layout[] {
  const result = cloneLayoutItems(layout)
  const anchorSet = new Set(anchorIds)
  const queue: string[] = [...anchorIds]
  const maxIterations = result.length * result.length + 8

  for (let iterations = 0; iterations < maxIterations && queue.length > 0; iterations += 1) {
    const currentId = queue.shift() as string
    const current = result.find((item) => item.i === currentId)
    if (!current) continue

    for (const other of result) {
      if (other.i === currentId) continue
      if (anchorSet.has(other.i)) continue
      if (!doItemsOverlap(current, other)) continue

      const requiredY = current.y + current.h
      if (other.y < requiredY) {
        other.y = requiredY
        queue.push(other.i)
      }
    }
  }

  return result
}

function resolveFreeDrop(layout: Layout[], droppedItem: Layout): Layout[] {
  const placedLayout = applyDroppedItem(layout, droppedItem)
  return pushCollidingNeighborsDown(placedLayout, [droppedItem.i])
}

function resolveSwapPlacement(layout: Layout[], anchorIds: string[]): Layout[] {
  return pushCollidingNeighborsDown(layout, anchorIds)
}

interface DashboardGridProps {
  workspaceId: string
  dashboardId: string
  dashboardVersion?: number
  datasetId: string
  tiles: HydratedLayoutItem[]
  filterScopes: Record<string, TileFilterPillState | null>
  loadingTileIds?: ReadonlySet<string>
  emptyStateReasons?: Record<string, string | null>
  /** Per tile: the window on screen is the tile's saved one, not the one the
   * control bar is promising, because the filtered view could not be fetched. */
  savedResultNotes?: Record<string, string | null>
  /** Per tile: a report view's Reading and the window it was written for. */
  readings?: Record<string, ReadingView | null>
  /** Rewrite a report view's Reading for the selection on screen. Provided only
   * for editors of the draft report. */
  onUpdateReading?: (tileId: string) => Promise<void>
  /** Per tile: the breakdown column selected in the header (session state). */
  breakdownSelections?: Record<string, string>
  /** A tile's breakdown dropdown changed. Readers and editors alike. */
  onBreakdownChange?: (tileId: string, column: string) => void
  isEditing: boolean
  canNavigateToPin?: boolean
  onLayoutChange: (layout: Layout[]) => void
  onSwapTile: (pinId: string, spec: Record<string, unknown>) => void
  onRemoveTile: (pinId: string) => void
  /** Rename a tile's headline (ADR 0010). Provided only for editors. */
  onRenameTile?: (pinId: string, title: string) => void | Promise<void>
  /** Reorder a table tile's columns. Provided only in edit mode. */
  onReorderColumns?: (pinId: string, orderedKeys: string[]) => void
  /** Selected-tile context for the AI panel (PRD stories 9-12): provided
   * only while the panel is open. Clicking a tile selects it. */
  selectedTileId?: string | null
  onSelectTile?: (tileId: string) => void
  /** Tile-menu AI actions, keyed by tile id at the page level. */
  onTileAskAboutTile?: (tileId: string) => void
  tileMenuVariant?: 'dashboard' | 'canvas'
  showTileMenu?: boolean
  menuCanMutate?: boolean
  onTileRefresh?: (tileId: string) => void
  onTileSelectWidget?: (tileId: string, widget: string) => Promise<void>
}

export function DashboardGrid({
  workspaceId,
  dashboardId,
  dashboardVersion,
  datasetId,
  tiles,
  filterScopes,
  loadingTileIds,
  emptyStateReasons = {},
  savedResultNotes = {},
  readings = {},
  onUpdateReading,
  breakdownSelections = {},
  onBreakdownChange,
  isEditing,
  canNavigateToPin = true,
  onLayoutChange,
  onSwapTile,
  onRemoveTile,
  onRenameTile,
  onReorderColumns,
  selectedTileId = null,
  onSelectTile,
  onTileAskAboutTile,
  tileMenuVariant = 'dashboard',
  showTileMenu,
  menuCanMutate = true,
  onTileRefresh,
  onTileSelectWidget,
}: DashboardGridProps) {
  const [dragLayout, setDragLayout] = useState<Layout[] | null>(null)
  const dragOriginLayoutRef = useRef<Layout[] | null>(null)
  const liveDragLayoutRef = useRef<Layout[] | null>(null)

  const [dragState, setDragState] = useState<DragState>({
    activeX: 0,
    activeY: 0,
    isActive: false,
    hoveredSwapTileId: null,
    mode: null,
  })

  const tilesById = new Map(tiles.map((tile) => [tile.i, tile]))
  const realLayout = (dragLayout || tiles).map((t) => {
    const originalTile = tilesById.get(t.i)
    const spec = originalTile?.widget_spec
    const widgetType = widgetTypeFromSpec(spec)
    const min = getWidgetMinSize(widgetType)
    const isDecoration = originalTile?.item_type === 'decoration'
    return {
      i: t.i,
      x: t.x,
      y: t.y,
      w: t.w,
      h: t.h,
      minW: min.minW,
      minH: min.minH,
      maxW: isDecoration ? 12 : undefined,
      maxH: isDecoration ? 2 : undefined,
      isDraggable: isEditing,
      isResizable: isEditing && !isDecoration,
    }
  })

  // Supply every breakpoint explicitly so RGL never compacts a saved KPI row.
  const layouts = layoutsForAllBreakpoints(realLayout, isEditing, (tile) => {
    const spec = tilesById.get(tile.i)?.widget_spec
    // A compact desktop KPI needs room for a wrapped title and comparison
    // before the next rule. Only the stacked reader uses this height.
    if (widgetTypeFromSpec(spec) === 'single_number') {
      return Math.max(tile.h, defaultTileSize('single_number', spec).h)
    }
    return narrowReaderHeight(tile.h, spec)
  })

  function handleDragStart(layout: Layout[], newItem: Layout) {
    if (!isEditing) return
    const nextLayout = cloneLayoutItems(layout)
    dragOriginLayoutRef.current = nextLayout
    liveDragLayoutRef.current = nextLayout
    setDragLayout(nextLayout)
    setDragState({
      activeX: newItem.x,
      activeY: newItem.y,
      isActive: true,
      hoveredSwapTileId: null,
      mode: 'drag',
    })
  }

  function handleDrag(layout: Layout[], newItem: Layout) {
    if (!isEditing) return

    const currentL = dragLayout ?? cloneLayoutItems(layout)
    const originLayout = dragOriginLayoutRef.current ?? currentL
    const targetTile = findTileUnderCenter(originLayout, newItem)


    const nextLayout = currentL.map((item) => {
      if (item.i === newItem.i) {
        return {
          ...item,
          x: newItem.x,
          y: newItem.y,
        }
      }
      return item
    })
    setDragLayout(nextLayout)
    liveDragLayoutRef.current = nextLayout

    setDragState((prev) => ({
      activeX: newItem.x,
      activeY: newItem.y,
      isActive: prev.isActive,
      hoveredSwapTileId: targetTile?.i ?? null,
      mode: prev.mode,
    }))
  }

  function handleDragStop(layout: Layout[], newItem: Layout) {
    if (!isEditing) return

    const droppedItem = newItem
    const currentLayout = applyDroppedItem(
      cloneLayoutItems(liveDragLayoutRef.current ?? dragLayout ?? layout),
      droppedItem,
    )
    const originLayout = dragOriginLayoutRef.current
    const targetTile = originLayout ? findSwapTarget(originLayout, droppedItem) : undefined
    const finalLayout =
      targetTile && originLayout
        ? resolveSwapPlacement(
            swapTilePositions(currentLayout, originLayout, droppedItem.i, targetTile.i),
            [droppedItem.i, targetTile.i],
          )
        : resolveFreeDrop(currentLayout, droppedItem)

    onLayoutChange(finalLayout)

    dragOriginLayoutRef.current = null
    liveDragLayoutRef.current = null
    setDragLayout(null)
    setDragState({
      activeX: 0,
      activeY: 0,
      isActive: false,
      hoveredSwapTileId: null,
      mode: null,
    })
  }

  function handleResizeStart(layout: Layout[], newItem: Layout) {
    if (!isEditing) return
    dragOriginLayoutRef.current = null
    liveDragLayoutRef.current = null
    setDragLayout(cloneLayoutItems(layout))
    setDragState({
      activeX: newItem.x,
      activeY: newItem.y,
      isActive: true,
      hoveredSwapTileId: null,
      mode: 'resize',
    })
  }

  function handleResize(layout: Layout[], newItem: Layout) {
    if (!isEditing) return
    const nextLayout = cloneLayoutItems(layout)
    setDragLayout(nextLayout)
    liveDragLayoutRef.current = nextLayout
    setDragState((prev) => ({
      activeX: newItem.x,
      activeY: newItem.y,
      isActive: prev.isActive,
      hoveredSwapTileId: null,
      mode: prev.mode,
    }))
  }

  function handleResizeStop(layout: Layout[]) {
    if (!isEditing) return
    onLayoutChange(cloneLayoutItems(layout))
    dragOriginLayoutRef.current = null
    liveDragLayoutRef.current = null
    setDragLayout(null)
    setDragState({
      activeX: 0,
      activeY: 0,
      isActive: false,
      hoveredSwapTileId: null,
      mode: null,
    })
  }

  const visibleDragState = isEditing
    ? dragState
    : {
        activeX: 0,
        activeY: 0,
        isActive: false,
        hoveredSwapTileId: null,
        mode: null,
      }

  return (
    <section
      aria-label="Dashboard grid"
      className="dashboard-grid"
      data-testid="dashboard-grid"
      data-arranging={isEditing ? 'true' : 'false'}
      data-grid-cols={GRID_COLUMNS}
      data-grid-breakpoint-cols={JSON.stringify(GRID_COLS_BY_BREAKPOINT)}
      style={{
        // No wrapping card — tiles sit directly on the parchment canvas so the
        // page reads as one calm surface, not a card-in-a-card.
        paddingBottom: isEditing ? 100 : 0,
        minHeight: 280,
        position: 'relative',
      }}
    >
      {isEditing && (
        <div
          className={visibleDragState.isActive ? 'reports-canvas__lattice is-active' : 'reports-canvas__lattice'}
          data-testid="dashboard-grid-lattice"
          aria-hidden="true"
          style={{
            position: 'absolute',
            top: 0,
            left: 0,
            right: 0,
            bottom: 0,
            pointerEvents: 'none',
            zIndex: 0,
          }}
        />
      )}

      {isEditing && <DashboardDragGuides {...visibleDragState} />}

      <ResponsiveGridLayout
        className="layout dashboard-grid-layout"
        layouts={layouts}
        breakpoints={GRID_BREAKPOINTS}
        cols={GRID_COLS_BY_BREAKPOINT}
        compactType={null}
        preventCollision={false}
        allowOverlap={isEditing}
        rowHeight={GRID_ROW_HEIGHT}
        margin={GRID_MARGIN}
        containerPadding={GRID_PADDING}
        isDraggable={isEditing}
        isResizable={isEditing}
        draggableCancel=".dashboard-tile-content, .dashboard-tile-menu-button, .dashboard-tile-info, .dashboard-tile-title, .dashboard-tile-breakdown"
        onDragStart={(layout, _oldItem, newItem) => handleDragStart(layout, newItem)}
        onDrag={(layout, _oldItem, newItem) => handleDrag(layout, newItem)}
        onDragStop={(layout, _oldItem, newItem) => handleDragStop(layout, newItem)}
        onResizeStart={(layout, _oldItem, newItem) => handleResizeStart(layout, newItem)}
        onResize={(layout, _oldItem, newItem) => handleResize(layout, newItem)}
        onResizeStop={(layout) => handleResizeStop(layout)}
      >
        {tiles.map((tile) => (
          <div key={tile.i} data-grid-item-id={tile.i}>
            <DashboardTile
              workspaceId={workspaceId}
              dashboardId={dashboardId}
              dashboardVersion={dashboardVersion ?? 0}
              tile={tile}
              datasetId={datasetId}
              isEditing={isEditing}
              canNavigateToPin={canNavigateToPin}
              isHoveredForSwap={dragState.hoveredSwapTileId === tile.i}
              filterScope={filterScopes[tile.i] ?? null}
              loadingSelection={loadingTileIds?.has(tile.i)}
              emptyStateReason={emptyStateReasons[tile.i] ?? null}
              savedResultNote={savedResultNotes[tile.i] ?? null}
              reading={readings[tile.i] ?? null}
              onUpdateReading={onUpdateReading}
              breakdownSelected={breakdownSelections[tile.i] ?? null}
              onBreakdownChange={onBreakdownChange}
              onSwap={(spec) => onSwapTile(tile.i, spec)}
              onRemove={() => onRemoveTile(tile.i)}
              onRename={
                onRenameTile
                  ? (title) => onRenameTile(tile.i, title)
                  : undefined
              }
              onReorderColumns={
                onReorderColumns
                  ? (keys) => onReorderColumns(tile.i, keys)
                  : undefined
              }
              onSelect={onSelectTile ? () => onSelectTile(tile.i) : undefined}
              isSelected={selectedTileId === tile.i}
              onAskAboutTile={
                onTileAskAboutTile ? () => onTileAskAboutTile(tile.i) : undefined
              }
              tileMenuVariant={tileMenuVariant}
              showTileMenu={showTileMenu}
              menuCanMutate={menuCanMutate}
              onRefreshTile={
                onTileRefresh ? () => onTileRefresh(tile.i) : undefined
              }
              onSelectWidget={
                onTileSelectWidget
                  ? (widget) => onTileSelectWidget(tile.i, widget)
                  : undefined
              }
            />
          </div>
        ))}
      </ResponsiveGridLayout>

    </section>
  )
}
