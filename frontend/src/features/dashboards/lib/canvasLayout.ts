/**
 * Visual-bar helpers for the dashboard canvas.
 *
 * The planner emits 12-col slots. react-grid-layout's Responsive path
 * `findOrGenerateResponsiveLayout` runs `compact(correctBounds(layout, cols))`
 * when a breakpoint layout is missing. A 6-col `sm` breakpoint therefore
 * restacks a valid KPI row (x=0/4/8, y=0) into a stagger — even with
 * `compactType={null}` — because generation does not pass `allowOverlap`.
 *
 * These helpers are the unit form of that visual bar: a staggered
 * screenshot must fail, even if persisted x/y/w/h still add to 12.
 */

export interface CanvasSlot {
  i?: string
  x: number
  y: number
  w: number
  h: number
  static?: boolean
}

function overlaps(left: CanvasSlot, right: CanvasSlot): boolean {
  return (
    left.x < right.x + right.w &&
    left.x + left.w > right.x &&
    left.y < right.y + right.h &&
    left.y + left.h > right.y
  )
}

/** True when every item shares one top edge (the visual-bar KPI row). */
export function itemsShareTopEdge(items: CanvasSlot[]): boolean {
  if (items.length === 0) return true
  const y = items[0].y
  return items.every((item) => item.y === y)
}

/** True when persist x/w still add to 12 but a hole sits between cards. */
export function itemsHaveHorizontalGap(items: CanvasSlot[]): boolean {
  if (items.length < 2) return false
  const sorted = [...items].sort((a, b) => a.x - b.x)
  for (let i = 1; i < sorted.length; i += 1) {
    if (sorted[i].x > sorted[i - 1].x + sorted[i - 1].w) return true
  }
  return false
}

/**
 * Mirror of RGL `correctBounds` + collision push used when generating a
 * missing breakpoint layout (`compactType=null`, `allowOverlap` omitted).
 */
export function generateBreakpointLayout(
  layout: CanvasSlot[],
  cols: number,
): CanvasSlot[] {
  const next = layout.map((item) => ({ ...item }))
  const statics: CanvasSlot[] = []
  for (const item of next) {
    if (item.x + item.w > cols) item.x = cols - item.w
    if (item.x < 0) {
      item.x = 0
      item.w = cols
    }
    if (item.static) {
      while (statics.some((other) => overlaps(other, item))) {
        item.y += 1
      }
      statics.push(item)
    }
  }

  const placed: CanvasSlot[] = [...statics]
  const movable = next
    .filter((item) => !item.static)
    .sort((a, b) => a.y - b.y || a.x - b.x)
  for (const item of movable) {
    let hit = placed.find((other) => overlaps(other, item))
    while (hit) {
      item.y = hit.y + hit.h
      hit = placed.find((other) => overlaps(other, item))
    }
    placed.push(item)
  }
  return next
}

export const GRID_COLUMNS = 12
export const GRID_BREAKPOINTS = {
  lg: 1200,
  md: 996,
  sm: 768,
  xs: 560,
  xxs: 0,
} as const
export const GRID_COLS_BY_BREAKPOINT = {
  lg: GRID_COLUMNS,
  md: GRID_COLUMNS,
  sm: GRID_COLUMNS,
  xs: GRID_COLUMNS,
  xxs: GRID_COLUMNS,
} as const

/** Only the narrow reader stacks. Drag and resize always work against the
 * original coordinates, so a phone layout can never become the saved one. */
export function layoutsForAllBreakpoints<T extends CanvasSlot>(
  items: T[],
  arranging = false,
  readerHeight: (item: T) => number = (item) => item.h,
) {
  let y = 0
  const narrow = arranging ? items : [...items]
    .sort((a, b) => a.y - b.y || a.x - b.x)
    .map((tile) => {
      const stacked = { ...tile, x: 0, y, w: GRID_COLUMNS, h: readerHeight(tile) }
      y += stacked.h
      return stacked
    })
  return { lg: items, md: items, sm: items, xs: items, xxs: narrow }
}
