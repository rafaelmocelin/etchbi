import type { HydratedLayoutItem, PeriodWindow, TileDataResponse } from '../../api'
import {
  NOT_FILTERED_BY_PERIOD,
  canUpdateReading,
  formatPeriod,
  getControlPeriod,
  isReportView,
  needsPeriodRead,
  periodChip,
  reportCompares,
  periodMarker,
  periodNote,
  periodSpecToDateRange,
  periodTileQuery,
  readingView,
  reportWindow,
  summarizeWindow,
} from '../reportPeriod'

const AUG: PeriodWindow = {
  period_start: '2026-08-01',
  period_end: '2026-09-01',
  previous_start: '2026-07-01',
  previous_end: '2026-08-01',
}

const AUG_LABEL = { ...AUG, written_at: '2026-09-02T10:00:00+00:00', filters: [] }

function view(
  overrides: Partial<HydratedLayoutItem> = {},
): Pick<HydratedLayoutItem, 'i' | 'period_applies' | 'period_default' | 'reading_label'> {
  return {
    i: 'tile-1',
    period_applies: true,
    period_default: { kind: 'fixed', start: '2026-08-01', end: '2026-09-01' },
    reading_label: AUG_LABEL,
    ...overrides,
  }
}

const KEPT_ANSWER = {
  i: 'kept',
  period_applies: null,
  period_default: null,
  reading_label: null,
}

describe('needsPeriodRead', () => {
  const july = { kind: 'fixed', start: '2026-07-01', end: '2026-08-01' } as const
  const relative = { kind: 'preset', preset: 'last_month' } as const

  it('only asks for period-sensitive views whose stored dates cannot be reused', () => {
    expect(needsPeriodRead(view(), null)).toBe(false)
    expect(needsPeriodRead(view(), view().period_default ?? null)).toBe(false)
    expect(needsPeriodRead(view(), july)).toBe(true)
    expect(needsPeriodRead(view(), { ...july, start: '2026-07-02' })).toBe(true)
    expect(needsPeriodRead(view({ period_applies: false }), july)).toBe(false)
    expect(needsPeriodRead(KEPT_ANSWER, july)).toBe(false)
  })

  it('resolves relative dates again even when both presets have the same name', () => {
    expect(needsPeriodRead(view(), relative)).toBe(true)
    expect(needsPeriodRead(view({ period_default: relative }), relative)).toBe(true)
    expect(needsPeriodRead(view({ period_default: relative }), null)).toBe(true)
    expect(needsPeriodRead(view({ period_default: relative }), july)).toBe(true)
    expect(needsPeriodRead(view({ period_applies: false }), relative)).toBe(false)
  })
})

describe('formatPeriod', () => {
  it('reads whole calendar months as months', () => {
    expect(formatPeriod('2026-08-01', '2026-09-01')).toBe('Aug 2026')
    expect(formatPeriod('2026-07-01', '2026-08-01')).toBe('Jul 2026')
    expect(formatPeriod('2025-12-01', '2026-01-01')).toBe('Dec 2025')
  })

  it('reads several months as a span, naming the year once when it is shared', () => {
    expect(formatPeriod('2026-06-01', '2026-09-01')).toBe('Jun – Aug 2026')
    expect(formatPeriod('2026-05-01', '2026-08-01')).toBe('May – Jul 2026')
    expect(formatPeriod('2025-11-01', '2026-02-01')).toBe('Nov 2025 – Jan 2026')
  })

  it('reads a calendar quarter and a calendar year by name', () => {
    expect(formatPeriod('2026-07-01', '2026-10-01')).toBe('Q3 2026')
    expect(formatPeriod('2026-01-01', '2026-04-01')).toBe('Q1 2026')
    expect(formatPeriod('2026-01-01', '2027-01-01')).toBe('2026')
  })

  it('reads anything else as days, with an exclusive end shown as its last day', () => {
    expect(formatPeriod('2026-08-01', '2026-08-16')).toBe('1–15 Aug 2026')
    expect(formatPeriod('2026-07-28', '2026-08-04')).toBe('28 Jul – 3 Aug 2026')
    expect(formatPeriod('2025-12-28', '2026-01-04')).toBe('28 Dec 2025 – 3 Jan 2026')
    expect(formatPeriod('2026-08-15', '2026-08-16')).toBe('15 Aug 2026')
  })

  it('does not draw a negative range from an end at or before the start', () => {
    expect(formatPeriod('2026-08-15', '2026-08-15')).toBe('15 Aug 2026')
  })

  it('shows a date it cannot read as given', () => {
    expect(formatPeriod('soon', '2026-09-01')).toBe('soon – 2026-09-01')
  })
})

