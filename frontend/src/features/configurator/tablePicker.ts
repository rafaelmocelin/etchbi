/**
 * Pure derivations behind the step 2 "browser + preview" split (screen 1e).
 * `Step2Table` and its preview panel stay presentational — every bit of
 * grouping / searching / formatting judgment lives here so it is unit
 * tested without rendering anything.
 *
 * `row_estimate` is `GREATEST(reltuples, 0)` from pg_class (see
 * `backend/semantic/profiler.py` / the `list-tables` contract). A fresh or
 * never-analyzed relation reports `0`, which is indistinguishable from a
 * truly empty table — so `0` is treated exactly like `null` everywhere here.
 * The one rule that matters: never claim a row count we don't actually have.
 */

export const ROW_COUNT_UNKNOWN_LABEL = 'row count unknown'

export interface RelationLike {
  schema_name: string
  table_name: string
  kind: 'table' | 'view'
  row_estimate: number | null
  existing_dataset_id: string | null
  existing_configurator_state: string | null
}

export interface SchemaGroup<T extends RelationLike = RelationLike> {
  schema: string
  relations: T[]
  /** e.g. "gold · 12 tables" or, while a search is active, "silver · 2 matches". */
  countLabel: string
}

// ---------------------------------------------------------------------------
// Search
// ---------------------------------------------------------------------------

/**
 * Case-insensitive match over the schema name, the relation name, and
 * `schema.table` typed together (so "gold.d" finds `gold.daily_conversion`).
 */
export function matchesTableSearch(relation: RelationLike, query: string): boolean {
  const trimmed = query.trim().toLowerCase()
  if (trimmed.length === 0) return true

  const schema = relation.schema_name.toLowerCase()
  const table = relation.table_name.toLowerCase()
  const combined = `${schema}.${table}`

  return schema.includes(trimmed) || table.includes(trimmed) || combined.includes(trimmed)
}

export function filterRelations<T extends RelationLike>(relations: T[], query: string): T[] {
  return relations.filter((relation) => matchesTableSearch(relation, query))
}

// ---------------------------------------------------------------------------
// Grouping
// ---------------------------------------------------------------------------

function countUnit(count: number, isFiltered: boolean): string {
  if (isFiltered) return count === 1 ? 'match' : 'matches'
  return count === 1 ? 'table' : 'tables'
}

/**
 * Groups the (already-filtered) relations by schema, schemas sorted
 * alphabetically, relations within a schema sorted by name. Each group
 * carries its own ready-to-render count label — "N tables" normally, "N
 * matches" once a search query narrows the list.
 */
export function groupRelationsBySchema<T extends RelationLike>(
  relations: T[],
  query: string,
): SchemaGroup<T>[] {
  const filtered = filterRelations(relations, query)
  const isFiltered = query.trim().length > 0

  const bySchema = new Map<string, T[]>()
  for (const relation of filtered) {
    const bucket = bySchema.get(relation.schema_name)
    if (bucket) {
      bucket.push(relation)
    } else {
      bySchema.set(relation.schema_name, [relation])
    }
  }

  return [...bySchema.keys()].sort((a, b) => a.localeCompare(b)).map((schema) => {
    const schemaRelations = [...(bySchema.get(schema) ?? [])].sort((a, b) =>
      a.table_name.localeCompare(b.table_name),
    )
    return {
      schema,
      relations: schemaRelations,
      countLabel: `${schema} · ${schemaRelations.length} ${countUnit(schemaRelations.length, isFiltered)}`,
    }
  })
}

/** Flattens schema groups back into selection order, for keyboard navigation. */
export function flattenSchemaGroups<T extends RelationLike>(groups: SchemaGroup<T>[]): T[] {
  return groups.flatMap((group) => group.relations)
}

// ---------------------------------------------------------------------------
// Row estimate formatting
// ---------------------------------------------------------------------------

