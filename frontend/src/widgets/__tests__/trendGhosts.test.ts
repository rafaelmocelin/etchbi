import { describe, expect, it } from 'vitest'

import { normalizeGhosts } from '@/widgets/trendGhosts'

const SERIES = [{ peak: 3410 }, { peak: 14 }]

describe('normalizeGhosts', () => {
  it("draws the spec's own authored baseline in the neutral tone, against the first series' peak", () => {
    const ghosts = normalizeGhosts({
      series: SERIES,
      authoredPoints: [{ x: 'Apr 1', y: 42 }],
      label: 'Last year',
    })

    expect(ghosts).toEqual([
      {
        color: 'var(--series-comparison)',
        key: 'comparison_0',
        name: 'Last year',
        peak: 3410,
        points: [{ x: 'Apr 1', y: 42 }],
      },
    ])
  })

  it('draws nothing when there is no baseline at all', () => {
    expect(normalizeGhosts({ series: SERIES, authoredPoints: [], label: null })).toEqual([])
  })
})