describe('summarizeWindow', () => {
  it('names the selected period and the one before it', () => {
    expect(summarizeWindow(AUG)).toEqual({
      period: 'Aug 2026',
      previous: 'Jul 2026',
      comparison: 'Aug 2026 vs Jul 2026',
    })
  })
})

describe('periodSpecToDateRange', () => {
  it('keeps a preset a preset', () => {
    expect(periodSpecToDateRange({ kind: 'preset', preset: 'last_month' })).toEqual({
      preset: 'last_month',
      label: 'Last month',
    })
  })

  it('turns a fixed period into a custom range ending on its last day', () => {
    expect(
      periodSpecToDateRange({ kind: 'fixed', start: '2026-08-01', end: '2026-09-01' }),
    ).toEqual({ preset: 'custom', start: '2026-08-01', end: '2026-08-31', label: 'Aug 2026' })
  })

  it('has no selection for no period or an unreadable one', () => {
    expect(periodSpecToDateRange(null)).toBeNull()
    expect(periodSpecToDateRange({ kind: 'fixed', start: 'x', end: 'y' })).toBeNull()
  })
})

describe('getControlPeriod', () => {
  it('reads a saved fixed or preset period', () => {
    expect(
      getControlPeriod({ period: { kind: 'fixed', start: '2026-08-01', end: '2026-09-01' } }),
    ).toEqual({ kind: 'fixed', start: '2026-08-01', end: '2026-09-01' })
    expect(getControlPeriod({ period: { kind: 'preset', preset: 'last_month' } })).toEqual({
      kind: 'preset',
      preset: 'last_month',
    })
  })

  it('tolerates a shape it does not know', () => {
    expect(getControlPeriod(null)).toBeNull()
    expect(getControlPeriod({})).toBeNull()
    expect(getControlPeriod({ period: { kind: 'rolling' } as never })).toBeNull()
    expect(getControlPeriod({ period: { kind: 'fixed', start: '2026-08-01' } as never })).toBeNull()
  })
})

describe('periodTileQuery', () => {
  const filters = [{ column: 'squad', values: ['A'], kind: 'multi_select' as const }]

  it('sends no date until a period is chosen, so the report’s own period applies', () => {
    expect(periodTileQuery(null, filters)).toEqual({ filters, dateRange: null })
  })

  it('sends a preset as a preset and a custom range as its dates, nothing else', () => {
    const preset = periodSpecToDateRange({ kind: 'preset', preset: 'last_month' })
    expect(periodTileQuery(preset, [])).toEqual({
      filters: [],
      dateRange: { preset: 'last_month', label: 'Last month' },
    })
    const custom = periodSpecToDateRange({ kind: 'fixed', start: '2026-08-01', end: '2026-09-01' })
    expect(periodTileQuery(custom, [])).toMatchObject({
      dateRange: { preset: 'custom', start: '2026-08-01', end: '2026-08-31' },
    })
  })
})

describe('periodChip', () => {
  const fixed = { kind: 'fixed', start: '2026-08-01', end: '2026-09-01' } as const

  it('prefers the window the server answered with, and names the previous period', () => {
    expect(periodChip({ window: AUG, selection: null, controlPeriod: fixed, compares: true })).toEqual({
      label: 'Aug 2026',
      previous: 'Jul 2026',
      overridden: false,
    })
  })

  it('marks a chosen period as an override of the report’s own', () => {
    const selection = periodSpecToDateRange({ kind: 'preset', preset: 'last_month' })
    expect(periodChip({ window: AUG, selection, controlPeriod: fixed, compares: true }).overridden).toBe(true)
  })

  it('falls back to the selection, then to the saved period, before any answer', () => {
    expect(
      periodChip({
        window: null,
        selection: periodSpecToDateRange({ kind: 'preset', preset: 'last_30_days' }),
        controlPeriod: fixed,
        compares: true,
      }),
    ).toEqual({ label: 'Last 30 days', previous: null, overridden: true })
    expect(
      periodChip({
        window: null,
        selection: periodSpecToDateRange({ kind: 'fixed', start: '2026-08-01', end: '2026-08-16' }),
        controlPeriod: fixed,
        compares: true,
      }).label,
    ).toBe('1–15 Aug 2026')
    expect(periodChip({ window: null, selection: null, controlPeriod: fixed, compares: true })).toEqual({
      label: 'Aug 2026',
      previous: null,
      overridden: false,
    })
    expect(
      periodChip({ window: null, selection: null, controlPeriod: { kind: 'preset', preset: 'last_month' }, compares: true })
        .label,
    ).toBe('Last month')
    expect(periodChip({ window: null, selection: null, controlPeriod: null, compares: true }).label).toBe(
      'Report period',
    )
  })

  it('names no previous period when no view compares', () => {
    expect(periodChip({ window: AUG, selection: null, controlPeriod: fixed, compares: false })).toEqual({
      label: 'Aug 2026',
      previous: null,
      overridden: false,
    })
  })

  it('keeps the label of a window the viewer chose, with or without a comparison', () => {
    const selection = periodSpecToDateRange({ kind: 'preset', preset: 'last_month' })
    const chosen = periodChip({ window: AUG, selection, controlPeriod: fixed, compares: false })
    expect(chosen).toEqual({ label: 'Aug 2026', previous: null, overridden: true })
    expect(periodChip({ window: AUG, selection, controlPeriod: fixed, compares: true }).previous).toBe(
      'Jul 2026',
    )
  })

  it('reads the saved fixed period the same whether or not views compare', () => {
    for (const compares of [true, false]) {
      expect(periodChip({ window: null, selection: null, controlPeriod: fixed, compares }).previous).toBeNull()
    }
  })
})

