import { preferChat, datasetTitle, qualifiedName } from '@/features/datasets/datasetIndex'
import { useCallback, useEffect, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'

import { Breadcrumbs } from '@/components/Breadcrumbs'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Panel } from '@/components/ui/panel'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import {
  acceptDrift,
  checkDrift,
  dismissDrift,
  getDrift,
  getDatasetSettings,
  patchSemanticLayer,
  type DatasetSettingsRecord,
  type DriftReport,
} from '@/features/dataset-settings/api'
import { AccessTab } from '@/features/dataset-settings/components/AccessTab'
import { SchemaTab } from '@/features/dataset-settings/components/SchemaTab'
import {
  SemanticLayerTab,
  type DraftColumn,
  type DraftMetric,
  type GlossaryEntry,
} from '@/features/dataset-settings/components/SemanticLayerTab'
import { DriftBanner } from '@/features/dataset-settings/DriftBanner'
import { IncompleteConfigurationBanner } from '@/features/dataset-settings/IncompleteConfigurationBanner'
import { formatRelativeTime } from '@/features/dataset-settings/lib/profiling'
import {
  computeDirtySections,
  type SemanticDraft,
} from '@/features/dataset-settings/lib/semanticDirty'
import { parseTab } from '@/features/dataset-settings/lib/tabs'
import { classifyLoadFailure, type LoadFailure } from '@/features/dataset-settings/loadFailure'
import { FileSourceSettings } from '@/features/imports/FileSourceSettings'
import { resolveDatasetPrimaryDestination, routePath } from '@/lib/routePolicy'
import { useCapabilities } from '@/lib/useCapabilities'

export function DatasetSettingsPage() {
  const { datasetId } = useParams<{ datasetId: string }>()
  return <Settings key={datasetId} datasetId={datasetId} />
}

