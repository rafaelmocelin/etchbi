import { describe, expect, it } from 'vitest'

import {
  generateBreakpointLayout,
  itemsHaveHorizontalGap,
  itemsShareTopEdge,
  layoutsForAllBreakpoints,
  GRID_COLS_BY_BREAKPOINT,
  GRID_COLUMNS,
} from './canvasLayout'

/** Persist after the live 5-tile build (dashboard 54fdc313-…). */
const PERSISTED_PAGE = [
  { i: 'clicks', x: 0, y: 0, w: 4, h: 7 },
  { i: 'signups', x: 4, y: 0, w: 4, h: 7 },
  { i: 'ftds', x: 8, y: 0, w: 4, h: 7 },
  { i: 'trend', x: 0, y: 7, w: 6, h: 18 },
  { i: 'operators', x: 6, y: 7, w: 6, h: 18 },
]

const KPI_ROW = PERSISTED_PAGE.slice(0, 3)

describe('visual bar — shared top edge', () => {
  it('accepts the persisted 12-col KPI row', () => {
    expect(itemsShareTopEdge(KPI_ROW)).toBe(true)
    expect(KPI_ROW.reduce((sum, item) => sum + item.w, 0)).toBe(12)
  })

  it('fails a staggered screenshot even when x/w still add to 12', () => {
    const staggered = [
      { i: 'ftds', x: 8, y: 0, w: 4, h: 7 },
      { i: 'clicks', x: 0, y: 7, w: 4, h: 7 },
      { i: 'signups', x: 4, y: 7, w: 4, h: 7 },
    ]
    expect(staggered.reduce((sum, item) => sum + item.w, 0)).toBe(12)
    expect(itemsShareTopEdge(staggered)).toBe(false)
  })
})

describe('RGL breakpoint generation vs the visual bar', () => {
  it('a 6-col generate restacks the persisted KPI row (the live fail)', () => {
    const projected = generateBreakpointLayout(KPI_ROW, 6)
    expect(itemsShareTopEdge(projected)).toBe(false)
  })

  it('a 12-col generate keeps the KPI row on one top edge', () => {
    const projected = generateBreakpointLayout(KPI_ROW, 12)
    expect(itemsShareTopEdge(projected)).toBe(true)
    expect(projected.map((item) => [item.x, item.y, item.w])).toEqual([
      [0, 0, 4],
      [4, 0, 4],
      [8, 0, 4],
    ])
  })

  it('static ghosts on 6 cols are dumped off the designed row', () => {
    const ghosts = KPI_ROW.map((item) => ({ ...item, static: true }))
    const projected = generateBreakpointLayout(ghosts, 6)
    expect(itemsShareTopEdge(projected)).toBe(false)
  })

  it('static ghosts on 12 cols match the finished KPI row', () => {
    const ghosts = KPI_ROW.map((item) => ({ ...item, static: true }))
    const projected = generateBreakpointLayout(ghosts, 12)
    expect(itemsShareTopEdge(projected)).toBe(true)
    expect(projected.map((item) => [item.x, item.y, item.w])).toEqual(
      KPI_ROW.map((item) => [item.x, item.y, item.w]),
    )
  })
})

describe('canvas breakpoint contract', () => {
  it('keeps 12 columns at every breakpoint so RGL cannot 6-col compact', () => {
    expect(GRID_COLUMNS).toBe(12)
    expect(GRID_COLS_BY_BREAKPOINT).toEqual({ lg: 12, md: 12, sm: 12, xs: 12, xxs: 12 })
  })

  it('stacks a narrow reader in row and column order without changing the saved layout', () => {
    const tiles = [
      { i: 'right', x: 6, y: 2, w: 6, h: 8 },
      { i: 'below', x: 0, y: 11, w: 12, h: 4 },
      { i: 'heading', x: 0, y: 0, w: 12, h: 2 },
      { i: 'left', x: 0, y: 2, w: 6, h: 9 },
    ]
    const saved = tiles.map((tile) => ({ ...tile }))
    const reader = layoutsForAllBreakpoints(tiles, false)
    expect(reader.xxs).toEqual([
      { i: 'heading', x: 0, y: 0, w: 12, h: 2 },
      { i: 'left', x: 0, y: 2, w: 12, h: 9 },
      { i: 'right', x: 0, y: 11, w: 12, h: 8 },
      { i: 'below', x: 0, y: 19, w: 12, h: 4 },
    ])
    expect(tiles).toEqual(saved)
    expect(reader.xs).toEqual(saved)
    expect(reader.lg).toEqual(saved)
    expect(layoutsForAllBreakpoints(tiles, true).xxs).toEqual(saved)
    const taller = layoutsForAllBreakpoints(tiles, false, (tile) => tile.i === 'left' ? 14 : tile.h)
    expect(taller.xxs.map((tile) => tile.y)).toEqual([0, 2, 16, 24])
    expect(taller.lg).toEqual(saved)
  })

  it('publishes the same layout to lg/md/sm so generate never runs', () => {
    const layouts = layoutsForAllBreakpoints(PERSISTED_PAGE)
    expect(layouts.sm).toEqual(layouts.lg)
    expect(layouts.md).toEqual(layouts.lg)
    expect(itemsShareTopEdge(layouts.sm.slice(0, 3))).toBe(true)
  })
})


describe('visual bar — gapped 2-of-3 KPI strip (r3 fail)', () => {
  it('fails a hole at leftover x=4 even when the two cards share y', () => {
    const gapped = [
      { i: 'clicks', x: 0, y: 0, w: 4, h: 7 },
      { i: 'ftds', x: 8, y: 0, w: 4, h: 7 },
    ]
    expect(itemsShareTopEdge(gapped)).toBe(true)
    expect(gapped.reduce((sum, item) => sum + item.w, 0) + 4).toBe(12)
    expect(itemsHaveHorizontalGap(gapped)).toBe(true)
  })

  it('accepts the compacted survivors on one top edge with no hole', () => {
    const compacted = [
      { i: 'clicks', x: 0, y: 0, w: 4, h: 7 },
      { i: 'ftds', x: 4, y: 0, w: 4, h: 7 },
    ]
    expect(itemsShareTopEdge(compacted)).toBe(true)
    expect(itemsHaveHorizontalGap(compacted)).toBe(false)
  })
})