describe('reportCompares', () => {
  const report = { period_default: { kind: 'fixed', start: '2026-08-01', end: '2026-09-01' } } as const

  it('is true when any report view reads the previous period', () => {
    expect(
      reportCompares([
        { ...report, period_compares: false },
        { ...report, period_compares: true },
      ]),
    ).toBe(true)
  })

  it('is false when every view says it does not compare', () => {
    expect(reportCompares([{ ...report, period_applies: true, period_compares: false }])).toBe(false)
    expect(
      reportCompares([
        { ...report, period_applies: true, period_compares: false },
        { ...report, period_applies: false, period_compares: false },
      ]),
    ).toBe(false)
    expect(reportCompares([])).toBe(false)
  })

  it('counts an older publication (field unknown) as comparing when it follows the period', () => {
    expect(reportCompares([{ ...report, period_applies: true, period_compares: null }])).toBe(true)
    expect(reportCompares([{ ...report, period_applies: true }])).toBe(true)
  })

  it('does not count an unknown view that ignores the period', () => {
    expect(reportCompares([{ ...report, period_applies: false, period_compares: null }])).toBe(false)
    expect(reportCompares([{ ...report }])).toBe(false)
  })

  it('ignores tiles that are not report views', () => {
    expect(reportCompares([{ period_default: null, period_compares: true }])).toBe(false)
  })
})

describe('reportWindow', () => {
  it('is the first window a period-slotted view answered with', () => {
    const tiles = [KEPT_ANSWER, view({ i: 'a' }), view({ i: 'b' })]
    const data: Record<string, TileDataResponse | null> = {
      kept: { applied_columns: [], not_affected_columns: [], window: null },
      a: null,
      b: { applied_columns: [], not_affected_columns: [], window: AUG },
    }
    expect(reportWindow(tiles, data)).toEqual(AUG)
  })

  it('is null before any view has answered', () => {
    expect(reportWindow([view()], {})).toBeNull()
  })
})

describe('isReportView', () => {
  it('is true only for a pin that carries a default period', () => {
    expect(isReportView(view())).toBe(true)
    expect(isReportView(KEPT_ANSWER)).toBe(false)
  })
})

describe('periodMarker', () => {
  it('says "Not filtered by period" for a report view without period slots', () => {
    expect(periodMarker(view({ period_applies: false }), undefined)).toEqual({
      tone: 'not_affected',
      label: NOT_FILTERED_BY_PERIOD,
    })
  })

  it('trusts the tile-data answer over the hydrated one', () => {
    const data: TileDataResponse = {
      applied_columns: [],
      not_affected_columns: [],
      period_applies: false,
    }
    expect(periodMarker(view({ period_applies: true }), data)?.label).toBe(NOT_FILTERED_BY_PERIOD)
  })

  it('stays quiet for a view that follows the period and for any other tile', () => {
    expect(periodMarker(view(), undefined)).toBeNull()
    expect(periodMarker(KEPT_ANSWER, undefined)).toBeNull()
    expect(
      periodMarker(KEPT_ANSWER, { applied_columns: [], not_affected_columns: [], period_applies: false }),
    ).toBeNull()
  })
})