function Settings({ datasetId }: { datasetId: string | undefined }) {
  const location = useLocation()
  const navigate = useNavigate()
  const { hasCapability } = useCapabilities()

  const [dataset, setDataset] = useState<DatasetSettingsRecord | null>(null)
  const [etag, setEtag] = useState<string | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [isSaving, setIsSaving] = useState(false)
  // `errorMessage` is now the SAVE/mutation channel only — it still carries the
  // 409 stale-etag conflict that "Reload and reapply" recovers from. The LOAD
  // path no longer writes to it; it owns `loadFailure` instead, so a failed
  // load can never again print a banner and a contradictory card at once.
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [loadFailure, setLoadFailure] = useState<LoadFailure | null>(null)
  const [reloadNonce, setReloadNonce] = useState(0)
  const [statusMessage, setStatusMessage] = useState<string | null>(null)
  const [pendingPatch, setPendingPatch] = useState<Record<string, unknown> | null>(null)
  const [tablePurpose, setTablePurpose] = useState('')
  const [tableBusinessContext, setTableBusinessContext] = useState('')
  const [tableGrain, setTableGrain] = useState('')
  const [tableCanonicalTimestamp, setTableCanonicalTimestamp] = useState('')
  const [tableNotes, setTableNotes] = useState('')
  const [draftColumns, setDraftColumns] = useState<DraftColumn[]>([])
  const [draftMetrics, setDraftMetrics] = useState<DraftMetric[]>([])
  const [glossaryEntries, setGlossaryEntries] = useState<GlossaryEntry[]>([])
  const [semanticBaseline, setSemanticBaseline] = useState<SemanticDraft | null>(null)
  const [driftReport, setDriftReport] = useState<DriftReport | null>(null)

  const [reviewing, setReviewing] = useState<'check' | 'review' | null>(null)
  const [reviewError, setReviewError] = useState<string | null>(null)
  // A history navigation during a check must not open an editor the result can replace.
  const activeTab = reviewing === 'check' ? 'schema' : parseTab(location.hash)

  const applyLoadedDataset = useCallback((nextDataset: DatasetSettingsRecord, nextEtag: string) => {
    setDataset(nextDataset)
    setEtag(nextEtag)
    const table = asRecord(nextDataset.semantic_layer.table)
    const columns = asRecordArray(nextDataset.semantic_layer.columns)
    const metrics = asMetricEntries(nextDataset.semantic_layer.metrics)
    const glossary = asGlossaryEntries(nextDataset.semantic_layer.glossary)

    const nextDraft: SemanticDraft = {
      tablePurpose: readString(table.purpose),
      tableBusinessContext: readString(table.business_context),
      tableGrain: readString(table.grain),
      tableCanonicalTimestamp: readString(table.canonical_timestamp),
      tableNotes: readString(nextDataset.semantic_layer.notes_for_insight_agent),
      draftColumns: columns,
      draftMetrics: metrics,
      glossaryEntries: glossary.length > 0 ? glossary : [{ term: '', definition: '' }],
    }

    setTablePurpose(nextDraft.tablePurpose)
    setTableBusinessContext(nextDraft.tableBusinessContext)
    setTableGrain(nextDraft.tableGrain)
    setTableCanonicalTimestamp(nextDraft.tableCanonicalTimestamp)
    setTableNotes(nextDraft.tableNotes)
    setDraftColumns(nextDraft.draftColumns)
    setDraftMetrics(nextDraft.draftMetrics)
    setGlossaryEntries(nextDraft.glossaryEntries)
    setSemanticBaseline(nextDraft)
  }, [])

  useEffect(() => {
    if (!datasetId) {
      return
    }

    let cancelled = false

    const timeoutId = window.setTimeout(() => {
      void (async () => {
        try {
          // A failed check must leave the rest of the settings accessible.
          const [loaded, drift] = await Promise.all([
            getDatasetSettings(datasetId),
            getDrift(datasetId).catch(() => null),
          ])
          if (!cancelled) {
            applyLoadedDataset(loaded.dataset, loaded.etag)
            setDriftReport(drift)
            setLoadFailure(null)
            if (!drift && loaded.dataset.can_edit_semantic_layer && !loaded.dataset.file_source) {
              setReviewError('Could not load the last schema check. Use Check for changes to try again.')
            }
            setErrorMessage(null)
            setStatusMessage(null)
            setPendingPatch(null)
          }
        } catch (error) {
          if (!cancelled) {
            setDataset(null)
            setLoadFailure(classifyLoadFailure(error))
          }
        } finally {
          if (!cancelled) {
            setIsLoading(false)
          }
        }
      })()
    }, 0)

    return () => {
      cancelled = true
      window.clearTimeout(timeoutId)
    }
    // `reloadNonce` is what makes Retry a real request rather than a state
    // reset: bumping it re-runs this effect from the top.
  }, [applyLoadedDataset, datasetId, reloadNonce])

  async function reviewSchema(action: 'check' | 'review', run: () => Promise<void>) {
    if (reviewing) return
    setReviewing(action)
    setReviewError(null)
    setStatusMessage(null)
    try {
      await run()
    } catch (error) {
      setReviewError(readErrorMessage(error, 'Could not review the source. Try again.'))
    } finally {
      setReviewing(null)
    }
  }

  async function handleCheckDrift() {
    if (!datasetId) return
    await reviewSchema('check', async () => {
      const next = await checkDrift(datasetId)
      const loaded = await getDatasetSettings(datasetId)
      applyLoadedDataset(loaded.dataset, loaded.etag)
      setDriftReport(next)
      if (!next.additive.length && !next.modifying.length && !next.destructive.length) {
        setStatusMessage('Source checked. No column changes need review.')
      }
    })
  }

  async function handleDismissDrift(column: string, change: string) {
    if (!datasetId || !driftReport) return
    await reviewSchema('review', async () => {
      const { checked_at } = driftReport
      const updated = await dismissDrift(datasetId, column, change, checked_at)
      setDataset(updated)
      const keep = (name: string) => name !== column
      setDriftReport({
        checked_at,
        additive: driftReport.additive.filter(keep),
        modifying: driftReport.modifying.filter(keep),
        destructive: driftReport.destructive.filter(keep),
      })
    })
  }

  async function handleAcceptDrift() {
    if (!datasetId || !driftReport) return
    await reviewSchema('review', async () => {
      const updated = await acceptDrift(datasetId, driftReport.checked_at)
      setDataset(updated)
      setDriftReport(null)
    })
  }

  async function handleSave() {
    if (!datasetId || !etag) {
      return
    }

    const patch = buildPatch()
    setIsSaving(true)

    try {
      const updated = await patchSemanticLayer(datasetId, patch, etag)
      applyLoadedDataset(updated.dataset, updated.etag)
      setPendingPatch(null)
      setErrorMessage(null)
      setStatusMessage('Semantic layer saved.')
    } catch (error) {
      setStatusMessage(null)
      if (hasStatus(error, 409)) {
        setPendingPatch(patch)
      }
      setErrorMessage(readErrorMessage(error, 'Unable to save semantic-layer settings.'))
    } finally {
      setIsSaving(false)
    }
  }

  async function handleReloadAndReapply() {
    if (!datasetId || pendingPatch === null) {
      return
    }

    setIsSaving(true)

    try {
      const fresh = await getDatasetSettings(datasetId)
      const updated = await patchSemanticLayer(datasetId, pendingPatch, fresh.etag)
      applyLoadedDataset(updated.dataset, updated.etag)
      setPendingPatch(null)
      setErrorMessage(null)
      setStatusMessage('Changes reloaded and reapplied.')
    } catch (error) {
      setStatusMessage(null)
      setErrorMessage(readErrorMessage(error, 'Unable to reload and reapply your edits.'))
    } finally {
      setIsSaving(false)
    }
  }

  function buildPatch(): Record<string, unknown> {
    return {
      table: {
        purpose: textOrNull(tablePurpose),
        business_context: textOrNull(tableBusinessContext),
        grain: textOrNull(tableGrain),
        canonical_timestamp: textOrNull(tableCanonicalTimestamp),
      },
      notes_for_insight_agent: textOrNull(tableNotes),
      columns: draftColumns.map((column) => ({
        ...column,
        description: textOrNull(readString(column.description)),
        business_context: textOrNull(readString(column.business_context)),
        role: textOrNull(readString(column.role)),
        unit: textOrNull(readString(column.unit)),
        currency: textOrNull(readString(column.currency)),
        nullable_meaning: textOrNull(readString(column.nullable_meaning)),
        confidence: textOrNull(readString(column.confidence)),
        stats_source: textOrNull(readString(column.stats_source)),
        synonyms: readStringArray(column.synonyms),
      })),
      metrics: draftMetrics.filter(
        (metric) => metric.name.trim().length > 0 && metric.expression_sql.trim().length > 0,
      ),
      glossary: glossaryEntries.reduce<Record<string, string>>((acc, entry) => {
        const term = entry.term.trim()
        const definition = entry.definition.trim()
        if (term && definition) {
          acc[term] = definition
        }
        return acc
      }, {}),
    }
  }

  function handleDiscard() {
    if (semanticBaseline === null) return
    setTablePurpose(semanticBaseline.tablePurpose)
    setTableBusinessContext(semanticBaseline.tableBusinessContext)
    setTableGrain(semanticBaseline.tableGrain)
    setTableCanonicalTimestamp(semanticBaseline.tableCanonicalTimestamp)
    setTableNotes(semanticBaseline.tableNotes)
    setDraftColumns(semanticBaseline.draftColumns)
    setDraftMetrics(semanticBaseline.draftMetrics)
    setGlossaryEntries(semanticBaseline.glossaryEntries)
    setErrorMessage(null)
    setPendingPatch(null)
    setStatusMessage(null)
  }

  const semanticDraft: SemanticDraft = {
    tablePurpose,
    tableBusinessContext,
    tableGrain,
    tableCanonicalTimestamp,
    tableNotes,
    draftColumns,
    draftMetrics,
    glossaryEntries,
  }
  const dirtySections = semanticBaseline
    ? computeDirtySections(semanticBaseline, semanticDraft)
    : []

  const canEdit = dataset?.can_edit_semantic_layer ?? false
  const schemaVersionLabel = dataset ? `Schema ${dataset.schema_version}` : 'Schema'
  const datasetLabel = dataset ? qualifiedName(dataset) : 'Dataset'

  // UX-006 Slice C item 2: the header's secondary action jumps off Settings
  // to wherever this role's primary destination actually is. We're already
  // on Settings, so that candidate is dropped — there's nothing to gain by
  // linking to the page you're standing on.
  const resolvedPrimary = dataset
    ? resolveDatasetPrimaryDestination(dataset.id, hasCapability, preferChat(dataset))
    : null
  const headerAction =
    resolvedPrimary && resolvedPrimary.key !== 'settings' ? resolvedPrimary : null

  // The tab chips only carry a count we can actually stand behind. Schema and
  // the layer version come off the loaded record; the Access count would mean
  // a second copy of AccessTab's member fetch, so that chip is left off rather
  // than guessed at.
  const profiling = dataset && 'row_count' in dataset.profiling ? dataset.profiling : null
  const columnCountLabel = profiling ? `${profiling.column_count} cols` : null
  const profiledAtLabel = profiling ? formatRelativeTime(profiling.profiled_at) : null

  const hasDrift =
    dataset?.can_edit_semantic_layer &&
    driftReport &&
    (driftReport.additive.length > 0 ||
      driftReport.modifying.length > 0 ||
      driftReport.destructive.length > 0)

  if (!datasetId) {
    return (
      <main aria-label="Dataset settings page" className="ds-page">
        <section className="ds-page__stack">
          <Banner className="ds-page-banner" variant="negative">
            Dataset id is required.
          </Banner>
        </section>
      </main>
    )
  }

  // A failed load has no title, no version pill, no tabs and no promise of a
  // "semantic layer editor" — because there is no dataset behind any of it.
  // The header is the part that used to lie loudest, so it is the part that
  // goes. Only the breadcrumb (pure navigation) and one panel survive.
  //
  // `dataset === null` after loading finished is unreachable given the current
  // API contract, but it is the state TypeScript needs a guard for anyway, and
  // "we could not load these settings, here is a retry" is the honest thing to
  // say about it — far better than the old "Dataset settings are unavailable."
  // dead end, which offered no action at all.
  const resolvedFailure: LoadFailure | null =
    loadFailure ??
    (!isLoading && dataset === null
      ? { kind: 'retryable', message: 'Unable to load semantic-layer settings.' }
      : null)

  if (resolvedFailure) {
    return (
      <main aria-label="Dataset settings page" className="ds-page">
        <section className="ds-page__stack">
          <Breadcrumbs />
          <LoadFailurePanel
            failure={resolvedFailure}
            onRetry={() => {
              setIsLoading(true)
              setLoadFailure(null)
              setReloadNonce((current) => current + 1)
            }}
          />
        </section>
      </main>
    )
  }

  return (
    <main aria-label="Dataset settings page" className="ds-page">
      <section className="ds-page__stack">
        <header className="flex flex-wrap items-start gap-5" style={{ flexShrink: 0 }}>
          <div className="min-w-0 flex-1 space-y-2">
            <Breadcrumbs
              labels={datasetId && dataset?.table_name ? { [datasetId]: datasetTitle(dataset) } : {}}
            />
            <div className="flex flex-wrap items-center gap-3">
              <h1 className="text-[length:var(--text-page)] font-[var(--text-page-weight)] tracking-[var(--text-page-tracking)]">
                {datasetLabel}
              </h1>
              <span className="dx-pill" data-tone="ghost">
                {schemaVersionLabel}
              </span>
              {!canEdit && dataset ? (
                <span className="dx-pill" data-tone="ghost">
                  Read-only
                </span>
              ) : null}
            </div>
            <p className="max-w-3xl text-[length:var(--text-ui)] text-[var(--muted)]">
              Schema reference, semantic layer editor, and access configuration for this dataset.
            </p>
          </div>
          {/* UX-006 Slice C item 2: we're already on Settings, so the button
              only ever offers a destination this role can actually reach —
              Chat when granted, Dashboards otherwise, and nothing at all
              once every remaining candidate is Settings itself. */}
          {canEdit && dataset && !dataset.file_source && dataset.engine !== 'file' && activeTab === 'schema' ? (
            <div className="flex flex-col items-end gap-1">
              <Button
                type="button"
                variant="outline"
                onClick={() => void handleCheckDrift()}
                disabled={reviewing !== null || isSaving || dirtySections.length > 0}
              >
                {reviewing === 'check' ? 'Checking source…' : 'Check for changes'}
              </Button>
              {dirtySections.length > 0 && (
                <span className="text-[length:var(--text-small)] text-[var(--muted)]">
                  Save or discard your edits first.
                </span>
              )}
            </div>
          ) : null}
          {headerAction && (
            <Link className="dx-btn" to={headerAction.path}>
              {headerAction.key === 'chat' && (
                <svg
                  aria-hidden="true"
                  fill="none"
                  height="15"
                  stroke="currentColor"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth="1.9"
                  viewBox="0 0 24 24"
                  width="15"
                >
                  <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
                </svg>
              )}
              {headerAction.key === 'chat' ? 'Open conversations' : 'Open reports'}
            </Link>
          )}
        </header>

        {dataset?.can_manage_access && dataset.file_source && (
          <FileSourceSettings key={dataset.id} datasetId={dataset.id} file={dataset.file_source} />
        )}

        {errorMessage ? (
          <Banner className="ds-page-banner" variant="negative">
            <div>{errorMessage}</div>
            {pendingPatch !== null ? (
              <div className="mt-3">
                <Button
                  onClick={() => void handleReloadAndReapply()}
                  type="button"
                  variant="outline"
                >
                  Reload and reapply
                </Button>
              </div>
            ) : null}
          </Banner>
        ) : null}

        {reviewError ? (
          <Banner className="ds-page-banner" variant="negative">{reviewError}</Banner>
        ) : null}

        {statusMessage ? (
          <Banner className="ds-page-banner" variant="positive">
            {statusMessage}
          </Banner>
        ) : null}

        {dataset !== null && !hasDrift && dataset.configurator_state !== 'ready' ? (
          <IncompleteConfigurationBanner
            canContinue={hasCapability('run_configurator')}
            href={routePath('datasetConfigure', { datasetId: dataset.id })}
          />
        ) : null}

        {hasDrift ? (
          <DriftBanner
            busy={reviewing !== null}
            needsConfiguration={dataset?.configurator_state !== 'ready'}
            onAccept={handleAcceptDrift}
            onDismiss={handleDismissDrift}
            report={driftReport!}
          />
        ) : null}

        {/* The comp's tabbed shell is a calm, hair-thin container: bg-[var(--raised)],
            border-[var(--rule)], 16px radius, and no ring shadow. The ring is the
            page's signature depth cue elsewhere, but here it competes with
            the tab underline and makes every inner box read heavier. */}
        <div className="ds-shell">
          {isLoading || dataset === null ? (
            <div className="px-8 py-16 text-center text-[length:var(--text-ui)] text-[var(--ink-soft)]">
              Loading dataset settings...
            </div>
          ) : (
            <Tabs
              className="ds-shell__tabs-root"
              value={activeTab}
              onValueChange={(next) => navigate({ hash: `#${next}` }, { replace: true })}
            >
              <div className="ds-shell__tablist border-b border-[var(--rule)] bg-[var(--raised)] px-6 pt-4">
                <TabsList className="flex h-auto items-center gap-6 bg-transparent p-0">
                  <TabsTrigger
                    className="ds-tab"
                    data-on={activeTab === 'schema' ? '1' : '0'}
                    value="schema"
                  >
                    Schema
                    {columnCountLabel ? (
                      <span className="ds-tab__c">{columnCountLabel}</span>
                    ) : null}
                  </TabsTrigger>
                  <TabsTrigger
                    className="ds-tab"
                    disabled={reviewing === 'check'}
                    data-on={activeTab === 'semantic' ? '1' : '0'}
                    value="semantic"
                  >
                    Semantic layer
                    <span className="ds-tab__c">{dataset.schema_version}</span>
                  </TabsTrigger>
                  <TabsTrigger
                    className="ds-tab"
                    disabled={reviewing === 'check'}
                    data-on={activeTab === 'access' ? '1' : '0'}
                    value="access"
                  >
                    Access
                  </TabsTrigger>
                  <div className="flex-1" />
                  {profiledAtLabel ? (
                    <span className="pb-3.5 text-[length:var(--text-meta)] font-[var(--text-meta-weight)] text-[var(--muted)]">
                      profiled {profiledAtLabel}
                    </span>
                  ) : null}
                </TabsList>
              </div>

              <div className="ds-shell__body ds-shell__body--scroll">
                <TabsContent className="mt-6" value="schema">
                  <SchemaTab key={driftReport?.checked_at} dataset={dataset} />
                </TabsContent>

                <TabsContent value="semantic">
                  <SemanticLayerTab
                    dataset={dataset}
                    draftColumns={draftColumns}
                    setDraftColumns={setDraftColumns}
                    draftMetrics={draftMetrics}
                    setDraftMetrics={setDraftMetrics}
                    tablePurpose={tablePurpose}
                    setTablePurpose={setTablePurpose}
                    tableBusinessContext={tableBusinessContext}
                    setTableBusinessContext={setTableBusinessContext}
                    tableGrain={tableGrain}
                    setTableGrain={setTableGrain}
                    tableCanonicalTimestamp={tableCanonicalTimestamp}
                    setTableCanonicalTimestamp={setTableCanonicalTimestamp}
                    tableNotes={tableNotes}
                    setTableNotes={setTableNotes}
                    glossaryEntries={glossaryEntries}
                    setGlossaryEntries={setGlossaryEntries}
                    isSaving={isSaving}
                    onSave={() => void handleSave()}
                    dirtySections={dirtySections}
                    onDiscard={handleDiscard}
                    continueConfigurationHref={
                      hasCapability('run_configurator') && dataset.configurator_state !== 'ready'
                        ? routePath('datasetConfigure', { datasetId: dataset.id })
                        : null
                    }
                  />
                </TabsContent>

                <TabsContent value="access">
                  <AccessTab dataset={dataset} />
                </TabsContent>
              </div>
            </Tabs>
          )}
        </div>
      </section>
    </main>
  )
}

