import { useState, type Dispatch, type ReactNode, type SetStateAction } from 'react'
import { Link } from 'react-router-dom'

import { StatusDot } from '@/components/ui/status-dot'
import { Select } from '@/components/ui/select'

import { ColumnAdvancedFields } from '@/features/dataset-settings/components/ColumnAdvancedFields'
import { ColumnStatsLine } from '@/features/dataset-settings/components/ColumnStatsLine'
import type { DatasetSettingsRecord } from '@/features/dataset-settings/api'
import { columnKind, lookupProfilingColumn } from '@/features/dataset-settings/lib/profiling'
import {
  SECTION_KEYS,
  SECTION_LABELS,
  type DraftColumn,
  type DraftMetric,
  type GlossaryEntry,
  type SectionKey,
} from '@/features/dataset-settings/lib/semanticDirty'

// Re-exported so `DatasetSettingsPage.tsx` (and anything else importing the
// draft shapes from here today) keeps working — the canonical definitions
// now live in lib/semanticDirty.ts alongside the pure dirty-section diff
// that needs them.
export type {
  DraftColumn,
  DraftMetric,
  GlossaryEntry,
} from '@/features/dataset-settings/lib/semanticDirty'

const COLUMN_PREVIEW_COUNT = 4

export interface SemanticLayerTabProps {
  dataset: DatasetSettingsRecord
  draftColumns: DraftColumn[]
  setDraftColumns: Dispatch<SetStateAction<DraftColumn[]>>
  draftMetrics: DraftMetric[]
  setDraftMetrics: Dispatch<SetStateAction<DraftMetric[]>>
  tablePurpose: string
  setTablePurpose: Dispatch<SetStateAction<string>>
  tableBusinessContext: string
  setTableBusinessContext: Dispatch<SetStateAction<string>>
  tableGrain: string
  setTableGrain: Dispatch<SetStateAction<string>>
  tableCanonicalTimestamp: string
  setTableCanonicalTimestamp: Dispatch<SetStateAction<string>>
  tableNotes: string
  setTableNotes: Dispatch<SetStateAction<string>>
  glossaryEntries: GlossaryEntry[]
  setGlossaryEntries: Dispatch<SetStateAction<GlossaryEntry[]>>
  isSaving: boolean
  onSave: () => void
  dirtySections: SectionKey[]
  onDiscard: () => void
  continueConfigurationHref?: string | null
}