/** `~86K` / `~7K` / `~1.2M` / `~412` — or `null` when the count is unknown. */
export function formatRowCount(rowEstimate: number | null): string | null {
  if (rowEstimate === null || rowEstimate === 0) return null
  if (rowEstimate < 1_000) return `~${rowEstimate}`
  if (rowEstimate < 1_000_000) return `~${Math.round(rowEstimate / 1_000)}K`

  const millions = Math.round((rowEstimate / 1_000_000) * 10) / 10
  return `~${Number.isInteger(millions) ? millions.toFixed(0) : millions.toFixed(1)}M`
}

/** Browser-row subtitle: "~86K rows" or the honest "row count unknown". */
export function relationRowSubtitle(rowEstimate: number | null): string {
  const compact = formatRowCount(rowEstimate)
  return compact === null ? ROW_COUNT_UNKNOWN_LABEL : `${compact} rows`
}

/**
 * Preview-panel header line: "Table · 13 columns · ~86K rows". `columnCount`
 * is `null` before the preview has loaded — the column segment is simply
 * omitted rather than guessed.
 */
export function previewHeaderLine(
  kind: 'table' | 'view',
  columnCount: number | null,
  rowEstimate: number | null,
): string {
  const segments = [kind === 'view' ? 'View' : 'Table']
  if (columnCount !== null) {
    segments.push(`${columnCount} ${columnCount === 1 ? 'column' : 'columns'}`)
  }
  segments.push(relationRowSubtitle(rowEstimate))
  return segments.join(' · ')
}

/** "Sample — 5 of ~86K rows", degrading to "Sample — 5 of an unknown total". */
export function sampleCaptionLine(sampleRowCount: number, rowEstimate: number | null): string {
  const compact = formatRowCount(rowEstimate)
  const totalLabel = compact === null ? 'an unknown total' : `${compact} rows`
  return `Sample — ${sampleRowCount} of ${totalLabel}`
}

// ---------------------------------------------------------------------------
// In-use
// ---------------------------------------------------------------------------

/** "in use" when a live Dataset already backs this relation, else `null`. */
export function relationInUsePillLabel(relation: RelationLike): string | null {
  return relation.existing_dataset_id !== null ? 'in use' : null
}

export type ExistingRelationAction = 'profile' | 'continue' | 'open'

/**
 * Step 2's primary action for the highlighted relation.
 * A live Dataset that is not `ready` must Continue, not Chat — Chat is not
 * how you finish configuration, and "already configured" would be a lie.
 */
export function existingRelationAction(relation: RelationLike | null): ExistingRelationAction {
  if (relation === null || relation.existing_dataset_id === null) return 'profile'
  if (relation.existing_configurator_state === 'ready') return 'open'
  return 'continue'
}

export function existingRelationFooter(action: ExistingRelationAction): string {
  if (action === 'profile') {
    return 'Setup reads the schema and summary statistics. The workspace model may also see sample values.'
  }
  if (action === 'continue') {
    return 'This table is still being configured.'
  }
  return 'This table is already configured — profiling it again would only report the conflict.'
}

// ---------------------------------------------------------------------------
// Column-chip capping
// ---------------------------------------------------------------------------

export interface CappedColumns<T> {
  visible: T[]
  remaining: number
}

/** First `max` columns to render inline, plus how many are hidden behind "+N more". */
export function capColumnsForDisplay<T>(columns: T[], max = 7): CappedColumns<T> {
  if (columns.length <= max) return { visible: columns, remaining: 0 }
  return { visible: columns.slice(0, max), remaining: columns.length - max }
}

// ---------------------------------------------------------------------------
// Sample row formatting
// ---------------------------------------------------------------------------

/** Renders one JSON-safe sample-row cell value (from `backend/shared/jsonable.py`). */
export function formatSampleValue(value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'number') return value.toLocaleString()
  if (typeof value === 'boolean') return value ? 'true' : 'false'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}
