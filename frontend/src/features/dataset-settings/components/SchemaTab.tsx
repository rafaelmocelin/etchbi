import { useEffect, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'

import { SampleRowsPreview } from '@/features/dataset-settings/components/SampleRowsPreview'
import {
  SchemaColumnsTable,
  type SchemaColumnRow,
} from '@/features/dataset-settings/components/SchemaColumnsTable'
import {
  getDatasetSchema,
  type DatasetSchemaColumn,
  type DatasetSettingsRecord,
  type ProfilingData,
} from '@/features/dataset-settings/api'
import { computeCompleteness } from '@/features/dataset-settings/lib/profiling'
import { routePath } from '@/lib/routePolicy'

type FetchState =
  | { status: 'loading' }
  | { status: 'ok'; columns: DatasetSchemaColumn[] }
  | { status: 'error'; message: string }

export function SchemaTab({ dataset }: { dataset: DatasetSettingsRecord }) {
  const [fetchState, setFetchState] = useState<FetchState>({ status: 'loading' })
  // Track the last fetched key to reset loading state in the render phase
  // rather than calling setState synchronously inside an effect.
  const [fetchKey, setFetchKey] = useState(`${dataset.id}:${dataset.connection_id}`)
  const currentKey = `${dataset.id}:${dataset.connection_id}`
  if (currentKey !== fetchKey) {
    setFetchKey(currentKey)
    setFetchState({ status: 'loading' })
  }

  useEffect(() => {
    let cancelled = false
    getDatasetSchema(dataset.id)
      .then((cols) => {
        if (!cancelled) setFetchState({ status: 'ok', columns: cols })
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          const msg = err instanceof Error ? err.message : 'Unable to reach the database.'
          setFetchState({ status: 'error', message: msg })
        }
      })
    return () => {
      cancelled = true
    }
  }, [dataset.id, dataset.connection_id])

  const profiling = dataset.profiling
  const hasProfilingStats = 'row_count' in profiling
  const typed = hasProfilingStats ? (profiling as ProfilingData) : null

  // Build a lookup from column name → profiling stats for the overlay
  const profilingByName = new Map((typed?.columns ?? []).map((c) => [c.name, c]))

  // Merge live schema columns with profiling stats where available
  const columnRows: SchemaColumnRow[] =
    fetchState.status === 'ok'
      ? fetchState.columns.map((col) => {
          const ps = profilingByName.get(col.name)
          return {
            name: col.name,
            data_type: col.data_type,
            nullable_fraction: ps?.nullable_fraction ?? null,
            n_distinct: ps?.n_distinct ?? null,
            top_values: ps?.top_values ?? [],
            min_value: ps?.min_value ?? null,
            max_value: ps?.max_value ?? null,
          }
        })
      : []

  const grain = readGrain(dataset.semantic_layer)
  const starterQuestions = dataset.starter_questions ?? []
  const columnsCountLabel = typed
    ? `${columnRows.length} profiled`
    : 'Profiling stats unavailable — showing live types only'

  return (
    <div className="ds-schema">
      {typed ? <ProfiledFactsStrip grain={grain} typed={typed} /> : null}

      {starterQuestions.length > 0 ? (
        <StarterQuestions datasetId={dataset.id} questions={starterQuestions} />
      ) : null}

      {fetchState.status === 'loading' ? (
        <div className="border border-[var(--rule)] bg-[var(--raised)] p-5">
          <div className="flex items-center gap-3 text-[length:var(--text-ui)] text-[var(--ink-soft)]">
            <span className="inline-flex gap-1">
              <span className="animate-pulse">·</span>
              <span className="animate-pulse delay-75">·</span>
              <span className="animate-pulse delay-150">·</span>
            </span>
            Loading live schema…
          </div>
        </div>
      ) : fetchState.status === 'error' ? (
        <div className="border border-[var(--rule)] bg-[var(--raised)] px-6 py-8 text-center">
          <p className="text-[length:var(--text-ui)] font-[var(--text-medium-weight)] text-[var(--ink)]">
            Could not load schema
          </p>
          <p className="mt-1 text-[length:var(--text-meta)] text-[var(--ink-soft)]">
            {fetchState.message}
          </p>
        </div>
      ) : columnRows.length === 0 ? (
        <div className="border-t border-[var(--rule)] px-6 py-12 text-center text-[length:var(--text-ui)] text-[var(--ink-soft)]">
          No columns found for this table.
        </div>
      ) : (
        <>
          <SchemaColumnsTable columns={columnRows} countLabel={columnsCountLabel} />

          {typed && typed.sample_rows.length > 0 ? (
            <SampleRowsPreview sampleRows={typed.sample_rows} profiledColumns={typed.columns} />
          ) : null}
        </>
      )}
    </div>
  )
}