function readString(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function columnKey(column: DraftColumn, index: number): string {
  const name = readString(column.name)
  return name.length > 0 ? name : `column-${index}`
}

function readRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

type ProvenanceSummary = {
  version: string
  confidence: string
  freshness: string
  sources: string[]
  validationStatus: string
  nextActions: string[]
}

function readProvenanceSummary(layer: Record<string, unknown>): ProvenanceSummary | null {
  const table = readRecord(layer.table)
  const metadata = readRecord(table?.metadata)
  const validation = readRecord(layer.semantic_validation)
  if (!metadata && !validation) return null

  const provenance = Array.isArray(metadata?.provenance) ? metadata.provenance : []
  const sources = provenance
    .map((entry) => readString(readRecord(entry)?.source))
    .filter((source) => source.length > 0)
  const findings = Array.isArray(validation?.findings) ? validation.findings : []
  const nextActions = findings
    .map((finding) => readString(readRecord(finding)?.next_action))
    .filter((action) => action.length > 0)

  return {
    version: String(layer.version ?? 'unknown'),
    confidence: readString(metadata?.confidence) || 'unknown',
    freshness: readString(metadata?.freshness) || 'unknown',
    sources: [...new Set(sources)],
    validationStatus: readString(validation?.status) || 'not validated',
    nextActions: [...new Set(nextActions)],
  }
}

function statusDotStatus(value: string, passWord: string): 'positive' | 'muted' {
  return value.trim().toLowerCase() === passWord ? 'positive' : 'muted'
}

export function SemanticLayerTab({
  dataset,
  draftColumns,
  setDraftColumns,
  draftMetrics,
  setDraftMetrics,
  tablePurpose,
  setTablePurpose,
  tableBusinessContext,
  setTableBusinessContext,
  tableGrain,
  setTableGrain,
  tableCanonicalTimestamp,
  setTableCanonicalTimestamp,
  tableNotes,
  setTableNotes,
  glossaryEntries,
  setGlossaryEntries,
  isSaving,
  onSave,
  dirtySections = [],
  onDiscard = () => undefined,
  continueConfigurationHref = null,
}: SemanticLayerTabProps) {
  const canEdit = dataset.can_edit_semantic_layer
  const provenance = readProvenanceSummary(dataset.semantic_layer)
  const [section, setSection] = useState<SectionKey>('narrative')
  const [columnsExpanded, setColumnsExpanded] = useState(false)

  const columnsIsDirty = dirtySections.includes('columns')
  // A dirty column must never be hidden behind the collapse — since this
  // component only knows the columns *section* is dirty (not which row),
  // the safe rule is: any edit in flight forces full expansion.
  const showAllColumns = columnsExpanded || columnsIsDirty

  const sectionCounts: Record<SectionKey, number | null> = {
    narrative: null,
    metrics: draftMetrics.length,
    columns: draftColumns.length,
    glossary: glossaryEntries.length,
  }

  return (
    <div style={{ display: 'grid', gridTemplateColumns: '230px 1fr' }}>
      <div
        className="ds-inline-24"
        style={{
          padding: '18px 14px',
          display: 'flex',
          flexDirection: 'column',
          gap: 4,
        }}
      >
        <div className="ds-eyebrow" style={{ padding: '0 12px 8px' }}>
          Edit sections
        </div>
        {SECTION_KEYS.map((key) => (
          <SectionNavButton
            key={key}
            active={section === key}
            count={sectionCounts[key]}
            icon={SECTION_ICONS[key]}
            label={SECTION_LABELS[key]}
            onClick={() => setSection(key)}
          />
        ))}

        {provenance ? (
          <KnowledgeStatusCard
            continueConfigurationHref={continueConfigurationHref}
            provenance={provenance}
          />
        ) : null}
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', minWidth: 0 }}>
        <div
          style={{
            padding: '22px 24px',
            display: 'flex',
            flexDirection: 'column',
            gap: 18,
            minHeight: 420,
          }}
        >
          {section === 'narrative' ? (
            <NarrativeSection
              canEdit={canEdit}
              setTableBusinessContext={setTableBusinessContext}
              setTableCanonicalTimestamp={setTableCanonicalTimestamp}
              setTableGrain={setTableGrain}
              setTableNotes={setTableNotes}
              setTablePurpose={setTablePurpose}
              tableBusinessContext={tableBusinessContext}
              tableCanonicalTimestamp={tableCanonicalTimestamp}
              tableGrain={tableGrain}
              tableNotes={tableNotes}
              tablePurpose={tablePurpose}
            />
          ) : null}

          {section === 'metrics' ? (
            <MetricsSection
              canEdit={canEdit}
              draftMetrics={draftMetrics}
              setDraftMetrics={setDraftMetrics}
            />
          ) : null}

          {section === 'columns' ? (
            <ColumnsSection
              canEdit={canEdit}
              dataset={dataset}
              draftColumns={draftColumns}
              onShowAll={() => setColumnsExpanded(true)}
              setDraftColumns={setDraftColumns}
              showAll={showAllColumns}
            />
          ) : null}

          {section === 'glossary' ? (
            <GlossarySection
              canEdit={canEdit}
              glossaryEntries={glossaryEntries}
              setGlossaryEntries={setGlossaryEntries}
            />
          ) : null}
        </div>

        {canEdit ? (
          <SaveBar
            dirtySections={dirtySections}
            isSaving={isSaving}
            onDiscard={onDiscard}
            onSave={onSave}
          />
        ) : null}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Left rail
// ---------------------------------------------------------------------------

function SectionNavButton({
  active,
  count,
  icon,
  label,
  onClick,
}: {
  active: boolean
  count: number | null
  icon: ReactNode
  label: string
  onClick: () => void
}) {
  return (
    <button
      aria-pressed={active}
      className="ds-secnav"
      data-on={active ? '1' : '0'}
      onClick={onClick}
      type="button"
    >
      {icon}
      {label}
      {count !== null ? (
        <span aria-hidden="true" className="ds-secnav__n">
          {count}
        </span>
      ) : null}
    </button>
  )
}

function KnowledgeStatusCard({
  provenance,
  continueConfigurationHref,
}: {
  provenance: ProvenanceSummary
  continueConfigurationHref: string | null
}) {
  return (
    <section
      aria-label="Semantic knowledge status"
      className="ds-inline-25"
      style={{
        marginTop: 14,
        padding: 13,
        display: 'flex',
        flexDirection: 'column',
        gap: 9,
      }}
    >
      <div className="ds-eyebrow">Knowledge status</div>

      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <StatusDot status={statusDotStatus(provenance.confidence, 'high')} />
        <span  className="ds-inline-26">
          Confidence <b className="ds-inline-27">{provenance.confidence}</b>
        </span>
      </div>

      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <StatusDot status={statusDotStatus(provenance.validationStatus, 'passed')} />
        <span  className="ds-inline-28">
          Validation <b className="ds-inline-29">{provenance.validationStatus}</b>
        </span>
      </div>

      <div
        className="ds-inline-30"
        style={{
          paddingTop: 8,
        }}
      >
        Sources:{' '}
        <span  className="ds-inline-31">
          {provenance.sources.length > 0 ? provenance.sources.join(', ') : 'not recorded'}
        </span>
      </div>

      {provenance.nextActions.length > 0 ? (
        <div
          className="ds-inline-32"
          style={{
            paddingTop: 8,
          }}
        >
          <span className="ds-inline-33">Required next action: </span>
          {provenance.nextActions.join(' ')}
          {continueConfigurationHref !== null ? (
            <div style={{ marginTop: 8 }}>
              <Link
                className="ds-pillbtn ds-inline-34"
                style={{ height: 28, padding: '0 10px' }}
                to={continueConfigurationHref}
              >
                Continue configuration
              </Link>
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  )
}

// ---------------------------------------------------------------------------
// Table narrative
// ---------------------------------------------------------------------------

function NarrativeSection({
  canEdit,
  tablePurpose,
  setTablePurpose,
  tableBusinessContext,
  setTableBusinessContext,
  tableGrain,
  setTableGrain,
  tableCanonicalTimestamp,
  setTableCanonicalTimestamp,
  tableNotes,
  setTableNotes,
}: {
  canEdit: boolean
  tablePurpose: string
  setTablePurpose: Dispatch<SetStateAction<string>>
  tableBusinessContext: string
  setTableBusinessContext: Dispatch<SetStateAction<string>>
  tableGrain: string
  setTableGrain: Dispatch<SetStateAction<string>>
  tableCanonicalTimestamp: string
  setTableCanonicalTimestamp: Dispatch<SetStateAction<string>>
  tableNotes: string
  setTableNotes: Dispatch<SetStateAction<string>>
}) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      <SectionHeading
        help="What one row means and how stakeholders talk about it. The insight agent reads this first."
        title="Table narrative"
      />

      <label className="grid gap-2">
        <span className="ds-fld">Purpose</span>
        <textarea
          aria-label="Table purpose"
          className="ds-ta"
          disabled={!canEdit}
          onChange={(e) => setTablePurpose(e.target.value)}
          style={{ minHeight: 68 }}
          value={tablePurpose}
        />
      </label>

      <label className="grid gap-2">
        <span className="ds-fld">Business context</span>
        <textarea
          aria-label="Business context"
          className="ds-ta"
          disabled={!canEdit}
          onChange={(e) => setTableBusinessContext(e.target.value)}
          style={{ minHeight: 84 }}
          value={tableBusinessContext}
        />
      </label>

      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14 }}>
        <label className="grid gap-2">
          <span className="ds-fld">Grain</span>
          <input
            aria-label="Table grain"
            className="ds-in"
            disabled={!canEdit}
            onChange={(e) => setTableGrain(e.target.value)}
            placeholder="e.g. one row per order"
            value={tableGrain}
          />
        </label>

        <label className="grid gap-2">
          <span className="ds-fld">Canonical timestamp</span>
          <input
            aria-label="Canonical timestamp"
            className="ds-in ds-mono ds-inline-36"
            disabled={!canEdit}
            onChange={(e) => setTableCanonicalTimestamp(e.target.value)}
            placeholder="e.g. ordered_at"
            value={tableCanonicalTimestamp}
          />
        </label>
      </div>

      <label className="grid gap-2">
        <span className="ds-fld">Notes for insight agent</span>
        <textarea
          aria-label="Notes for insight agent"
          className="ds-ta"
          disabled={!canEdit}
          onChange={(e) => setTableNotes(e.target.value)}
          placeholder="Anything the agent should always keep in mind…"
          style={{ minHeight: 60 }}
          value={tableNotes}
        />
      </label>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Derived metrics
// ---------------------------------------------------------------------------

function MetricsSection({
  canEdit,
  draftMetrics,
  setDraftMetrics,
}: {
  canEdit: boolean
  draftMetrics: DraftMetric[]
  setDraftMetrics: Dispatch<SetStateAction<DraftMetric[]>>
}) {
  function updateAt(index: number, patch: Partial<DraftMetric>) {
    setDraftMetrics((current) =>
      current.map((entry, i) => (i === index ? { ...entry, ...patch } : entry)),
    )
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <SectionHeading
          help="Reusable aggregate expressions available to every report and dashboard."
          title="Derived metrics"
        />
        <div style={{ flex: 1 }} />
        {canEdit ? (
          <button
            className="ds-pillbtn"
            onClick={() =>
              setDraftMetrics((current) => [
                ...current,
                { name: '', expression_sql: '', format: 'integer' },
              ])
            }
            type="button"
          >
            <IconPlus />
            Add metric
          </button>
        ) : null}
      </div>

      {draftMetrics.length === 0 ? (
        <div className="border border-dashed border-[var(--rule)] bg-[var(--raised)] px-4 py-6 text-[length:var(--text-ui)] text-[var(--ink-soft)]">
          No derived metrics yet.
        </div>
      ) : (
        draftMetrics.map((metric, index) => (
          <article
            key={`metric-${index}`}
            className="ds-inline-37"
            style={{
              padding: '14px 16px',
              display: 'flex',
              flexDirection: 'column',
              gap: 11,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
              <input
                aria-label={`Metric name ${index + 1}`}
                className="ds-in ds-mono ds-inline-38"
                disabled={!canEdit}
                onChange={(e) => updateAt(index, { name: e.target.value })}
                placeholder="metric_name"
                style={{ height: 32, maxWidth: 220}}
                value={metric.name}
              />

              <Select
                aria-label={`Metric format ${index + 1}`}
                disabled={!canEdit}
                onValueChange={(format) =>
                  updateAt(index, { format: format as DraftMetric['format'] })
                }
                options={[
                  { value: 'integer', label: 'integer' },
                  { value: 'percent', label: 'percent' },
                  { value: 'ratio', label: 'ratio' },
                ]}
                value={metric.format}
              />

              <div style={{ flex: 1 }} />

              {canEdit ? (
                <button
                  aria-label={`Remove metric ${index + 1}`}
                  className="ds-iconbtn"
                  onClick={() =>
                    setDraftMetrics((current) => current.filter((_, i) => i !== index))
                  }
                  style={{ width: 26, height: 26 }}
                  type="button"
                >
                  <IconTrash />
                </button>
              ) : null}
            </div>

            <div  className="ds-inline-40">
              <textarea
                aria-label={`Metric expression ${index + 1}`}
                className="ds-mono ds-inline-41"
                disabled={!canEdit}
                onChange={(e) => updateAt(index, { expression_sql: e.target.value })}
                placeholder="SUM(clicks)::numeric / NULLIF(SUM(ftds), 0)"
                style={{
                  width: '100%',
                  boxSizing: 'border-box',
                  minHeight: 64,
                  resize: 'vertical',
                  padding: '10px 13px',
                }}
                value={metric.expression_sql}
              />
            </div>
          </article>
        ))
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Columns
// ---------------------------------------------------------------------------

function ColumnsSection({
  canEdit,
  dataset,
  draftColumns,
  setDraftColumns,
  showAll,
  onShowAll,
}: {
  canEdit: boolean
  dataset: DatasetSettingsRecord
  draftColumns: DraftColumn[]
  setDraftColumns: Dispatch<SetStateAction<DraftColumn[]>>
  showAll: boolean
  onShowAll: () => void
}) {
  const hasMore = draftColumns.length > COLUMN_PREVIEW_COUNT
  const visibleColumns = showAll ? draftColumns : draftColumns.slice(0, COLUMN_PREVIEW_COUNT)

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <SectionHeading
        help="Rewrite each description in business language — profiled stats are shown for reference."
        title="Columns"
      />

      {draftColumns.length === 0 ? (
        <div className="border border-dashed border-[var(--rule)] bg-[var(--raised)] px-4 py-6 text-[length:var(--text-ui)] text-[var(--ink-soft)]">
          No semantic columns yet.
        </div>
      ) : (
        <>
          {visibleColumns.map((column, index) => {
            const name = readString(column.name)
            const profiledCol = lookupProfilingColumn(dataset.profiling, name)
            const type = readString(column.type)
            return (
              <article
                key={columnKey(column, index)}
                className="ds-inline-42"
                style={{
                  padding: '15px 16px',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 11,
                }}
              >
                <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 10 }}>
                  <span className="ds-mono ds-inline-43">{name || `Column ${index + 1}`}</span>
                  {type ? (
                    <span className="ds-typebadge" data-t={columnKind(type)}>
                      {type}
                    </span>
                  ) : null}
                </div>

                {profiledCol ? <ColumnStatsLine column={profiledCol} /> : null}

                <label className="grid gap-2">
                  <span className="ds-fld ds-inline-44">Description</span>
                  <textarea
                    aria-label={`Description for ${name || `column ${index + 1}`}`}
                    className="ds-ta ds-inline-45"
                    disabled={!canEdit}
                    onChange={(e) => {
                      setDraftColumns((current) =>
                        current.map((entry, i) =>
                          i === index ? { ...entry, description: e.target.value } : entry,
                        ),
                      )
                    }}
                    style={{ minHeight: 46}}
                    value={readString(column.description)}
                  />
                </label>

                <label className="grid gap-2">
                  <span className="ds-fld ds-inline-46">Business context</span>
                  <textarea
                    aria-label={`Business context for ${name || `column ${index + 1}`}`}
                    className="ds-ta ds-inline-47"
                    disabled={!canEdit}
                    onChange={(e) => {
                      setDraftColumns((current) =>
                        current.map((entry, i) =>
                          i === index ? { ...entry, business_context: e.target.value } : entry,
                        ),
                      )
                    }}
                    style={{ minHeight: 46}}
                    value={readString(column.business_context)}
                  />
                </label>

                <ColumnAdvancedFields
                  canEdit={canEdit}
                  column={column}
                  onChange={(patch) => {
                    setDraftColumns((current) =>
                      current.map((entry, i) => (i === index ? { ...entry, ...patch } : entry)),
                    )
                  }}
                />
              </article>
            )
          })}

          {hasMore && !showAll ? (
            <button
              className="ds-pillbtn"
              onClick={onShowAll}
              style={{ alignSelf: 'flex-start' }}
              type="button"
            >
              Show all {draftColumns.length} columns
              <IconChevronDown />
            </button>
          ) : null}
        </>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Glossary
// ---------------------------------------------------------------------------

function GlossarySection({
  canEdit,
  glossaryEntries,
  setGlossaryEntries,
}: {
  canEdit: boolean
  glossaryEntries: GlossaryEntry[]
  setGlossaryEntries: Dispatch<SetStateAction<GlossaryEntry[]>>
}) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <SectionHeading
          help="Business terms the warehouse schema doesn't explain on its own."
          title="Glossary"
        />
        <div style={{ flex: 1 }} />
        {canEdit ? (
          <button
            className="ds-pillbtn"
            onClick={() =>
              setGlossaryEntries((current) => [...current, { term: '', definition: '' }])
            }
            type="button"
          >
            <IconPlus />
            Add term
          </button>
        ) : null}
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
        {glossaryEntries.map((entry, index) => (
          <div
            key={`glossary-${index}`}
            className="ds-inline-48"
            style={{
              padding: '14px 16px',
              display: 'grid',
              gridTemplateColumns: '150px 1fr',
              gap: 14,
              alignItems: 'start',
            }}
          >
            <input
              aria-label={`Glossary term ${index + 1}`}
              className="ds-in ds-mono ds-inline-49"
              disabled={!canEdit}
              onChange={(e) =>
                setGlossaryEntries((current) =>
                  current.map((currentEntry, i) =>
                    i === index ? { ...currentEntry, term: e.target.value } : currentEntry,
                  ),
                )
              }
              style={{ height: 36}}
              value={entry.term}
            />

            <textarea
              aria-label={`Glossary definition ${index + 1}`}
              className="ds-ta ds-inline-50"
              disabled={!canEdit}
              onChange={(e) =>
                setGlossaryEntries((current) =>
                  current.map((currentEntry, i) =>
                    i === index ? { ...currentEntry, definition: e.target.value } : currentEntry,
                  ),
                )
              }
              style={{ minHeight: 36, padding: '8px 12px' }}
              value={entry.definition}
            />
          </div>
        ))}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Shared bits: section heading, sticky save bar, icons
// ---------------------------------------------------------------------------

function SectionHeading({ title, help }: { title: string; help: string }) {
  return (
    <div>
      <h2  className="ds-inline-51" style={{ margin: 0 }}>
        {title}
      </h2>
      <div className="ds-help" style={{ marginTop: 3 }}>
        {help}
      </div>
    </div>
  )
}

function SaveBar({
  dirtySections,
  isSaving,
  onDiscard,
  onSave,
}: {
  dirtySections: SectionKey[]
  isSaving: boolean
  onDiscard: () => void
  onSave: () => void
}) {
  const isDirty = dirtySections.length > 0
  const dirtyLabel = dirtySections.map((key) => SECTION_LABELS[key]).join(', ')

  return (
    <div
      className="ds-inline-52"
      style={{
        position: 'sticky',
        bottom: 0,
        padding: '12px 24px',
        display: 'flex',
        alignItems: 'center',
        gap: 12,
      }}
    >
      <StatusDot className={isDirty ? 'bg-[var(--ink)]' : 'bg-[var(--muted)]'} />
      {isDirty ? (
        <span  className="ds-inline-53">
          Unsaved changes in <b className="ds-inline-54">{dirtyLabel}</b>
        </span>
      ) : (
        <span  className="ds-inline-55">No unsaved changes</span>
      )}

      <div style={{ flex: 1 }} />

      {isDirty ? (
        <button
          className="ds-pillbtn"
          disabled={isSaving}
          onClick={onDiscard}
          style={{ height: 36 }}
          type="button"
        >
          Discard
        </button>
      ) : null}

      <button
        className="dx-btn ds-save-button"
        data-inactive={isSaving || !isDirty ? '1' : '0'}
        disabled={isSaving || !isDirty}
        onClick={onSave}
        style={{ height: 36 }}
        type="button"
      >
        <IconCheck />
        {isSaving ? 'Saving…' : 'Save semantic layer'}
      </button>
    </div>
  )
}

function IconPlus() {
  return (
    <svg
      aria-hidden="true"
      fill="none"
      height="14"
      stroke="currentColor"
      strokeLinecap="round"
      strokeWidth="2"
      viewBox="0 0 24 24"
      width="14"
    >
      <path d="M12 5v14M5 12h14" />
    </svg>
  )
}

function IconTrash() {
  return (
    <svg
      aria-hidden="true"
      fill="none"
      height="12"
      stroke="currentColor"
      strokeLinecap="round"
      strokeWidth="2"
      viewBox="0 0 24 24"
      width="12"
    >
      <path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14" />
    </svg>
  )
}

function IconChevronDown() {
  return (
    <svg
      aria-hidden="true"
      fill="none"
      height="12"
      stroke="currentColor"
      strokeLinecap="round"
      strokeWidth="2.4"
      viewBox="0 0 24 24"
      width="12"
    >
      <path d="M6 9l6 6 6-6" />
    </svg>
  )
}

function IconCheck() {
  return (
    <svg
      aria-hidden="true"
      fill="none"
      height="14"
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
      strokeWidth="2.2"
      viewBox="0 0 24 24"
      width="14"
    >
      <path d="M5 12l5 5L20 6" />
    </svg>
  )
}

function IconNarrative() {
  return (
    <svg
      aria-hidden="true"
      fill="none"
      height="15"
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
      strokeWidth="1.8"
      viewBox="0 0 24 24"
      width="15"
    >
      <path d="M4 6h16M4 12h16M4 18h10" />
    </svg>
  )
}

function IconMetrics() {
  return (
    <svg
      aria-hidden="true"
      fill="none"
      height="15"
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
      strokeWidth="1.8"
      viewBox="0 0 24 24"
      width="15"
    >
      <path d="M4 19V5m5 14V9m5 10v-6m5 6V7" />
    </svg>
  )
}

function IconColumns() {
  return (
    <svg
      aria-hidden="true"
      fill="none"
      height="15"
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
      strokeWidth="1.8"
      viewBox="0 0 24 24"
      width="15"
    >
      <rect height="16" rx="2" width="18" x="3" y="4" />
      <path d="M9 4v16" />
    </svg>
  )
}

function IconGlossary() {
  return (
    <svg
      aria-hidden="true"
      fill="none"
      height="15"
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
      strokeWidth="1.8"
      viewBox="0 0 24 24"
      width="15"
    >
      <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
      <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
    </svg>
  )
}

const SECTION_ICONS: Record<SectionKey, ReactNode> = {
  narrative: <IconNarrative />,
  metrics: <IconMetrics />,
  columns: <IconColumns />,
  glossary: <IconGlossary />,
}