/**
 * UX-007 Slice C item 2 — the single load-failure surface.
 *
 * One panel, one heading, one sentence saying what actually happened, and at
 * most one action — the one that can fix THIS failure. Retry appears for
 * `retryable` alone: offering it on a 403 or a malformed id would just invite
 * the reader to fail again identically.
 *
 * Deliberately NOT shared with `ConnectionDetailPage`'s panel, despite the
 * near-identical shape. That page's 403 means "this connection exists, it is
 * not yours"; a dataset 403 must not imply existence at all (the backend
 * answers 403 for a never-created id too, so a member cannot enumerate
 * datasets they were excluded from). Sharing the component would either share
 * the copy — a lie here — or fork it behind a prop, which is the same
 * duplication with an extra indirection. This duplication is the recorded
 * decision.
 */
function LoadFailurePanel({ failure, onRetry }: { failure: LoadFailure; onRetry: () => void }) {
  const { heading, body, action } = loadFailureCopy(failure)

  return (
    <Panel className="ds-load-failure px-6 py-8 md:px-8" role="alert">
      {/* On a failed load this panel IS the page — the header that carried the
          `h1` is gone — so the heading is an `h1`, as on `NotFoundScreen`. The
          size stays panel-scaled through the classes. */}
      <h1 className="text-[length:var(--text-title)] font-[var(--text-title-weight)] tracking-[var(--text-title-tracking)] text-[var(--ink)]">
        {heading}
      </h1>
      <p className="mt-2 max-w-[60ch] text-[length:var(--text-ui)] leading-[var(--text-ui-line)] text-[var(--ink-soft)]">
        {body}
      </p>
      {/* One weight for all five kinds. The link kinds used `dx-btn`, the
          terracotta primary CTA — but terracotta is precious (primary CTA and
          brand only, never on states), and the sibling terminal screens
          (`NotFoundScreen`, `ForbiddenRouteScreen`) use `--dark-surface`. An
          outline button on every kind also stops the panel from implying that
          "Go to datasets" is a more important act than "Retry". `asChild`
          keeps the link a real anchor. */}
      <div className="mt-5">
        {action.kind === 'retry' ? (
          <Button onClick={onRetry} type="button" variant="outline">
            Retry
          </Button>
        ) : (
          <Button asChild variant="outline">
            <Link to={action.to}>{action.label}</Link>
          </Button>
        )}
      </div>
    </Panel>
  )
}

