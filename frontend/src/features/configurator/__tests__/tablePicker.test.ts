import { describe, expect, it } from 'vitest'

import {
  capColumnsForDisplay,
  filterRelations,
  flattenSchemaGroups,
  formatRowCount,
  formatSampleValue,
  groupRelationsBySchema,
  matchesTableSearch,
  previewHeaderLine,
  existingRelationAction,
  existingRelationFooter,
  relationInUsePillLabel,
  relationRowSubtitle,
  ROW_COUNT_UNKNOWN_LABEL,
  sampleCaptionLine,
  type RelationLike,
} from '@/features/configurator/tablePicker'

function relation(overrides: Partial<RelationLike> = {}): RelationLike {
  return {
    schema_name: 'gold',
    table_name: 'daily_conversion',
    kind: 'table',
    row_estimate: 86_000,
    existing_dataset_id: null,
    existing_configurator_state: null,
    ...overrides,
  }
}

describe('matchesTableSearch', () => {
  it('matches on an empty query', () => {
    expect(matchesTableSearch(relation(), '')).toBe(true)
    expect(matchesTableSearch(relation(), '   ')).toBe(true)
  })

  it('matches the schema name, case-insensitively', () => {
    expect(matchesTableSearch(relation({ schema_name: 'Gold' }), 'GOLD')).toBe(true)
  })

  it('matches the table name', () => {
    expect(matchesTableSearch(relation({ table_name: 'daily_conversion' }), 'conv')).toBe(true)
  })

  it('matches schema.table typed together', () => {
    expect(
      matchesTableSearch(relation({ schema_name: 'gold', table_name: 'daily_conversion' }), 'gold.d'),
    ).toBe(true)
  })

  it('does not match an unrelated query', () => {
    expect(matchesTableSearch(relation(), 'invoices')).toBe(false)
  })

  it('matches a relation whose name equals a schema name without special-casing', () => {
    const selfNamed = relation({ schema_name: 'gold', table_name: 'gold' })
    expect(matchesTableSearch(selfNamed, 'gold')).toBe(true)
  })
})

describe('groupRelationsBySchema', () => {
  it('returns no groups when nothing matches', () => {
    const groups = groupRelationsBySchema([relation()], 'nonexistent')
    expect(groups).toEqual([])
  })

  it('groups a single schema and labels it "N tables" with no active search', () => {
    const groups = groupRelationsBySchema(
      [relation({ table_name: 'b' }), relation({ table_name: 'a' })],
      '',
    )
    expect(groups).toHaveLength(1)
    expect(groups[0]!.schema).toBe('gold')
    expect(groups[0]!.countLabel).toBe('gold · 2 tables')
    // sorted by table name within the schema
    expect(groups[0]!.relations.map((r) => r.table_name)).toEqual(['a', 'b'])
  })

  it('uses singular "table" / "match" for a count of one', () => {
    const groups = groupRelationsBySchema([relation()], '')
    expect(groups[0]!.countLabel).toBe('gold · 1 table')

    const filtered = groupRelationsBySchema([relation()], 'daily')
    expect(filtered[0]!.countLabel).toBe('gold · 1 match')
  })

  it('switches the unit to "matches" once a search query narrows the list', () => {
    const groups = groupRelationsBySchema(
      [relation({ table_name: 'daily_conversion' }), relation({ table_name: 'conversion_monthly' })],
      'conv',
    )
    expect(groups[0]!.countLabel).toBe('gold · 2 matches')
  })

  it('sorts multiple schemas alphabetically', () => {
    const groups = groupRelationsBySchema(
      [relation({ schema_name: 'silver' }), relation({ schema_name: 'gold' }), relation({ schema_name: 'public' })],
      '',
    )
    expect(groups.map((g) => g.schema)).toEqual(['gold', 'public', 'silver'])
  })

  it('handles a relation whose name matches its own schema name', () => {
    const groups = groupRelationsBySchema([relation({ schema_name: 'gold', table_name: 'gold' })], '')
    expect(groups).toHaveLength(1)
    expect(groups[0]!.relations).toHaveLength(1)
  })
})

describe('flattenSchemaGroups', () => {
  it('flattens groups back into schema-then-name order', () => {
    const groups = groupRelationsBySchema(
      [
        relation({ schema_name: 'silver', table_name: 'b' }),
        relation({ schema_name: 'gold', table_name: 'z' }),
        relation({ schema_name: 'gold', table_name: 'a' }),
      ],
      '',
    )
    expect(flattenSchemaGroups(groups).map((r) => `${r.schema_name}.${r.table_name}`)).toEqual([
      'gold.a',
      'gold.z',
      'silver.b',
    ])
  })
})

describe('filterRelations', () => {
  it('is the non-grouped equivalent of the search predicate', () => {
    const relations = [relation({ table_name: 'orders' }), relation({ table_name: 'customers' })]
    expect(filterRelations(relations, 'ord').map((r) => r.table_name)).toEqual(['orders'])
  })
})

