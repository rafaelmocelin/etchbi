import { buildFilterOptions, filePeriod } from '../filterOptions'
import type { DashboardDatasetSummary } from '../api'

function summary(columns: unknown[]): DashboardDatasetSummary {
  return { semantic_layer: { columns } } as unknown as DashboardDatasetSummary
}

describe('buildFilterOptions', () => {
  it('offers only columns that describe the population', () => {
    const options = buildFilterOptions(
      summary([
        { name: 'id', role: 'id' },
        { name: 'date', role: 'timestamp' },
        { name: 'squad', role: 'dimension' },
        { name: 'is_manual', role: 'status' },
        { name: 'ftd', role: 'measure' },
        { name: 'created_by', role: 'metadata' },
        { name: 'legacy' },
      ]),
    )
    expect(options.map((option) => option.column)).toEqual(['squad', 'is_manual', 'legacy'])
  })

  it('shows each value with what the semantic layer says it means', () => {
    const [squad, region, source] = buildFilterOptions(
      summary([
        {
          name: 'squad',
          role: 'dimension',
          enum_values: { 'North Hub': 'Internal team', 'South Hub': 'Internal team' },
        },
        { name: 'region', role: 'dimension', enum_values: { NA: 'North America' } },
        { name: 'source', role: 'dimension', enum_values: { tracker: 'tracker', import: '' } },
      ]),
    )
    expect(squad.values).toEqual([
      { value: 'North Hub', label: 'North Hub \u2014 Internal team' },
      { value: 'South Hub', label: 'South Hub \u2014 Internal team' },
    ])
    expect(region.values).toEqual([{ value: 'NA', label: 'NA \u2014 North America' }])
    expect(source.values).toEqual([
      { value: 'tracker', label: 'tracker' },
      { value: 'import', label: 'import' },
    ])
  })

  it('offers dates only where they are not already bound to the file period', () => {
    const dataset = summary([{ name: 'day', type: 'date' }, { name: 'site', type: 'text' }])
    const undated = { widget_spec: { source_values: true } }
    const daily = { ...undated, period_default: { kind: 'fixed' as const, start: '2026-01-01', end: '2026-01-02' } }
    expect(filePeriod([undated, { item_type: 'decoration' }])).toBe('undated')
    expect(filePeriod([daily])).toBe('dated')
    expect(filePeriod([daily, {}])).toBeNull()
    expect(filePeriod([undated, daily])).toBeNull()
    expect(filePeriod([])).toBeNull()
    expect(buildFilterOptions(dataset, [daily]).map(option => option.column)).toEqual(['site'])
    expect(buildFilterOptions(dataset, [undated]).map(option => option.column)).toEqual(['day', 'site'])
  })

  it('offers nothing without a semantic layer', () => {
    expect(buildFilterOptions(null)).toEqual([])
  })
})