type LoadFailureAction = { kind: 'retry' } | { kind: 'link'; to: string; label: string }

function loadFailureCopy(failure: LoadFailure): {
  heading: string
  body: string
  action: LoadFailureAction
} {
  // Every destination is named through `routePath`, never spelled as a
  // literal — a typo becomes a type error instead of a link to Not Found.
  const toDatasets: LoadFailureAction = {
    kind: 'link',
    to: routePath('datasets'),
    label: 'Go to datasets',
  }

  switch (failure.kind) {
    case 'forbidden':
      // Says nothing about whether the dataset exists. That silence is the
      // anti-enumeration property, not an omission.
      return {
        heading: "You don't have access to this dataset.",
        body: 'Ask an admin for access.',
        action: toDatasets,
      }
    case 'missing':
      // Not "it was deleted": `storage.datasets.get()` has no soft-delete
      // filter, so a 404 is not evidence of a deletion and we will not assert
      // one as fact.
      return {
        heading: "We couldn't find that dataset",
        body: 'The link may be out of date, or it may belong to a different workspace.',
        action: toDatasets,
      }
    case 'invalid':
      return {
        heading: "That isn't a dataset address",
        body: 'The id in this link is malformed. Check the link, or pick a dataset from the list.',
        action: toDatasets,
      }
    case 'session':
      return {
        heading: 'Your session has ended',
        body: 'Sign in again to continue.',
        action: { kind: 'link', to: routePath('login'), label: 'Sign in' },
      }
    case 'retryable':
      return {
        heading: "We couldn't load these settings",
        body: failure.message,
        action: { kind: 'retry' },
      }
  }
}

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value) ? { ...value } : {}
}