describe('formatRowCount', () => {
  it('returns null for an unknown estimate', () => {
    expect(formatRowCount(null)).toBeNull()
  })

  it('treats zero as unknown — never claims a bare 0 for an unanalyzed table', () => {
    expect(formatRowCount(0)).toBeNull()
  })

  it('formats sub-thousand counts plainly', () => {
    expect(formatRowCount(412)).toBe('~412')
  })

  it('formats thousands', () => {
    expect(formatRowCount(86_000)).toBe('~86K')
    expect(formatRowCount(7_000)).toBe('~7K')
    expect(formatRowCount(410_000)).toBe('~410K')
  })

  it('formats millions with one decimal, trimmed when whole', () => {
    expect(formatRowCount(1_234_567)).toBe('~1.2M')
    expect(formatRowCount(2_000_000)).toBe('~2M')
  })
})

describe('relationRowSubtitle', () => {
  it('degrades to the honest unknown label', () => {
    expect(relationRowSubtitle(null)).toBe(ROW_COUNT_UNKNOWN_LABEL)
    expect(relationRowSubtitle(0)).toBe(ROW_COUNT_UNKNOWN_LABEL)
  })

  it('appends "rows" to a known estimate', () => {
    expect(relationRowSubtitle(86_000)).toBe('~86K rows')
  })
})

describe('previewHeaderLine', () => {
  it('renders the full line once column count and row estimate are known', () => {
    expect(previewHeaderLine('table', 13, 86_000)).toBe('Table · 13 columns · ~86K rows')
  })

  it('degrades the row segment when the estimate is unknown', () => {
    expect(previewHeaderLine('table', 13, null)).toBe(`Table · 13 columns · ${ROW_COUNT_UNKNOWN_LABEL}`)
  })

  it('omits the column segment entirely while the preview has not loaded', () => {
    expect(previewHeaderLine('table', null, 86_000)).toBe('Table · ~86K rows')
  })

  it('labels a view distinctly from a table', () => {
    expect(previewHeaderLine('view', 4, 100)).toBe('View · 4 columns · ~100 rows')
  })

  it('pluralizes a single column correctly', () => {
    expect(previewHeaderLine('table', 1, null)).toBe(`Table · 1 column · ${ROW_COUNT_UNKNOWN_LABEL}`)
  })

  it('handles a relation with zero columns', () => {
    expect(previewHeaderLine('table', 0, 100)).toBe('Table · 0 columns · ~100 rows')
  })
})

describe('sampleCaptionLine', () => {
  it('captions against a known total', () => {
    expect(sampleCaptionLine(5, 86_000)).toBe('Sample — 5 of ~86K rows')
  })

  it('degrades honestly when the total is unknown', () => {
    expect(sampleCaptionLine(5, null)).toBe('Sample — 5 of an unknown total')
    expect(sampleCaptionLine(3, 0)).toBe('Sample — 3 of an unknown total')
  })
})

describe('relationInUsePillLabel', () => {
  it('is null when no dataset uses the relation', () => {
    expect(relationInUsePillLabel(relation({ existing_dataset_id: null }))).toBeNull()
  })

  it('reads "in use" when a dataset already exists for the relation', () => {
    expect(relationInUsePillLabel(relation({ existing_dataset_id: 'dataset-1' }))).toBe('in use')
  })
})

describe('existingRelationAction', () => {
  it('profiles a relation with no live dataset', () => {
    expect(existingRelationAction(relation())).toBe('profile')
    expect(existingRelationFooter('profile')).toContain('workspace model may also see sample values')
  })

  it('opens a ready dataset', () => {
    expect(
      existingRelationAction(
        relation({
          existing_dataset_id: 'ds-1',
          existing_configurator_state: 'ready',
        }),
      ),
    ).toBe('open')
  })

  it('continues an unfinished dataset', () => {
    expect(
      existingRelationAction(
        relation({
          existing_dataset_id: 'ds-1',
          existing_configurator_state: 'clarifying',
        }),
      ),
    ).toBe('continue')
    expect(existingRelationFooter('continue')).toBe(
      'This table is still being configured.',
    )
  })
})

describe('capColumnsForDisplay', () => {
  it('shows every column when under the cap', () => {
    const columns = ['a', 'b', 'c']
    expect(capColumnsForDisplay(columns, 7)).toEqual({ visible: columns, remaining: 0 })
  })

  it('caps at the max and reports the remainder', () => {
    const columns = Array.from({ length: 13 }, (_, i) => `col${i}`)
    const result = capColumnsForDisplay(columns, 7)
    expect(result.visible).toHaveLength(7)
    expect(result.remaining).toBe(6)
  })

  it('handles zero columns', () => {
    expect(capColumnsForDisplay([], 7)).toEqual({ visible: [], remaining: 0 })
  })
})

describe('formatSampleValue', () => {
  it('renders null and undefined as an em dash', () => {
    expect(formatSampleValue(null)).toBe('—')
    expect(formatSampleValue(undefined)).toBe('—')
  })

  it('formats numbers with grouping', () => {
    expect(formatSampleValue(4182)).toBe('4,182')
  })

  it('formats booleans as literal words', () => {
    expect(formatSampleValue(true)).toBe('true')
    expect(formatSampleValue(false)).toBe('false')
  })

  it('stringifies objects and arrays as JSON', () => {
    expect(formatSampleValue({ a: 1 })).toBe('{"a":1}')
    expect(formatSampleValue([1, 2])).toBe('[1,2]')
  })

  it('passes strings through unchanged', () => {
    expect(formatSampleValue('bonusguide.uk')).toBe('bonusguide.uk')
  })
})
