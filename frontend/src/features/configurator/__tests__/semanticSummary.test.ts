import { readSemanticSummary } from '@/features/configurator/semanticSummary'

describe('readSemanticSummary', () => {
  it('extracts grain, purpose, canonical timestamp, measures, and dimensions', () => {
    const summary = readSemanticSummary({
      table: {
        grain: 'One row = date × site × operator',
        purpose: 'Daily affiliate conversion funnel, loaded nightly.',
        canonical_timestamp: 'date',
        default_filters: [
          { sql: "period = 'daily'", rationale: 'Administrator confirmed Daily-only reporting.' },
          { sql: "status <> 'hidden'" },
        ],
      },
      columns: [
        { name: 'clicks', role: 'measure' },
        { name: 'ftds', role: 'measure' },
        { name: 'site_tag', role: 'dimension' },
        { name: 'operator_tag', role: 'dimension' },
        { name: 'order_status', role: 'status' },
        { name: 'notes', role: 'metadata' },
      ],
      assumptions: ["Table is empty pending tonight's load."],
    })

    expect(summary.grain).toBe('One row = date × site × operator')
    expect(summary.purpose).toBe('Daily affiliate conversion funnel, loaded nightly.')
    expect(summary.canonicalTimestamp).toBe('date')
    expect(summary.measures).toEqual([
      { name: 'clicks', role: 'measure' },
      { name: 'ftds', role: 'measure' },
    ])
    // `status` columns count as dimensions for the summary — the skill's role
    // vocabulary keeps them separate, but both are group-by/filter columns.
    expect(summary.dimensions).toEqual([
      { name: 'site_tag', role: 'dimension' },
      { name: 'operator_tag', role: 'dimension' },
      { name: 'order_status', role: 'status' },
    ])
    expect(summary.assumptions).toEqual(["Table is empty pending tonight's load."])
    expect(summary.defaultFilters).toEqual([
      { sql: "period = 'daily'", rationale: 'Administrator confirmed Daily-only reporting.' },
      { sql: "status <> 'hidden'", rationale: null },
    ])
  })

  it('falls back to table.business_context when purpose is missing', () => {
    const summary = readSemanticSummary({
      table: { business_context: 'Used by finance for monthly close.' },
    })

    expect(summary.purpose).toBe('Used by finance for monthly close.')
  })

  it('returns an empty summary for null, undefined, or non-object input', () => {
    expect(readSemanticSummary(null)).toEqual({
      grain: null,
      purpose: null,
      canonicalTimestamp: null,
      measures: [],
      dimensions: [],
      assumptions: [],
      defaultFilters: [],
    })
    expect(readSemanticSummary(undefined)).toEqual({
      grain: null,
      purpose: null,
      canonicalTimestamp: null,
      measures: [],
      dimensions: [],
      assumptions: [],
      defaultFilters: [],
    })
    expect(readSemanticSummary({})).toEqual({
      grain: null,
      purpose: null,
      canonicalTimestamp: null,
      measures: [],
      dimensions: [],
      assumptions: [],
      defaultFilters: [],
    })
  })

  it('never throws on malformed shapes — wrong types, missing nesting, garbage arrays', () => {
    expect(() =>
      readSemanticSummary({
        table: 'not an object',
        columns: 'not an array',
        assumptions: [1, 2, { nope: true }, 'kept'],
      } as unknown as Record<string, unknown>),
    ).not.toThrow()

    expect(
      readSemanticSummary({
        table: { default_filters: [null, 42, 'invalid', {}, { sql: 42 }, { rationale: '  ' }] },
      } as unknown as Record<string, unknown>).defaultFilters,
    ).toEqual([])

    const summary = readSemanticSummary({
      table: 'not an object',
      columns: [
        null,
        42,
        'string',
        { role: 'measure' },
        { name: 123, role: 'measure' },
        { name: 'ok' },
      ],
      assumptions: [1, 2, { nope: true }, 'kept', '  '],
    } as unknown as Record<string, unknown>)

    expect(summary.grain).toBeNull()
    expect(summary.purpose).toBeNull()
    expect(summary.canonicalTimestamp).toBeNull()
    // Entries missing a string `name` are dropped; entries with a name but no role get ''.
    expect(summary.measures).toEqual([])
    expect(summary.dimensions).toEqual([])
    expect(summary.assumptions).toEqual(['kept'])
    expect(summary.defaultFilters).toEqual([])
  })

  it('ignores non-string / blank grain, purpose, and timestamp values', () => {
    const summary = readSemanticSummary({
      table: { grain: '   ', purpose: 42, canonical_timestamp: null },
    } as unknown as Record<string, unknown>)

    expect(summary.grain).toBeNull()
    expect(summary.purpose).toBeNull()
    expect(summary.canonicalTimestamp).toBeNull()
  })
})
