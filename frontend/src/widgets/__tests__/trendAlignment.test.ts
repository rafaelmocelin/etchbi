import { describe, expect, it } from 'vitest'

import {
  alignTrend,
  isDisjoint,
  overlappingRows,
  ownDateFor,
  type TrendPoint,
} from '@/widgets/trendAlignment'

function points(entries: [string, number | null][]): TrendPoint[] {
  return entries.map(([x, y]) => ({ x, y }))
}

// Three weeks of this period against four of the last; the columns share the
// axis of rows and each is empty on the other's weeks.
const CURRENT = points([
  ['2026-06-29', null],
  ['2026-07-06', null],
  ['2026-07-13', null],
  ['2026-07-20', null],
  ['2026-07-27', 7],
  ['2026-08-03', 8],
  ['2026-08-10', 9],
])
const PREVIOUS = points([
  ['2026-06-29', 1],
  ['2026-07-06', 2],
  ['2026-07-13', 3],
  ['2026-07-20', 4],
  ['2026-07-27', null],
  ['2026-08-03', null],
  ['2026-08-10', null],
])

describe('alignTrend', () => {
  it('lines up two disjoint periods by position, each with its own dates', () => {
    const aligned = alignTrend([{ points: CURRENT }, { points: PREVIOUS }])

    expect(aligned.mode).toBe('positional')
    expect(aligned.connectNulls).toBe(false)
    // The axis is the one with the most points: the previous period (4 weeks).
    expect(aligned.axis).toEqual(['2026-06-29', '2026-07-06', '2026-07-13', '2026-07-20'])
    expect(aligned.values[0]).toEqual([7, 8, 9, null])
    expect(aligned.values[1]).toEqual([1, 2, 3, 4])
    expect(aligned.own[0]).toEqual(['2026-07-27', '2026-08-03', '2026-08-10', null])
  })

  it('takes the axis from the first series when two have equally many points', () => {
    const a = points([['a1', 1], ['a2', 2], ['a3', null], ['a4', null]])
    const b = points([['a1', null], ['a2', null], ['a3', 3], ['a4', 4]])

    const aligned = alignTrend([{ points: a }, { points: b }])

    expect(aligned.mode).toBe('positional')
    expect(aligned.axis).toEqual(['a1', 'a2'])
    expect(aligned.own[1]).toEqual(['a3', 'a4'])
  })

  it('still counts one shared week as disjoint', () => {
    const current = points([['w1', null], ['w2', null], ['w3', 5], ['w4', 6]])
    const previous = points([['w1', 1], ['w2', 2], ['w3', 3], ['w4', null]])

    expect(overlappingRows([{ points: current }, { points: previous }])).toBe(1)
    expect(isDisjoint([{ points: current }, { points: previous }])).toBe(true)

    const aligned = alignTrend([{ points: current }, { points: previous }])
    expect(aligned.values[0]).toEqual([5, 6, null])
    expect(aligned.values[1]).toEqual([1, 2, 3])
  })

  it('keeps row alignment and draws across a gap when the series overlap', () => {
    const a = points([['w1', 1], ['w2', 2], ['w3', 3], ['w4', 4]])
    const b = points([['w1', 10], ['w2', null], ['w3', 30], ['w4', 40]])

    const aligned = alignTrend([{ points: a }, { points: b }])

    expect(aligned.mode).toBe('rows')
    expect(aligned.connectNulls).toBe(true)
    expect(aligned.axis).toEqual(['w1', 'w2', 'w3', 'w4'])
    expect(aligned.values[1]).toEqual([10, null, 30, 40])
    expect(aligned.own[1]).toEqual(['w1', null, 'w3', 'w4'])
  })

  it('leaves a single series exactly as it is', () => {
    const only = points([['w1', 1], ['w2', 2], ['w3', 3]])

    const aligned = alignTrend([{ points: only }])

    expect(aligned.mode).toBe('rows')
    expect(aligned.connectNulls).toBe(false)
    expect(aligned.axis).toEqual(['w1', 'w2', 'w3'])
    expect(aligned.values).toEqual([[1, 2, 3]])
  })

  it('treats three series as disjoint only when no two share a row', () => {
    const a = points([['w1', 1], ['w2', null], ['w3', null]])
    const b = points([['w1', null], ['w2', 2], ['w3', null]])
    const c = points([['w1', null], ['w2', null], ['w3', 3]])

    expect(isDisjoint([{ points: a }, { points: b }, { points: c }])).toBe(true)
    const twice = points([['w1', 1], ['w2', 2], ['w3', null]])
    expect(isDisjoint([{ points: twice }, { points: twice }, { points: c }])).toBe(false)
  })
})

describe('ownDateFor', () => {
  it("is each aligned series' own date where it differs from the axis label", () => {
    const aligned = alignTrend([{ points: CURRENT }, { points: PREVIOUS }])

    expect(ownDateFor(aligned, 0, 0)).toBe('2026-07-27')
    // The series that supplies the axis is already on its own dates.
    expect(ownDateFor(aligned, 1, 0)).toBeNull()
    // No value on that row, nothing to date.
    expect(ownDateFor(aligned, 0, 3)).toBeNull()
  })

  it('is never needed when rows share an axis', () => {
    const a = points([['w1', 1], ['w2', 2]])
    const b = points([['w1', 3], ['w2', null]])

    expect(ownDateFor(alignTrend([{ points: a }, { points: b }]), 1, 0)).toBeNull()
  })
})