describe('periodNote', () => {
  it('says the saved result is showing when a chosen period could not be loaded', () => {
    expect(periodNote(view(), null, true)).toMatch(/selected period could not be loaded/)
    expect(periodNote(view(), null, false)).toBeNull()
  })

  it('says a view could not be run for the period when the server reports it failed', () => {
    const data: TileDataResponse = {
      applied_columns: [],
      not_affected_columns: [],
      date_range_status: 'failed',
    }
    expect(periodNote(view(), data, false)).toMatch(/could not be run/)
    expect(periodNote(view({ period_applies: false }), data, false)).toBeNull()
  })

  it('says nothing about a tile that is not a report view', () => {
    expect(periodNote(KEPT_ANSWER, null, true)).toBeNull()
  })
})

describe('readingView', () => {
  it('names the breakdown the Reading was written for, by its option label', () => {
    const tile = view({
      reading_label: { ...AUG_LABEL, breakdown: 'site_tag' },
      breakdown: {
        options: [{ column: 'region' }, { column: 'site_tag', label: 'Site' }],
        default: 'region',
      },
    })
    expect(readingView(tile, undefined, 'Up.')?.label).toBe(
      'Written for Aug 2026 vs Jul 2026 · By Site · no population filters',
    )
  })

  it('formats the breakdown column when the tile declares no label for it', () => {
    const tile = view({ reading_label: { ...AUG_LABEL, breakdown: 'site_tag' } })
    expect(readingView(tile, undefined, 'Up.')?.label).toBe(
      'Written for Aug 2026 vs Jul 2026 · By Site Tag · no population filters',
    )
  })

  it('labels the Reading with the window it was written for', () => {
    expect(readingView(view(), undefined, 'Sign-ups rose 12%.')).toEqual({
      text: 'Sign-ups rose 12%.',
      label: 'Written for Aug 2026 vs Jul 2026 · no population filters',
      mismatched: false,
    })
  })

  it('includes the population scope from the Reading label', () => {
    const label = {
      ...AUG_LABEL,
      filters: [
        { column: 'squad', values: ['South Hub', 'North Hub', 'North Hub'] },
        { column: 'region', values: ['EU'] },
      ],
    }
    expect(readingView(view({ reading_label: label }), undefined, 'Up.')?.label).toBe(
      'Written for Aug 2026 vs Jul 2026 · region: EU · squad: North Hub, South Hub',
    )
  })

  it('names the period alone when the view does not compare', () => {
    expect(readingView(view({ period_compares: false }), undefined, 'Up.')?.label).toBe(
      'Written for Aug 2026 · no population filters',
    )
    const data: TileDataResponse = {
      applied_columns: [],
      not_affected_columns: [],
      reading_matches: false,
      reading_label: AUG_LABEL,
    }
    expect(readingView(view({ period_compares: false }), data, 'Up.')?.label).toBe(
      'Written for a different selection: Aug 2026 · no population filters',
    )
  })

  it('keeps "vs" when the view compares, or when that is unknown', () => {
    expect(readingView(view({ period_compares: true }), undefined, 'Up.')?.label).toBe(
      'Written for Aug 2026 vs Jul 2026 · no population filters',
    )
    expect(readingView(view({ period_compares: null }), undefined, 'Up.')?.label).toBe(
      'Written for Aug 2026 vs Jul 2026 · no population filters',
    )
    expect(readingView(view(), undefined, 'Up.')?.label).toBe('Written for Aug 2026 vs Jul 2026 · no population filters')
  })

  it('takes the fresher period_compares from the tile data over the tile', () => {
    const data: TileDataResponse = {
      applied_columns: [],
      not_affected_columns: [],
      period_compares: false,
    }
    expect(readingView(view({ period_compares: true }), data, 'Up.')?.label).toBe(
      'Written for Aug 2026 · no population filters',
    )
  })

  it('says so, and de-emphasises, when the period on screen is a different one', () => {
    const data: TileDataResponse = {
      applied_columns: [],
      not_affected_columns: [],
      reading_matches: false,
      reading_label: AUG_LABEL,
    }
    expect(readingView(view(), data, 'Sign-ups rose 12%.')).toEqual({
      text: 'Sign-ups rose 12%.',
      label: 'Written for a different selection: Aug 2026 vs Jul 2026 · no population filters',
      mismatched: true,
    })
  })

  it('separates a new result from a different selection and honors fresh data', () => {
    const text = 'Sign-ups rose 12%.'
    const tile = view({ reading_label: { ...AUG_LABEL, result_status: 'changed' } })
    const saved = readingView(tile, undefined, text)
    expect(saved).toMatchObject({ text, mismatched: true, resultStatus: 'changed' })
    expect(saved?.label).toBe('Written for Aug 2026 vs Jul 2026 · no population filters')
    expect(canUpdateReading(saved, true)).toBe(true)
    expect(canUpdateReading(saved, false)).toBe(false)

    const data = { applied_columns: [], not_affected_columns: [], reading_matches: true }
    const same = readingView(tile, { ...data, reading_label: AUG_LABEL }, text)
    expect(same?.mismatched).toBe(false)
    expect(same).not.toHaveProperty('resultStatus')
    const different = readingView(tile, { ...data, reading_matches: false }, text)
    expect(different?.mismatched).toBe(true)
    expect(different).not.toHaveProperty('resultStatus')
    expect(readingView(tile, undefined, null)?.mismatched).toBe(false)
  })

  it('compares the saved result with the Reading before any tile data arrives', () => {
    const july = {
      ...AUG_LABEL,
      period_start: '2026-07-01',
      period_end: '2026-08-01',
      previous_start: '2026-06-01',
      previous_end: '2026-07-01',
    }
    expect(readingView(view({ reading_label: july }), undefined, 'July rose.')).toEqual({
      text: 'July rose.',
      label: 'Written for a different selection: Jul 2026 vs Jun 2026 · no population filters',
      mismatched: true,
    })
    expect(
      readingView(
        view({ reading_label: july, period_default: { kind: 'preset', preset: 'last_month' } }),
        undefined,
        'July rose.',
      )?.mismatched,
    ).toBe(false)
  })

  it('shows population scope without a period for a view that does not follow it', () => {
    expect(readingView(view({ period_applies: false }), undefined, 'All-time leaders.')).toEqual({
      text: 'All-time leaders.',
      label: 'Written for no population filters',
      mismatched: false,
    })
    const stale = readingView(
      view({ period_applies: false }),
      { applied_columns: [], not_affected_columns: [], reading_matches: false },
      'All-time leaders.',
    )
    expect(stale).toMatchObject({ mismatched: true, label: 'Written for a different selection: no population filters' })
  })

  it('still labels a Reading whose text has not loaded yet', () => {
    expect(readingView(view(), undefined, null)).toMatchObject({
      text: null,
      label: 'Written for Aug 2026 vs Jul 2026 · no population filters',
    })
  })

  it('keeps an undated file reading until the query reads a replacement', () => {
    const tile = { ...KEPT_ANSWER, reading_label: { file_snapshot: true, filters: [] } }
    const text = 'Snapshot of 2026-08-31 · Shipping operations\n\nTwo completed orders.'
    expect(readingView(tile, undefined, text)).toEqual({
      text, label: 'Written for no population filters', mismatched: false,
    })
    const filtered = { applied_columns: ['site'], not_affected_columns: [], reading_matches: false }
    expect(readingView(tile, filtered, text)?.mismatched).toBe(true)
    expect(readingView(tile, { ...filtered, reading_obsolete: true }, text)).toBeNull()
    expect(readingView(view(), { ...filtered, reading_obsolete: true }, text)).toBeNull()
  })

  it('is absent on a tile that is not a report view', () => {
    expect(readingView(KEPT_ANSWER, undefined, 'Anything.')).toBeNull()
  })

  it('says which rows the view counts', () => {
    expect(
      readingView(
        view({ population: ['is_manual = false', "squad in ('North Hub')"] }),
        undefined,
        'Up.',
      ),
    ).toMatchObject({ rows: "Rows: is_manual = false · squad in ('North Hub')" })
    expect(readingView(view({ population: [] }), undefined, 'Up.')).not.toHaveProperty('rows')
  })

  it('names a view that counts different rows from the other views', () => {
    expect(
      readingView(view({ population: [], population_differs: true }), undefined, 'Up.'),
    ).toMatchObject({
      rows: 'Counts different rows from the other views · Rows: all rows',
      rowsDiffer: true,
    })
  })
})

describe('canUpdateReading', () => {
  const written = { text: 'Sign-ups rose.', label: 'Written for Aug 2026 vs Jul 2026' }

  it('offers the update only when the Reading is for another selection and the viewer can edit', () => {
    expect(canUpdateReading({ ...written, mismatched: true }, true)).toBe(true)
  })

  it('offers nothing when the Reading already matches the selection', () => {
    expect(canUpdateReading({ ...written, mismatched: false }, true)).toBe(false)
  })

  it('offers nothing to a viewer who cannot edit', () => {
    expect(canUpdateReading({ ...written, mismatched: true }, false)).toBe(false)
  })

  it('offers nothing when there is no Reading', () => {
    expect(canUpdateReading(null, true)).toBe(false)
    expect(canUpdateReading(undefined, true)).toBe(false)
  })
})
