import type {
  ControlFilterDeclaration,
  DashboardFilter,
} from '@/features/dashboards/api'
import {
  collectUpstreamFilters,
  declarationsEqual,
  dependencyParent,
  dropStaleDescendantSelections,
  getControlDeclarations,
  upsertDeclaration,
  wouldCreateCycle,
} from '@/features/dashboards/lib/controls'

const DECLARATIONS: ControlFilterDeclaration[] = [
  { column: 'site_tag', kind: 'multi_select', depends_on: null },
  { column: 'site_name', kind: 'multi_select', depends_on: 'site_tag' },
]

const SITE_TAG_SELECTION: DashboardFilter = {
  column: 'site_tag',
  values: ['OUSC', 'BTCGG'],
  kind: 'multi_select',
}

describe('getControlDeclarations', () => {
  it('shows a file Report control when the optional parent is absent', () => {
    const item = { column: 'site', kind: 'multi_select' } as ControlFilterDeclaration
    expect(getControlDeclarations({ controls: { version: 1, filters: [item] } })).toEqual([
      { ...item, depends_on: null },
    ])
  })

  it('reads declared filters from the controls blob', () => {
    expect(
      getControlDeclarations({ controls: { version: 1, filters: DECLARATIONS } }),
    ).toEqual(DECLARATIONS)
  })

  it('returns empty for a missing dashboard or controls blob', () => {
    expect(getControlDeclarations(null)).toEqual([])
    expect(getControlDeclarations({ controls: null })).toEqual([])
    expect(getControlDeclarations({ controls: undefined })).toEqual([])
  })

  it('drops malformed entries instead of breaking the bar', () => {
    const controls = {
      version: 1 as const,
      filters: [
        DECLARATIONS[0],
        { column: '', kind: 'multi_select', depends_on: null },
        { column: 'x', kind: 'unknown_kind', depends_on: null },
        null,
      ] as unknown as ControlFilterDeclaration[],
    }
    expect(getControlDeclarations({ controls })).toEqual([DECLARATIONS[0]])
  })
})

describe('collectUpstreamFilters', () => {
  it('collects the active selection of the declared parent', () => {
    expect(
      collectUpstreamFilters('site_name', DECLARATIONS, [SITE_TAG_SELECTION]),
    ).toEqual([SITE_TAG_SELECTION])
  })

  it('walks transitive ancestors', () => {
    const chain: ControlFilterDeclaration[] = [
      { column: 'region', kind: 'multi_select', depends_on: null },
      { column: 'site_tag', kind: 'multi_select', depends_on: 'region' },
      { column: 'site_name', kind: 'multi_select', depends_on: 'site_tag' },
    ]
    const regionSelection: DashboardFilter = {
      column: 'region',
      values: ['NA'],
      kind: 'multi_select',
    }
    expect(
      collectUpstreamFilters('site_name', chain, [
        SITE_TAG_SELECTION,
        regionSelection,
      ]),
    ).toEqual([SITE_TAG_SELECTION, regionSelection])
  })

  it('skips ancestors without an active selection', () => {
    expect(collectUpstreamFilters('site_name', DECLARATIONS, [])).toEqual([])
  })

  it('survives a cyclic blob without looping', () => {
    const cyclic: ControlFilterDeclaration[] = [
      { column: 'a', kind: 'multi_select', depends_on: 'b' },
      { column: 'b', kind: 'multi_select', depends_on: 'a' },
    ]
    const selection: DashboardFilter = {
      column: 'b',
      values: ['x'],
      kind: 'multi_select',
    }
    expect(collectUpstreamFilters('a', cyclic, [selection])).toEqual([selection])
  })
})

describe('wouldCreateCycle', () => {
  it('rejects self-dependency', () => {
    expect(wouldCreateCycle([], 'site_tag', 'site_tag')).toBe(true)
  })

  it('rejects a parent whose chain leads back to the column', () => {
    const withoutChild = DECLARATIONS.filter(
      (item) => item.column !== 'site_tag',
    )
    expect(wouldCreateCycle(withoutChild, 'site_tag', 'site_name')).toBe(true)
  })

  it('allows an independent parent', () => {
    expect(wouldCreateCycle(DECLARATIONS, 'operator', 'site_tag')).toBe(false)
  })
})

