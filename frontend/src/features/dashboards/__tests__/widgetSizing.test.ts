import { getWidgetMinSize, defaultTileSize, narrowReaderHeight } from '../lib/widgetSizing'

describe('widgetSizing', () => {
  it('allows a stack to grow for ranked rows and a note, preserving taller tiles', () => {
    const bars = { widget: 'ranked_breakdown', items: [1, 2, 3, 4, 5] }
    expect(narrowReaderHeight(10, bars)).toBe(14)
    expect(narrowReaderHeight(10, { ...bars, note: 'Excludes manual orders.' })).toBe(16)
    expect(narrowReaderHeight(10, { ...bars, comparison: { name: 'Last month' } })).toBe(15)
    expect(narrowReaderHeight(20, bars)).toBe(20)
    expect(narrowReaderHeight(2, { widget: 'section_heading' })).toBe(2)
  })

  it('fits short source lists on a phone and keeps saved or annotated heights', () => {
    const bars = { widget: 'ranked_breakdown', source_values: true, items: [1, 2, 3] }
    const table = { widget: 'tabular', source_values: true, rows: [{}, {}, {}] }
    expect(narrowReaderHeight(7, bars)).toBe(7)
    expect(narrowReaderHeight(8, table)).toBe(9)
    expect(narrowReaderHeight(14, table)).toBe(14)
    expect(narrowReaderHeight(10, bars)).toBe(10)
    expect(narrowReaderHeight(7, { ...bars, note: 'Today only.' })).toBe(12)
    expect(narrowReaderHeight(7, { ...bars, items: [1, 2, 3, 4, 5] })).toBe(14)
    expect(narrowReaderHeight(8, { ...table, source_values: false })).toBe(8)
  })

  describe('getWidgetMinSize', () => {
    it('returns the updated minimum dimensions for each widget type', () => {
      expect(getWidgetMinSize('section_heading')).toEqual({ minW: 12, minH: 2 })
      expect(getWidgetMinSize('single_number')).toEqual({ minW: 2, minH: 5 })
      expect(getWidgetMinSize('prose')).toEqual({ minW: 3, minH: 4 })
      expect(getWidgetMinSize('time_trend')).toEqual({ minW: 4, minH: 8 })
      expect(getWidgetMinSize('ranked_breakdown')).toEqual({ minW: 3, minH: 6 })
      expect(getWidgetMinSize('tabular')).toEqual({ minW: 5, minH: 8 })
    })

    it('returns standard defaults for unknown widget types', () => {
      expect(getWidgetMinSize('unknown')).toEqual({ minW: 3, minH: 3 })
    })
  })

  describe('defaultTileSize', () => {
    it('returns the updated default dimensions for each widget type', () => {
      expect(defaultTileSize('section_heading')).toEqual({ w: 12, h: 2 })
      expect(defaultTileSize('single_number')).toEqual({ w: 3, h: 7 })
      expect(defaultTileSize('prose')).toEqual({ w: 6, h: 7 })
      expect(defaultTileSize('time_trend')).toEqual({ w: 8, h: 12 })
      expect(defaultTileSize('ranked_breakdown')).toEqual({ w: 6, h: 10 })
      expect(defaultTileSize('tabular')).toEqual({ w: 12, h: 14 })
    })

    it('returns standard defaults for unknown widget types', () => {
      expect(defaultTileSize('unknown')).toEqual({ w: 4, h: 4 })
    })

    describe('single_number spec', () => {
      it('always returns w: 3, h: 7 regardless of spec content', () => {
        const spec = {
          widget: 'single_number' as const,
          version: 1 as const,
          eyebrow: 'Sales',
          label: 'Total Revenue',
          value: '$1,000,000',
        }
        expect(defaultTileSize('single_number', spec)).toEqual({ w: 3, h: 7 })
        expect(defaultTileSize('single_number', null)).toEqual({ w: 3, h: 7 })
      })

      it('gives a strip of cards a full-width row tall enough for every card', () => {
        const strip = {
          widget: 'single_number' as const,
          version: 1 as const,
          eyebrow: 'Sales',
          label: 'Revenue',
          value: '$1,000,000',
          cards: [{ label: 'Orders', value: '12', value_key: 'orders' }],
        }
        expect(defaultTileSize('single_number', strip)).toEqual({ w: 12, h: 8 })
      })
    })

    describe('prose spec', () => {
      it('returns static fallback when spec is null or empty', () => {
        expect(defaultTileSize('prose', null)).toEqual({ w: 6, h: 7 })
        expect(defaultTileSize('prose', {})).toEqual({ w: 6, h: 7 })
      })

      it('computes height based on word count with clamp(5, ceil(words / 20), 14)', () => {
        const createProseSpec = (wordsCount: number) => ({
          widget: 'prose' as const,
          version: 1 as const,
          markdown: Array(wordsCount).fill('word').join(' '),
        })

        // 0 words -> ceil(0/20) = 0 -> clamped to min h=5
        expect(defaultTileSize('prose', createProseSpec(0))).toEqual({ w: 6, h: 5 })

        // 25 words -> ceil(25 / 20) = 2 -> clamped to min h=5
        expect(defaultTileSize('prose', createProseSpec(25))).toEqual({ w: 6, h: 5 })

        // 100 words -> ceil(100 / 20) = 5 -> h=5
        expect(defaultTileSize('prose', createProseSpec(100))).toEqual({ w: 6, h: 5 })

        // 101 words -> ceil(101 / 20) = 6 -> h=6
        expect(defaultTileSize('prose', createProseSpec(101))).toEqual({ w: 6, h: 6 })

        // 200 words -> ceil(200 / 20) = 10 -> h=10
        expect(defaultTileSize('prose', createProseSpec(200))).toEqual({ w: 6, h: 10 })

        // 280 words -> ceil(280 / 20) = 14 -> h=14
        expect(defaultTileSize('prose', createProseSpec(280))).toEqual({ w: 6, h: 14 })

        // 500 words -> ceil(500 / 20) = 25 -> capped to max h=14
        expect(defaultTileSize('prose', createProseSpec(500))).toEqual({ w: 6, h: 14 })
      })

      it('handles whitespace, tabs, and newlines in word count correctly', () => {
        const spec = {
          widget: 'prose' as const,
          version: 1 as const,
          markdown: '  word1\tword2\n\nword3   word4  ',
        }
        // 4 words -> ceil(4 / 20) = 1 -> clamped to min h=5
        expect(defaultTileSize('prose', spec)).toEqual({ w: 6, h: 5 })
      })
    })

    describe('time_trend spec', () => {
      it('returns static fallback when spec is null or empty', () => {
        expect(defaultTileSize('time_trend', null)).toEqual({ w: 8, h: 12 })
        expect(defaultTileSize('time_trend', {})).toEqual({ w: 8, h: 12 })
      })

      it('computes width based on points count with clamp(6, ceil(points * 0.5), 12), h always 12', () => {
        const createTimeTrendSpec = (pointsCount: number) => ({
          widget: 'time_trend' as const,
          version: 1 as const,
          eyebrow: 'Traffic',
          title: 'Hits',
          x_label: 'Date',
          y_label: 'Count',
          series: {
            name: 'visits',
            points: Array(pointsCount).fill(null).map((_, i) => ({ x: String(i), y: i })),
          },
        })

        // 0 points -> w = clamp(6, 0, 12) = 6
        expect(defaultTileSize('time_trend', createTimeTrendSpec(0))).toEqual({ w: 6, h: 12 })

        // 12 points -> ceil(12 * 0.5) = 6 -> w = 6
        expect(defaultTileSize('time_trend', createTimeTrendSpec(12))).toEqual({ w: 6, h: 12 })

        // 13 points -> ceil(13 * 0.5) = 7 -> w = 7
        expect(defaultTileSize('time_trend', createTimeTrendSpec(13))).toEqual({ w: 7, h: 12 })

        // 16 points -> ceil(16 * 0.5) = 8 -> w = 8
        expect(defaultTileSize('time_trend', createTimeTrendSpec(16))).toEqual({ w: 8, h: 12 })

        // 24 points -> ceil(24 * 0.5) = 12 -> w = 12
        expect(defaultTileSize('time_trend', createTimeTrendSpec(24))).toEqual({ w: 12, h: 12 })

        // 30 points -> ceil(30 * 0.5) = 15 -> capped to max w = 12
        expect(defaultTileSize('time_trend', createTimeTrendSpec(30))).toEqual({ w: 12, h: 12 })
      })

      it('uses the first series point count for multi-series trends', () => {
        expect(defaultTileSize('time_trend', {
          widget: 'time_trend' as const,
          version: 1 as const,
          eyebrow: 'Traffic',
          title: 'Funnel metrics',
          x_label: 'Date',
          y_label: 'Count',
          series: [
            {
              name: 'Clicks',
              points: Array(18).fill(null).map((_, i) => ({ x: String(i), y: i })),
            },
            {
              name: 'Signups',
              points: Array(18).fill(null).map((_, i) => ({ x: String(i), y: i })),
            },
          ],
        })).toEqual({ w: 9, h: 12 })
      })
    })

    describe('ranked_breakdown spec', () => {
      it('returns static fallback when spec is null or empty', () => {
        expect(defaultTileSize('ranked_breakdown', null)).toEqual({ w: 6, h: 10 })
        expect(defaultTileSize('ranked_breakdown', {})).toEqual({ w: 6, h: 10 })
      })

      it('computes height based on items count with clamp(7, 4 + bars*2, 18)', () => {
        const createRankedSpec = (barsCount: number) => ({
          widget: 'ranked_breakdown' as const,
          version: 1 as const,
          eyebrow: 'Demographics',
          title: 'Top Countries',
          x_label: 'Count',
          items: Array(barsCount).fill(null).map((_, i) => ({ label: `Country ${i}`, value: i })),
        })

        // 0 bars -> clamp(7, 4 + 0, 18) = 7
        expect(defaultTileSize('ranked_breakdown', createRankedSpec(0))).toEqual({ w: 6, h: 7 })

        // 2 bars -> clamp(7, 4 + 4, 18) = 8
        expect(defaultTileSize('ranked_breakdown', createRankedSpec(2))).toEqual({ w: 6, h: 8 })

        // 5 bars -> clamp(7, 4 + 10, 18) = 14
        expect(defaultTileSize('ranked_breakdown', createRankedSpec(5))).toEqual({ w: 6, h: 14 })

        // 11 bars -> clamp(7, 4 + 22, 18) = 18
        expect(defaultTileSize('ranked_breakdown', createRankedSpec(11))).toEqual({ w: 6, h: 18 })

        // 50 bars -> clamp(7, 104, 18) = 18
        expect(defaultTileSize('ranked_breakdown', createRankedSpec(50))).toEqual({ w: 6, h: 18 })
      })
    })

    describe('tabular spec', () => {
      it('returns static fallback when spec is null or empty', () => {
        expect(defaultTileSize('tabular', null)).toEqual({ w: 12, h: 14 })
        expect(defaultTileSize('tabular', {})).toEqual({ w: 12, h: 14 })
      })

      it('computes dimensions: w always 12, h = clamp(9, 4 + min(rows, 10), 18)', () => {
        const createTabularSpec = (colsCount: number, rowsCount: number) => ({
          widget: 'tabular' as const,
          version: 1 as const,
          eyebrow: 'Data',
          title: 'Records',
          columns: Array(colsCount).fill(null).map((_, i) => ({ key: `col${i}`, label: `Col ${i}`, type: 'string' as const })),
          rows: Array(rowsCount).fill(null).map((_, i) => ({ [`col0`]: `val ${i}` })),
        })

        // 0 cols, 0 rows -> w=12; h = clamp(9, 4+0, 18) = 9
        expect(defaultTileSize('tabular', createTabularSpec(0, 0))).toEqual({ w: 12, h: 9 })

        // 2 cols, 2 rows -> w=12; h = clamp(9, 4+2, 18) = 9
        expect(defaultTileSize('tabular', createTabularSpec(2, 2))).toEqual({ w: 12, h: 9 })

        // 4 cols, 5 rows -> w=12; h = clamp(9, 4+5, 18) = 9
        expect(defaultTileSize('tabular', createTabularSpec(4, 5))).toEqual({ w: 12, h: 9 })

        // 10 cols, 10 rows -> w=12; h = clamp(9, 4+10, 18) = 14
        expect(defaultTileSize('tabular', createTabularSpec(10, 10))).toEqual({ w: 12, h: 14 })

        // 20 cols, 11 rows -> w=12; h = clamp(9, 4+10, 18) = 14
        expect(defaultTileSize('tabular', createTabularSpec(20, 11))).toEqual({ w: 12, h: 14 })

        // 20 cols, 5000 rows -> w=12; h = clamp(9, 4+10, 18) = 14
        expect(defaultTileSize('tabular', createTabularSpec(20, 5000))).toEqual({ w: 12, h: 14 })
      })
    })
  })
})
