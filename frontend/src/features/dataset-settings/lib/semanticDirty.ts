export const SECTION_KEYS = ['narrative', 'metrics', 'columns', 'glossary'] as const
export type SectionKey = (typeof SECTION_KEYS)[number]

export const SECTION_LABELS: Record<SectionKey, string> = {
  narrative: 'Table narrative',
  metrics: 'Derived metrics',
  columns: 'Columns',
  glossary: 'Glossary',
}

export type DraftColumn = Record<string, unknown>

export type DraftMetric = {
  name: string
  expression_sql: string
  format: 'integer' | 'percent' | 'ratio'
}

export type GlossaryEntry = { term: string; definition: string }

export type SemanticDraft = {
  tablePurpose: string
  tableBusinessContext: string
  tableGrain: string
  tableCanonicalTimestamp: string
  tableNotes: string
  draftColumns: DraftColumn[]
  draftMetrics: DraftMetric[]
  glossaryEntries: GlossaryEntry[]
}

/**
 * Pure diff over the semantic-layer editor's draft state against its
 * last-loaded/last-saved baseline. No I/O, no React — feed it two snapshots
 * of the same shape, get back which left-rail sections actually changed.
 * Backs the sticky save bar's "unsaved changes in X" copy and the collapse
 * policy for the Columns section (a dirty section is never allowed to hide
 * a row behind "show all").
 */
export function computeDirtySections(
  baseline: SemanticDraft,
  draft: SemanticDraft,
): SectionKey[] {
  const dirty: SectionKey[] = []

  if (
    baseline.tablePurpose !== draft.tablePurpose ||
    baseline.tableBusinessContext !== draft.tableBusinessContext ||
    baseline.tableGrain !== draft.tableGrain ||
    baseline.tableCanonicalTimestamp !== draft.tableCanonicalTimestamp ||
    baseline.tableNotes !== draft.tableNotes
  ) {
    dirty.push('narrative')
  }

  if (!deepEqual(baseline.draftMetrics, draft.draftMetrics)) {
    dirty.push('metrics')
  }

  if (!deepEqual(baseline.draftColumns, draft.draftColumns)) {
    dirty.push('columns')
  }

  if (!deepEqual(baseline.glossaryEntries, draft.glossaryEntries)) {
    dirty.push('glossary')
  }

  return dirty
}

function deepEqual(a: unknown, b: unknown): boolean {
  if (a === b) return true

  if (Array.isArray(a) || Array.isArray(b)) {
    if (!Array.isArray(a) || !Array.isArray(b)) return false
    if (a.length !== b.length) return false
    return a.every((item, index) => deepEqual(item, b[index]))
  }

  if (isPlainObject(a) && isPlainObject(b)) {
    const aKeys = Object.keys(a)
    const bKeys = Object.keys(b)
    if (aKeys.length !== bKeys.length) return false
    return aKeys.every((key) => bKeys.includes(key) && deepEqual(a[key], b[key]))
  }

  return false
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}