describe('upsertDeclaration', () => {
  it('replaces the declaration for the same column', () => {
    const next = upsertDeclaration(DECLARATIONS, {
      column: 'site_name',
      kind: 'required_single',
      depends_on: 'site_tag',
    })
    expect(next.version).toBe(1)
    expect(next.filters).toHaveLength(2)
    expect(next.filters).toContainEqual({
      column: 'site_name',
      kind: 'required_single',
      depends_on: 'site_tag',
    })
  })

  it('declares an undeclared depends_on parent so the blob stays valid', () => {
    const next = upsertDeclaration([], {
      column: 'site_name',
      kind: 'multi_select',
      depends_on: 'site_tag',
    })
    expect(next.filters).toEqual([
      { column: 'site_tag', kind: 'multi_select', depends_on: null },
      { column: 'site_name', kind: 'multi_select', depends_on: 'site_tag' },
    ])
  })

  it('removes a neutralized declaration nothing depends on', () => {
    const next = upsertDeclaration(DECLARATIONS, {
      column: 'site_name',
      kind: 'multi_select',
      depends_on: null,
    })
    expect(next.filters).toEqual([
      { column: 'site_tag', kind: 'multi_select', depends_on: null },
    ])
  })

  it('keeps a neutralized declaration that other filters depend on', () => {
    const next = upsertDeclaration(DECLARATIONS, {
      column: 'site_tag',
      kind: 'multi_select',
      depends_on: null,
    })
    expect(next.filters).toContainEqual({
      column: 'site_tag',
      kind: 'multi_select',
      depends_on: null,
    })
    expect(next.filters).toHaveLength(2)
  })
})

describe('dropStaleDescendantSelections', () => {
  const chain: ControlFilterDeclaration[] = [
    { column: 'region', kind: 'multi_select', depends_on: null },
    { column: 'site_tag', kind: 'multi_select', depends_on: 'region' },
    { column: 'site_name', kind: 'multi_select', depends_on: 'site_tag' },
  ]

  it('drops direct and transitive descendant selections', () => {
    const filters: DashboardFilter[] = [
      { column: 'region', values: ['NA'], kind: 'multi_select' },
      { column: 'site_tag', values: ['OUSC'], kind: 'multi_select' },
      { column: 'site_name', values: ['Alpha'], kind: 'multi_select' },
    ]
    expect(dropStaleDescendantSelections(filters, 'region', chain)).toEqual([
      { column: 'region', values: ['NA'], kind: 'multi_select' },
    ])
  })

  it('preserves required-single descendants and unrelated columns', () => {
    const filters: DashboardFilter[] = [
      { column: 'site_name', values: ['Alpha'], kind: 'required_single' },
      { column: 'operator', values: ['bovada'], kind: 'multi_select' },
    ]
    expect(dropStaleDescendantSelections(filters, 'site_tag', chain)).toEqual(
      filters,
    )
  })
})

describe('dependencyParent and declarationsEqual', () => {
  it('resolves the declared parent of a column', () => {
    expect(dependencyParent(DECLARATIONS, 'site_name')).toBe('site_tag')
    expect(dependencyParent(DECLARATIONS, 'site_tag')).toBeNull()
    expect(dependencyParent(DECLARATIONS, 'unknown')).toBeNull()
  })

  it('compares declarations field-wise including null', () => {
    expect(declarationsEqual(DECLARATIONS[0], { ...DECLARATIONS[0] })).toBe(true)
    expect(declarationsEqual(DECLARATIONS[0], DECLARATIONS[1])).toBe(false)
    expect(declarationsEqual(null, null)).toBe(true)
    expect(declarationsEqual(DECLARATIONS[0], null)).toBe(false)
  })
})
