/**
 * Defensive extractor over the free-form `semantic_layer` JSON blob
 * (`Record<string, unknown>` on the wire — see `DatasetRecord`). Pulls the
 * handful of fields the "dataset ready" summary renders (grain, purpose,
 * canonical timestamp, measure/dimension columns, assumptions) without ever
 * throwing on malformed or partial data — the semantic layer is agent-authored
 * and forward-compatible, so shape drift is expected, not exceptional.
 *
 * Field paths mirror `backend/semantic/schema.py::SemanticLayerV1`:
 *   table.grain / table.purpose / table.business_context / table.canonical_timestamp
 *   table.default_filters[].sql / table.default_filters[].rationale
 *   columns[]: { name, role }
 *   assumptions[]: string (not yet in the Pydantic model — forward-compatible)
 */

export interface SemanticColumnSummary {
  name: string
  role: string
}

export interface SemanticDefaultFilterSummary {
  sql: string | null
  rationale: string | null
}

export interface SemanticSummary {
  grain: string | null
  purpose: string | null
  canonicalTimestamp: string | null
  measures: SemanticColumnSummary[]
  dimensions: SemanticColumnSummary[]
  assumptions: string[]
  defaultFilters: SemanticDefaultFilterSummary[]
}

const EMPTY_SUMMARY: SemanticSummary = {
  grain: null,
  purpose: null,
  canonicalTimestamp: null,
  measures: [],
  dimensions: [],
  assumptions: [],
  defaultFilters: [],
}

export function readSemanticSummary(
  layer: Record<string, unknown> | null | undefined,
): SemanticSummary {
  if (!isRecord(layer)) return EMPTY_SUMMARY

  const table = isRecord(layer.table) ? layer.table : undefined
  const grain = readString(table?.grain)
  const purpose = readString(table?.purpose) ?? readString(table?.business_context)
  const canonicalTimestamp = readString(table?.canonical_timestamp)

  const columns = readColumns(layer.columns)
  const measures = columns.filter((column) => column.role === 'measure')
  // The skill's role vocabulary keeps `status` separate from `dimension`, but
  // for the summary both are things you group and filter by.
  const dimensions = columns.filter(
    (column) => column.role === 'dimension' || column.role === 'status',
  )

  const assumptions = Array.isArray(layer.assumptions)
    ? layer.assumptions.filter(
        (item): item is string => typeof item === 'string' && item.trim().length > 0,
      )
    : []
  const defaultFilters = readDefaultFilters(table?.default_filters)

  return { grain, purpose, canonicalTimestamp, measures, dimensions, assumptions, defaultFilters }
}

function readDefaultFilters(value: unknown): SemanticDefaultFilterSummary[] {
  if (!Array.isArray(value)) return []

  return value.filter(isRecord).reduce<SemanticDefaultFilterSummary[]>((acc, entry) => {
    const sql = readString(entry.sql)
    const rationale = readString(entry.rationale)
    if (sql === null && rationale === null) return acc
    acc.push({ sql, rationale })
    return acc
  }, [])
}

function readColumns(value: unknown): SemanticColumnSummary[] {
  if (!Array.isArray(value)) return []

  return value.filter(isRecord).reduce<SemanticColumnSummary[]>((acc, entry) => {
    const name = readString(entry.name)
    if (name === null) return acc
    acc.push({ name, role: readString(entry.role) ?? '' })
    return acc
  }, [])
}

function readString(value: unknown): string | null {
  return typeof value === 'string' && value.trim().length > 0 ? value : null
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}
