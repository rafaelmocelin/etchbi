import { describe, expect, it } from 'vitest'
import {
  computeDirtySections,
  SECTION_KEYS,
  SECTION_LABELS,
  type SemanticDraft,
} from '@/features/dataset-settings/lib/semanticDirty'

function baseDraft(): SemanticDraft {
  return {
    tablePurpose: 'Sales orders',
    tableBusinessContext: 'Created when a customer completes checkout.',
    tableGrain: 'one row per order',
    tableCanonicalTimestamp: 'ordered_at',
    tableNotes: 'Always filter by status = shipped for revenue.',
    draftColumns: [
      { name: 'status', description: 'Order lifecycle state.', business_context: '' },
    ],
    draftMetrics: [
      { name: 'c2d', expression_sql: 'SUM(clicks)', format: 'integer' },
    ],
    glossaryEntries: [{ term: 'FTD', definition: 'First-time deposit.' }],
  }
}

describe('SECTION_KEYS / SECTION_LABELS', () => {
  it('covers every section key with a human label', () => {
    expect(SECTION_KEYS).toEqual(['narrative', 'metrics', 'columns', 'glossary'])
    for (const key of SECTION_KEYS) {
      expect(SECTION_LABELS[key]).toBeTruthy()
    }
  })
})

describe('computeDirtySections', () => {
  it('returns no sections when the draft is structurally identical to baseline', () => {
    const baseline = baseDraft()
    // Fresh objects/arrays with equal contents but different references —
    // this is the normal case after React state is derived from the same
    // loaded dataset twice.
    const draft: SemanticDraft = JSON.parse(JSON.stringify(baseline))

    expect(computeDirtySections(baseline, draft)).toEqual([])
  })

  it('flags only narrative when a table-level field changes', () => {
    const baseline = baseDraft()
    const draft = { ...baseline, tablePurpose: 'Updated purpose' }

    expect(computeDirtySections(baseline, draft)).toEqual(['narrative'])
  })

  it('flags narrative for a grain or canonical timestamp edit too', () => {
    const baseline = baseDraft()
    const draft = { ...baseline, tableGrain: 'one row per shipment' }

    expect(computeDirtySections(baseline, draft)).toEqual(['narrative'])
  })

  it('flags only metrics when a derived metric changes', () => {
    const baseline = baseDraft()
    const draft: SemanticDraft = {
      ...baseline,
      draftMetrics: [{ name: 'c2d', expression_sql: 'SUM(clicks) + 1', format: 'integer' }],
    }

    expect(computeDirtySections(baseline, draft)).toEqual(['metrics'])
  })

  it('flags metrics when a metric is added or removed', () => {
    const baseline = baseDraft()
    const added: SemanticDraft = {
      ...baseline,
      draftMetrics: [
        ...baseline.draftMetrics,
        { name: '', expression_sql: '', format: 'integer' },
      ],
    }
    const removed: SemanticDraft = { ...baseline, draftMetrics: [] }

    expect(computeDirtySections(baseline, added)).toEqual(['metrics'])
    expect(computeDirtySections(baseline, removed)).toEqual(['metrics'])
  })

  it('flags only columns when a column field changes', () => {
    const baseline = baseDraft()
    const draft: SemanticDraft = {
      ...baseline,
      draftColumns: [
        { name: 'status', description: 'Rewritten description.', business_context: '' },
      ],
    }

    expect(computeDirtySections(baseline, draft)).toEqual(['columns'])
  })

  it('flags columns when an advanced field changes without touching description', () => {
    const baseline = baseDraft()
    const draft: SemanticDraft = {
      ...baseline,
      draftColumns: [
        { name: 'status', description: 'Order lifecycle state.', business_context: '', role: 'dimension' },
      ],
    }

    expect(computeDirtySections(baseline, draft)).toEqual(['columns'])
  })

  it('flags only glossary when a glossary entry changes', () => {
    const baseline = baseDraft()
    const draft: SemanticDraft = {
      ...baseline,
      glossaryEntries: [{ term: 'FTD', definition: 'Updated definition.' }],
    }

    expect(computeDirtySections(baseline, draft)).toEqual(['glossary'])
  })

  it('flags glossary when a term row is added', () => {
    const baseline = baseDraft()
    const draft: SemanticDraft = {
      ...baseline,
      glossaryEntries: [...baseline.glossaryEntries, { term: '', definition: '' }],
    }

    expect(computeDirtySections(baseline, draft)).toEqual(['glossary'])
  })

  it('flags multiple sections independently when several change at once', () => {
    const baseline = baseDraft()
    const draft: SemanticDraft = {
      ...baseline,
      tablePurpose: 'Updated purpose',
      glossaryEntries: [{ term: 'FTD', definition: 'Updated definition.' }],
    }

    expect(computeDirtySections(baseline, draft)).toEqual(['narrative', 'glossary'])
  })

  it('is not fooled by a whitespace edit that is reverted back to the exact baseline value', () => {
    const baseline = baseDraft()
    // Simulates typing a trailing space into "Notes for insight agent" and
    // then deleting it again — the draft passed to computeDirtySections is
    // the post-revert value, which is byte-for-byte identical to baseline.
    const reverted: SemanticDraft = {
      ...baseline,
      tableNotes: `${baseline.tableNotes} `.trimEnd(),
    }

    expect(computeDirtySections(baseline, reverted)).toEqual([])
  })

  it('does treat a genuine whitespace-only change as dirty (exact string compare)', () => {
    const baseline = baseDraft()
    const draft: SemanticDraft = { ...baseline, tableNotes: `${baseline.tableNotes} ` }

    expect(computeDirtySections(baseline, draft)).toEqual(['narrative'])
  })
})
