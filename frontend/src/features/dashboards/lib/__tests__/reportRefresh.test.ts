import { describe, expect, it } from 'vitest'

import { awaitingFirstResult, currentViewQuery, reportRefreshFailureMarker } from '../reportRefresh'

it('keeps a fresh read only for the same period, filters and grouping', () => {
  const selection = {
    filters: [{ column: 'site', kind: 'multi_select' as const, values: ['A', 'B'] }],
    dateRange: null,
  }
  const last = { selection, breakdown: 'team', forceRefresh: true }
  const reordered = { ...selection, filters: [{ ...selection.filters[0], values: ['B', 'A'] }] }
  expect(currentViewQuery(reordered, 'team', last)).toEqual({ ...reordered, forceRefresh: true })
  expect(currentViewQuery(selection, undefined, last)).toEqual(selection)
  expect(currentViewQuery(selection, 'region', last)).toEqual(selection)
  expect(currentViewQuery(selection, 'team', undefined)).toEqual(selection)
  expect(currentViewQuery({ filters: [], dateRange: null }, 'team', last).forceRefresh).toBeUndefined()
  expect(currentViewQuery({
    ...selection, dateRange: { preset: 'last_month', label: 'Last month' },
  }, 'team', last).forceRefresh).toBeUndefined()
})

it('observes only queued tiles with no previous result to show', () => {
  const pending = { widget_spec: null, refresh_status: 'refreshing' as const, pin_unavailable: false }
  expect(awaitingFirstResult(pending)).toBe(true)
  expect(awaitingFirstResult({ ...pending, widget_spec: { widget: 'prose' } })).toBe(false)
  expect(awaitingFirstResult({ ...pending, pin_unavailable: true })).toBe(false)
  expect(awaitingFirstResult({ ...pending, refresh_status: 'failed' })).toBe(false)
  expect(awaitingFirstResult({ ...pending, refresh_status: 'paused' })).toBe(false)
})

describe('reportRefreshFailureMarker', () => {
  it('labels a missing period anchor separately from a query failure', () => {
    expect(reportRefreshFailureMarker('anchor_unavailable')).toEqual({
      tone: 'failed',
      label: 'Period unavailable',
    })
  })
})