function asRecordArray(value: unknown): DraftColumn[] {
  return Array.isArray(value)
    ? value.filter(
        (entry): entry is DraftColumn =>
          typeof entry === 'object' && entry !== null && !Array.isArray(entry),
      )
    : []
}

function asMetricEntries(value: unknown): DraftMetric[] {
  if (!Array.isArray(value)) {
    return []
  }

  return value.flatMap((entry): DraftMetric[] => {
    if (typeof entry !== 'object' || entry === null || Array.isArray(entry)) {
      return []
    }
    const record = entry as Record<string, unknown>
    const format = readMetricFormat(record.format)
    if (format === null) {
      return []
    }
    return [
      {
        name: readString(record.name),
        expression_sql: readString(record.expression_sql),
        format,
      },
    ]
  })
}

function asGlossaryEntries(value: unknown): GlossaryEntry[] {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    return []
  }

  return Object.entries(value).map(([term, definition]) => ({
    term,
    definition: typeof definition === 'string' ? definition : '',
  }))
}

function readMetricFormat(value: unknown): DraftMetric['format'] | null {
  return value === 'integer' || value === 'percent' || value === 'ratio' ? value : null
}

function readString(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function readStringArray(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null
  const arr = value.filter((x): x is string => typeof x === 'string')
  return arr.length > 0 ? arr : null
}

function textOrNull(value: string): string | null {
  const trimmed = value.trim()
  return trimmed.length > 0 ? trimmed : null
}

function hasStatus(error: unknown, status: number): boolean {
  return typeof error === 'object' && error !== null && 'status' in error
    ? error.status === status
    : false
}

function readErrorMessage(error: unknown, fallback: string): string {
  return typeof error === 'object' &&
    error !== null &&
    'message' in error &&
    typeof error.message === 'string'
    ? error.message
    : fallback
}
