import { describe, expect, it } from 'vitest'

import type { BreakdownDeclaration } from '../../api'
import {
  breakdownColumnLabel,
  breakdownOptionLabel,
  breakdownRequestParam,
  getBreakdown,
  resolveBreakdownSelection,
  visibleTileReads,
} from '../breakdown'

const DECLARATION: BreakdownDeclaration = {
  options: [
    { column: 'region', label: 'Region' },
    { column: 'site_tag' },
    { column: 'channel', label: '  ' },
  ],
  default: 'region',
}

describe('getBreakdown', () => {
  it('reads a well-formed declaration', () => {
    expect(getBreakdown({ breakdown: DECLARATION })).toEqual({
      options: [
        { column: 'region', label: 'Region' },
        { column: 'site_tag', label: null },
        { column: 'channel', label: '  ' },
      ],
      default: 'region',
    })
  })

  it('is null when the tile declares no breakdown', () => {
    expect(getBreakdown({})).toBeNull()
    expect(getBreakdown({ breakdown: null })).toBeNull()
    expect(getBreakdown({ breakdown: undefined })).toBeNull()
  })

  it('is null for fewer than two usable options', () => {
    expect(getBreakdown({ breakdown: { options: [{ column: 'region' }], default: 'region' } })).toBeNull()
    expect(
      getBreakdown({
        breakdown: { options: [{ column: 'region' }, { column: '' }, { column: 42 }], default: 'region' },
      }),
    ).toBeNull()
  })

  it('is null when the default is not one of the options', () => {
    expect(
      getBreakdown({
        breakdown: { options: [{ column: 'region' }, { column: 'site_tag' }], default: 'channel' },
      }),
    ).toBeNull()
  })

  it('tolerates malformed shapes without throwing', () => {
    expect(getBreakdown({ breakdown: 'region' })).toBeNull()
    expect(getBreakdown({ breakdown: { options: 'region', default: 'region' } })).toBeNull()
    expect(getBreakdown({ breakdown: { options: [null, 'x', { column: 'region' }], default: 'region' } })).toBeNull()
  })

  it('drops duplicate columns', () => {
    const parsed = getBreakdown({
      breakdown: {
        options: [{ column: 'region' }, { column: 'region', label: 'Again' }, { column: 'site_tag' }],
        default: 'site_tag',
      },
    })
    expect(parsed?.options.map((option) => option.column)).toEqual(['region', 'site_tag'])
  })
})

describe('breakdownOptionLabel', () => {
  it('uses the label when present', () => {
    expect(breakdownOptionLabel({ column: 'region', label: 'Region' })).toBe('Region')
  })

  it('formats the column when the label is absent or blank', () => {
    expect(breakdownOptionLabel({ column: 'site_tag' })).toBe('Site Tag')
    expect(breakdownOptionLabel({ column: 'site_tag', label: null })).toBe('Site Tag')
    expect(breakdownOptionLabel({ column: 'site_tag', label: '   ' })).toBe('Site Tag')
  })
})

describe('breakdownColumnLabel', () => {
  it('names a declared column by its option label', () => {
    expect(breakdownColumnLabel(DECLARATION, 'region')).toBe('Region')
  })

  it('formats a column the declaration does not list', () => {
    expect(breakdownColumnLabel(DECLARATION, 'product_line')).toBe('Product Line')
    expect(breakdownColumnLabel(null, 'product_line')).toBe('Product Line')
  })
})

describe('resolveBreakdownSelection', () => {
  it('keeps a selection that is an option', () => {
    expect(resolveBreakdownSelection(DECLARATION, 'site_tag')).toBe('site_tag')
  })

  it('falls back to the default for an unknown, empty or missing selection', () => {
    expect(resolveBreakdownSelection(DECLARATION, 'nope')).toBe('region')
    expect(resolveBreakdownSelection(DECLARATION, '')).toBe('region')
    expect(resolveBreakdownSelection(DECLARATION, null)).toBe('region')
    expect(resolveBreakdownSelection(DECLARATION, undefined)).toBe('region')
  })
})

describe('breakdownRequestParam', () => {
  it('is undefined without a declaration', () => {
    expect(breakdownRequestParam(null, 'site_tag')).toBeUndefined()
    expect(breakdownRequestParam(undefined, undefined)).toBeUndefined()
  })

  it('is undefined while the selection is the default', () => {
    expect(breakdownRequestParam(DECLARATION, undefined)).toBeUndefined()
    expect(breakdownRequestParam(DECLARATION, 'region')).toBeUndefined()
    expect(breakdownRequestParam(DECLARATION, 'nope')).toBeUndefined()
  })

  it('is the column when the selection differs from the default', () => {
    expect(breakdownRequestParam(DECLARATION, 'site_tag')).toBe('site_tag')
  })
})

describe('visibleTileReads', () => {
  const tile = { i: 'first', pin_unavailable: false, breakdown: DECLARATION }
  const data = { applied_columns: [], not_affected_columns: [] }
  const siteRead = { first: { data, breakdown: 'site_tag' } }

  it('distinguishes pending, failed and successful reads for each tile', () => {
    const tiles = [tile, { ...tile, i: 'pending' }, { ...tile, i: 'failed' }]
    const result = visibleTileReads(tiles, { ...siteRead, failed: { data: null } }, { first: 'site_tag' }, true)
    expect(result.loading).toEqual(new Set(['pending']))
    expect(result.data).toEqual({ first: data, failed: null })
  })

  it('never renders a different grouping even when returning to the default', () => {
    const result = visibleTileReads([tile], siteRead, { first: 'region' }, false)
    expect(result.loading.has('first')).toBe(true)
    expect(result.data).toEqual({})
    expect(visibleTileReads([tile], {}, { first: 'site_tag' }, false).loading.has('first')).toBe(true)
  })

  it('uses the saved default when a new version removes the previous grouping', () => {
    expect(visibleTileReads([{ ...tile, breakdown: null }], siteRead, { first: 'site_tag' }, false))
      .toEqual({ data: {}, loading: new Set() })
  })

  it('does not wait on a deleted pin, decoration or an unfiltered saved widget', () => {
    const deleted = { ...tile, pin_unavailable: true }
    const note = { ...tile, i: 'note', item_type: 'decoration' as const }
    expect(visibleTileReads([deleted, note], {}, {}, true).loading.size).toBe(0)
    expect(visibleTileReads([tile], {}, {}, false).loading.size).toBe(0)
  })
})
