import { describe, expect, it } from 'vitest'

import type { DashboardFilter, TileDataResponse } from '../../api'
import { constrainedColumnsNote, tileScopeMarker } from '../tileScope'

const SQUAD: DashboardFilter = { column: 'squad', values: ['North Hub'], kind: 'multi_select' }
const NO_PERIOD = { period_applies: null, period_default: null, reading_label: null }

function data(overrides: Partial<TileDataResponse> = {}): TileDataResponse {
  return { applied_columns: [], not_affected_columns: [], ...overrides }
}

describe('constrainedColumnsNote', () => {
  it('says the view sets the column itself', () => {
    expect(constrainedColumnsNote(['squad'])).toBe('Not filtered by Squad: this view sets it')
  })

  it('uses the column label, not the raw name', () => {
    expect(constrainedColumnsNote(['site_tag'])).toBe('Not filtered by Site Tag: this view sets it')
  })

  it('names several columns and agrees in number', () => {
    expect(constrainedColumnsNote(['squad', 'operator'])).toBe(
      'Not filtered by Squad, Operator: this view sets them',
    )
  })

  it('is null when nothing is constrained', () => {
    expect(constrainedColumnsNote([])).toBeNull()
  })
})

describe('tileScopeMarker', () => {
  const selection = { filters: [SQUAD], dateRange: null }

  it('restates nothing for a tile that honours the filter', () => {
    expect(
      tileScopeMarker(NO_PERIOD, data({ applied_columns: ['squad'] }), selection),
    ).toBeNull()
  })

  it('names a constrained column in the view-sets-it wording', () => {
    const marker = tileScopeMarker(
      NO_PERIOD,
      data({ not_affected_columns: ['squad'], constrained_columns: ['squad'] }),
      selection,
    )
    expect(marker).toEqual({
      tone: 'not_affected',
      label: 'Not filtered by Squad: this view sets it',
    })
  })

  it('keeps the existing wording for a column the tile does not have', () => {
    const marker = tileScopeMarker(NO_PERIOD, data({ not_affected_columns: ['squad'] }), selection)
    expect(marker).toEqual({ tone: 'not_affected', label: 'Not affected by Squad' })
  })

  it('says both when one column is constrained and another is missing', () => {
    const marker = tileScopeMarker(
      NO_PERIOD,
      data({ not_affected_columns: ['squad', 'region'], constrained_columns: ['squad'] }),
      { filters: [SQUAD, { column: 'region', values: ['EU'], kind: 'multi_select' }], dateRange: null },
    )
    expect(marker?.label).toBe('Not affected by Region · Not filtered by Squad: this view sets it')
  })

  it('says nothing while the tile is still loading', () => {
    expect(tileScopeMarker(NO_PERIOD, undefined, selection)).toBeNull()
  })

  it('reports a failed filtered view', () => {
    expect(tileScopeMarker(NO_PERIOD, null, selection)).toEqual({
      tone: 'failed',
      label: 'Filter unavailable',
    })
    expect(
      tileScopeMarker(NO_PERIOD, data({ date_range_status: 'failed' }), {
        filters: [],
        dateRange: { preset: 'last_30_days', label: 'Last 30 days' },
      }),
    ).toEqual({ tone: 'failed', label: 'Filter unavailable' })
  })

  it('says nothing when no filter is active', () => {
    expect(
      tileScopeMarker(NO_PERIOD, data({ not_affected_columns: ['squad'] }), {
        filters: [],
        dateRange: null,
      }),
    ).toBeNull()
  })

  it('puts the period note first for a report view that ignores the period', () => {
    const view = { period_applies: false, period_default: { kind: 'preset', preset: 'last_month' }, reading_label: null } as const
    const marker = tileScopeMarker(
      view,
      data({
        period_applies: false,
        not_affected_columns: ['squad'],
        constrained_columns: ['squad'],
      }),
      selection,
    )
    expect(marker?.label).toBe('Not filtered by period · Not filtered by Squad: this view sets it')
  })

  it('does not say "Date range" twice for a report view that ignores the period', () => {
    const view = { period_applies: false, period_default: { kind: 'preset', preset: 'last_month' }, reading_label: null } as const
    const marker = tileScopeMarker(
      view,
      data({ period_applies: false, date_range_status: 'not_affected' }),
      { filters: [], dateRange: { preset: 'last_30_days', label: 'Last 30 days' } },
    )
    expect(marker?.label).toBe('Not filtered by period')
  })

  it('names the date range for a tile that has no date to move', () => {
    const marker = tileScopeMarker(NO_PERIOD, data({ date_range_status: 'not_affected' }), {
      filters: [],
      dateRange: { preset: 'last_30_days', label: 'Last 30 days' },
    })
    expect(marker?.label).toBe('Not affected by Date range')
  })
})