function ProfiledFactsStrip({ typed, grain }: { typed: ProfilingData; grain: string | null }) {
  const completeness = computeCompleteness(typed.columns)

  return (
    <div
      className="ds-inline-12"
      style={{
        display: 'grid',
        gridTemplateColumns: 'repeat(4, 1fr)',
        gap: 24,
        overflow: 'visible',
      }}
    >
      <FactCell label="Rows">
        <div className="figures ds-inline-13">{typed.row_count.toLocaleString()}</div>
      </FactCell>

      <FactCell label="Columns">
        <div className="figures ds-inline-14">{typed.column_count}</div>
      </FactCell>

      <FactCell label="Completeness">
        <div className="figures ds-inline-15">
          {completeness.pct}%
          <span  className="ds-inline-16" style={{ marginLeft: 6 }}>
            {completeness.label}
          </span>
        </div>
      </FactCell>

      <FactCell label="Grain">
        <div
          className="ds-factscroll ds-inline-17"
          data-filled={grain ? '1' : '0'}
          style={{ marginTop: 2, textWrap: 'pretty' }}
        >
          {grain ?? '—'}
        </div>
      </FactCell>
    </div>
  )
}

function FactCell({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div  className="ds-inline-18" style={{ padding: 0 }}>
      <div className="ds-eyebrow" style={{ marginBottom: 5 }}>
        {label}
      </div>
      {children}
    </div>
  )
}

function StarterQuestions({ datasetId, questions }: { datasetId: string; questions: string[] }) {
  return (
    <div  className="ds-inline-19" style={{ overflow: 'hidden' }}>
      <div style={{ padding: '13px 18px', display: 'flex', alignItems: 'center', gap: 10 }}>
        <span className="ds-inline-20">Starter questions</span>
        <span className="ds-inline-21">generated from the profile — click one to open chat</span>
      </div>
      {questions.map((question) => (
        <Link
          className="ds-qrow ds-inline-22"
          key={question}
          to={`${routePath('datasetChat', { datasetId })}?q=${encodeURIComponent(question)}`}
        >
          <svg
            aria-hidden="true"
            fill="none"
            height={14}
            stroke="var(--muted)"
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={2}
            style={{ flexShrink: 0 }}
            viewBox="0 0 24 24"
            width={14}
          >
            <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
          </svg>
          <span className="ds-inline-23" style={{ flex: 1 }}>
            {question}
          </span>
          <svg
            aria-hidden="true"
            fill="none"
            height={13}
            stroke="var(--muted)"
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={2.2}
            style={{ flexShrink: 0 }}
            viewBox="0 0 24 24"
            width={13}
          >
            <path d="M5 12h14M13 6l6 6-6 6" />
          </svg>
        </Link>
      ))}
    </div>
  )
}

/**
 * Defensive read of `semantic_layer.table.grain` — mirrors the same field
 * DatasetSettingsPage reads for the editable "Table grain" input, kept local
 * here rather than shared to avoid a cross-feature dependency for one field.
 */
function readGrain(semanticLayer: Record<string, unknown>): string | null {
  const table = semanticLayer.table
  if (typeof table !== 'object' || table === null || Array.isArray(table)) return null
  const grain = (table as Record<string, unknown>).grain
  return typeof grain === 'string' && grain.trim().length > 0 ? grain : null
}
