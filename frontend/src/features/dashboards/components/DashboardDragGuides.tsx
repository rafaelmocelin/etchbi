const GRID_COLUMNS = 12
const GRID_ROW_HEIGHT = 24
const GRID_MARGIN_Y = 8
const GRID_PADDING = 16

interface DashboardDragGuidesProps {
  activeX: number
  activeY: number
  isActive: boolean
}

export function DashboardDragGuides({
  activeX,
  activeY,
  isActive,
}: DashboardDragGuidesProps) {
  if (!isActive) return null

  return (
    <>
      <div
        className="reports-canvas__drag-guide reports-canvas__drag-guide--column"
        aria-hidden="true"
        data-testid="dashboard-drag-guide-column"
        style={{
          position: 'absolute',
          top: GRID_PADDING,
          bottom: GRID_PADDING,
          left: `calc(${GRID_PADDING}px + ((100% - ${GRID_PADDING * 2}px) / ${GRID_COLUMNS}) * ${activeX})`,
          width: 1,
          pointerEvents: 'none',
          zIndex: 1,
        }}
      />
      <div
        className="reports-canvas__drag-guide reports-canvas__drag-guide--row"
        aria-hidden="true"
        data-testid="dashboard-drag-guide-row"
        style={{
          position: 'absolute',
          top: GRID_PADDING + activeY * (GRID_ROW_HEIGHT + GRID_MARGIN_Y),
          left: GRID_PADDING,
          right: GRID_PADDING,
          height: 1,
          pointerEvents: 'none',
          zIndex: 1,
        }}
      />
    </>
  )
}
