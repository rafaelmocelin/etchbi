import { ModelSetupHint } from '@/components/ModelSetupHint'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'

import { Breadcrumbs } from '@/components/Breadcrumbs'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { useDatasetContext } from '@/lib/useDatasetContext'
import { routePath } from '@/lib/routePolicy'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { useCapabilities } from '@/lib/useCapabilities'

import { DashboardThumb, DraftThumb } from './DashboardThumb'
import type { Dashboard, DashboardDatasetSummary } from './api'
import {
  DashboardsApiError,
  getDashboardDataset,
  listDashboards,
  openReportConversation,
  restoreDashboard,
  setDashboardArchived,
  softDeleteDashboard,
  updateDashboard,
} from './api'
import {
  analysisTestMode,
  ordinaryAnalysisBlockMessage,
} from '@/lib/analysisReadiness'

interface DashboardsListPageProps {
  workspaceId: string
}

type Segment = 'all' | 'reports' | 'drafts'
type LifecycleMode = 'active' | 'archived' | 'trash'
type SortMode = 'recent' | 'title' | 'newest'
type DashboardLoadState =
  | { scope: string; status: 'loading' }
  | { scope: string; status: 'loaded'; dashboards: Dashboard[] }
  | { scope: string; status: 'forbidden' }
  | { scope: string; status: 'error' }

const SORT_LABELS: Record<SortMode, string> = {
  recent: 'Recently edited',
  title: 'Title A–Z',
  newest: 'Newest created',
}

const DRAFT_TITLES = new Set(['new dashboard', 'untitled dashboard', 'untitled report', 'untitled'])

function isDraftTitle(title: string): boolean {
  return DRAFT_TITLES.has(title.trim().toLowerCase())
}

// Heuristic for "this title looks like it was lifted verbatim from a chat
// goal" — long, or opens with an imperative verb an agent would use.
function looksGoalDerived(title: string): boolean {
  return title.length >= 45 || /^(turn|create|build|make|show|give|add)\b/i.test(title)
}

function tileCountOf(d: Dashboard): number {
  if (typeof d.tile_count === 'number') return d.tile_count
  return d.layout.filter((item) => (item as { item_type?: string }).item_type !== 'decoration').length
}

function lastEditedOf(d: Dashboard): string {
  return d.last_edited_at ?? d.created_at
}

function tilePreviewsOf(d: Dashboard) {
  return d.tile_previews ?? []
}

// 'dataset' is the creation default (migration 0015), so only an explicit
// widening to workspace visibility reads as "Shared".
function isShared(d: Dashboard): boolean {
  return d.visibility === 'workspace'
}

function formatRelativeTime(iso: string, now: Date = new Date()): string {
  const then = new Date(iso).getTime()
  if (Number.isNaN(then)) return ''
  const diffMin = Math.max(0, Math.round((now.getTime() - then) / 60_000))
  if (diffMin < 1) return 'just now'
  if (diffMin < 60) return `${diffMin}m ago`
  const diffHr = Math.round(diffMin / 60)
  if (diffHr < 24) return `${diffHr}h ago`
  const diffDay = Math.round(diffHr / 24)
  return `${diffDay}d ago`
}

function sortDashboards(items: Dashboard[], mode: SortMode): Dashboard[] {
  const copy = [...items]
  switch (mode) {
    case 'title':
      copy.sort((a, b) => a.title.localeCompare(b.title, undefined, { sensitivity: 'base' }))
      break
    case 'newest':
      copy.sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime())
      break
    case 'recent':
    default:
      copy.sort(
        (a, b) => new Date(lastEditedOf(b)).getTime() - new Date(lastEditedOf(a)).getTime(),
      )
      break
  }
  return copy
}

function pluralize(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? '' : 's'}`
}

// ─── Icons (inline, matching the design comp) ────────────────────────────────

function IconPlus() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
      <path d="M12 5v14M5 12h14" />
    </svg>
  )
}
function IconSearch() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--muted)" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
      <circle cx="11" cy="11" r="7" />
      <path d="M21 21l-4-4" />
    </svg>
  )
}
function IconChevronDown() {
  return (
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden="true">
      <path d="M6 9l6 6 6-6" />
    </svg>
  )
}
function IconKebab() {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
      <circle cx="5" cy="12" r="1.4" />
      <circle cx="12" cy="12" r="1.4" />
      <circle cx="19" cy="12" r="1.4" />
    </svg>
  )
}
function IconPencil() {
  return (
    <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
      <path d="M12 20h9" />
      <path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z" />
    </svg>
  )
}
function IconLock() {
  return (
    <svg width="9" height="9" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden="true">
      <path d="M17 8a5 5 0 0 0-10 0v3H5v9h14v-9h-2z" />
    </svg>
  )
}
function IconBroom() {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
      <path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14" />
    </svg>
  )
}
export function DashboardsListPage({ workspaceId }: DashboardsListPageProps) {
  const location = useLocation()
  const { authorizationVersion = 'legacy' } = useCapabilities()
  return (
    <DashboardsListScope
      key={`${workspaceId}:${authorizationVersion}:${location.key}`}
      workspaceId={workspaceId}
      authorizationVersion={authorizationVersion}
    />
  )
}

function DashboardsListScope({
  workspaceId,
  authorizationVersion,
}: DashboardsListPageProps & { authorizationVersion: string }) {
  const { datasetId } = useParams<{ datasetId: string }>()
  // Supplies the Dataset's human name to the breadcrumb; without it the crumb
  // renders a bare UUID (found by driving the real UI).
  const datasetContext = useDatasetContext()
  const navigate = useNavigate()
  const { hasCapability } = useCapabilities()
  const canEditDashboards = hasCapability('dashboard_edit')
  const canViewTrash = hasCapability('view_trace')
  const [lifecycleMode, setLifecycleMode] = useState<LifecycleMode>('active')
  const loadScope = `${workspaceId}:${datasetId ?? ''}:${authorizationVersion}:${lifecycleMode}`
  const [loadState, setLoadState] = useState<DashboardLoadState>({
    scope: loadScope,
    status: 'loading',
  })
  const [mutationError, setMutationError] = useState<{
    scope: string
    message: string
  } | null>(null)

  const [search, setSearch] = useState('')
  const [segment, setSegment] = useState<Segment>('all')
  const [sortMode, setSortMode] = useState<SortMode>('recent')

  const [renamingId, setRenamingId] = useState<string | null>(null)
  const [renameValue, setRenameValue] = useState('')

  const [cleanupConfirming, setCleanupConfirming] = useState(false)
  const [cleanupBusy, setCleanupBusy] = useState(false)
  const [summary, setSummary] = useState<{ scope: string; data: DashboardDatasetSummary } | null>(null)
  const datasetSummary = summary?.scope === loadScope ? summary.data : null
  const renameTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const mutationGenerationRef = useRef(0)

  const isCurrentLoad = loadState.scope === loadScope
  const dashboards =
    isCurrentLoad && loadState.status === 'loaded'
      ? loadState.dashboards
      : null
  const noAccess = isCurrentLoad && loadState.status === 'forbidden'
  const error =
    isCurrentLoad && loadState.status === 'error'
      ? 'Could not load reports.'
      : mutationError?.scope === loadScope
        ? mutationError.message
        : null
  const canMutateDashboards =
    canEditDashboards && isCurrentLoad && loadState.status === 'loaded'
  const analysisBlocked = ordinaryAnalysisBlockMessage(
    datasetSummary?.analysis_readiness,
  )
  const analysisTestNotice = analysisTestMode(datasetSummary?.analysis_readiness)
  const chatAccess = hasCapability('chat_dataset') && datasetContext?.canChat === true
  const canAuthor = canEditDashboards && chatAccess && !!datasetSummary && !datasetSummary.model_setup
  const canStartReport = canMutateDashboards && canAuthor && !analysisBlocked && lifecycleMode === 'active'

  useEffect(() => {
    if (!datasetId) return
    let cancelled = false

    void listDashboards(
      workspaceId,
      datasetId,
      lifecycleMode === 'active'
        ? undefined
        : { includeDeleted: lifecycleMode === 'trash', includeArchived: lifecycleMode === 'archived' },
    )
      .then((loaded) => {
        if (cancelled) return
        setRenamingId(null)
        setCleanupBusy(false)
        setCleanupConfirming(false)
        setLoadState({
          scope: loadScope,
          status: 'loaded',
          dashboards: loaded.filter((item) =>
            lifecycleMode === 'trash'
              ? Boolean(item.soft_deleted_at)
              : lifecycleMode === 'archived'
                ? Boolean(item.archived_at) && !item.soft_deleted_at
                : !item.soft_deleted_at && !item.archived_at,
          ),
        })
      })
      .catch((loadError: unknown) => {
        if (cancelled) return
        setRenamingId(null)
        setCleanupBusy(false)
        setCleanupConfirming(false)
        if (loadError instanceof DashboardsApiError && loadError.status === 403) {
          setLoadState({ scope: loadScope, status: 'forbidden' })
          return
        }
        setLoadState({ scope: loadScope, status: 'error' })
      })

    return () => {
      cancelled = true
    }
  }, [workspaceId, datasetId, loadScope, lifecycleMode])

  useEffect(() => {
    if (!datasetId) return
    let cancelled = false
    void getDashboardDataset(workspaceId, datasetId)
      .then((loaded) => {
        if (!cancelled) setSummary({ scope: loadScope, data: loaded })
      })
      .catch(() => {
        if (!cancelled) setSummary(null)
      })
    return () => {
      cancelled = true
    }
  }, [workspaceId, datasetId, loadScope])

  /* Capability loss intentionally retires a controlled mutation UI. This is
     lifecycle state synchronization, not derived render state. */
  /* eslint-disable react-hooks/set-state-in-effect */
  useLayoutEffect(() => {
    mutationGenerationRef.current += 1
    if (renameTimerRef.current) {
      clearTimeout(renameTimerRef.current)
      renameTimerRef.current = null
    }
    setRenamingId(null)
    setCleanupBusy(false)
    setCleanupConfirming(false)
    return () => {
      mutationGenerationRef.current += 1
    }
  }, [canMutateDashboards, loadScope])
  /* eslint-enable react-hooks/set-state-in-effect */

  useEffect(() => {
    return () => {
      if (renameTimerRef.current) clearTimeout(renameTimerRef.current)
    }
  }, [])

  function updateLoadedDashboards(update: (current: Dashboard[]) => Dashboard[]) {
    setLoadState((current) =>
      current.scope === loadScope && current.status === 'loaded'
        ? { ...current, dashboards: update(current.dashboards) }
        : current,
    )
  }

  function reportMutationError(message: string) {
    setMutationError({ scope: loadScope, message })
  }

  const now = new Date()

  const reportsAll = useMemo(
    () => (dashboards ?? []).filter((d) => !isDraftTitle(d.title)),
    [dashboards],
  )
  const draftsAll = useMemo(
    () => (dashboards ?? []).filter((d) => isDraftTitle(d.title)),
    [dashboards],
  )
  const emptyDraftsCount = useMemo(
    () => draftsAll.filter((d) => tileCountOf(d) === 0).length,
    [draftsAll],
  )

  const query = search.trim().toLowerCase()
  const filteredReports = useMemo(() => {
    const filtered = query ? reportsAll.filter((d) => d.title.toLowerCase().includes(query)) : reportsAll
    return sortDashboards(filtered, sortMode)
  }, [reportsAll, query, sortMode])
  const filteredDrafts = useMemo(() => {
    const filtered = query ? draftsAll.filter((d) => d.title.toLowerCase().includes(query)) : draftsAll
    return sortDashboards(filtered, sortMode)
  }, [draftsAll, query, sortMode])

  const reportsVisible = segment !== 'drafts'
  const draftsVisible = segment !== 'reports'
  const shownReports = reportsVisible ? filteredReports : []
  const shownDrafts = draftsVisible ? filteredDrafts : []
  const hasAnyCard = shownReports.length > 0 || shownDrafts.length > 0

  function handleNewReport() {
    if (!canStartReport || !datasetId) return
    navigate(routePath('datasetChat', { datasetId }))
  }

  async function handleNavigateToDashboard(d: Dashboard) {
    if (!datasetId) return
    if (canAuthor) {
      try {
        const conversationId = await openReportConversation(workspaceId, d.id)
        navigate(routePath('datasetConversation', { datasetId, conversationId }))
        return
      } catch {
        // A viewable legacy report may not be editable by this member.
      }
    }
    navigate(routePath('dashboardDetail', { datasetId, dashboardId: d.id }))
  }

  function handleStartRename(d: Dashboard) {
    if (!canMutateDashboards) return
    // Deferred one tick: when this is triggered from the kebab menu, Radix's
    // own close-focus management (moving DOM focus off the just-selected
    // menu item) races the rename input's autoFocus and can blur it back out
    // immediately (which would auto-commit the unchanged title). Letting the
    // menu's teardown settle first avoids that race — a standard workaround
    // for "focus an input right after a Radix menu closes".
    renameTimerRef.current = setTimeout(() => {
      renameTimerRef.current = null
      setRenamingId(d.id)
      setRenameValue(d.title)
    }, 0)
  }

  function handleCancelRename() {
    setRenamingId(null)
  }

  async function handleCommitRename(d: Dashboard) {
    if (renamingId !== d.id) return
    if (!canMutateDashboards) {
      setRenamingId(null)
      return
    }
    const trimmed = renameValue.trim()
    if (!trimmed || trimmed === d.title) {
      setRenamingId(null)
      return
    }
    const mutationGeneration = mutationGenerationRef.current
    try {
      const updated = await updateDashboard(workspaceId, d.id, {
        title: trimmed,
        expected_version: d.version,
      })
      if (mutationGeneration !== mutationGenerationRef.current) return
      updateLoadedDashboards((current) =>
        current.map((item) =>
          item.id === d.id
            ? { ...item, title: updated.title, version: updated.version }
            : item,
        ),
      )
    } catch {
      if (mutationGeneration !== mutationGenerationRef.current) return
      reportMutationError('Could not rename report.')
    } finally {
      if (mutationGeneration === mutationGenerationRef.current) {
        setRenamingId(null)
      }
    }
  }

  async function handleDelete(d: Dashboard) {
    if (!canMutateDashboards) return
    try {
      await softDeleteDashboard(workspaceId, d.id)
      updateLoadedDashboards((current) => current.filter((item) => item.id !== d.id))
    } catch {
      reportMutationError('Could not delete report.')
    }
  }

  async function handleArchive(d: Dashboard, archived: boolean) {
    if (!canMutateDashboards) return
    try {
      await setDashboardArchived(workspaceId, d.id, archived)
      updateLoadedDashboards((current) => current.filter((item) => item.id !== d.id))
    } catch {
      reportMutationError(archived ? 'Could not archive report.' : 'Could not unarchive report.')
    }
  }

  async function handleRestore(d: Dashboard) {
    if (!canMutateDashboards) return
    try {
      await restoreDashboard(workspaceId, d.id)
      updateLoadedDashboards((current) => current.filter((item) => item.id !== d.id))
    } catch {
      reportMutationError('Could not restore report. Recovery is available for 30 days.')
    }
  }

  async function handleCleanupConfirm() {
    if (!canMutateDashboards) return
    const mutationGeneration = mutationGenerationRef.current
    setCleanupBusy(true)
    const targets = draftsAll.filter((d) => tileCountOf(d) === 0)
    try {
      await Promise.all(targets.map((d) => softDeleteDashboard(workspaceId, d.id)))
      if (mutationGeneration !== mutationGenerationRef.current) return
      const removedIds = new Set(targets.map((d) => d.id))
      updateLoadedDashboards((current) => current.filter((d) => !removedIds.has(d.id)))
    } catch {
      if (mutationGeneration !== mutationGenerationRef.current) return
      reportMutationError('Could not clean up empty drafts.')
    } finally {
      if (mutationGeneration === mutationGenerationRef.current) {
        setCleanupBusy(false)
        setCleanupConfirming(false)
      }
    }
  }

  const isEmpty = dashboards !== null && dashboards.length === 0
  const isLoaded = dashboards !== null

  const subtitle = isLoaded
    ? lifecycleMode === 'active'
      ? `${pluralize(reportsAll.length, 'report')} · ${pluralize(draftsAll.length, 'draft')}`
      : pluralize(dashboards.length, 'report')
    : ''

  return (
    <div className="reports-list reports-list-migrated-1" style={{ padding: '32px 40px' }}>
      {error && <p style={{ marginBottom: 16 }} className="reports-list-migrated-2">{error}</p>}
      {analysisBlocked ? (
        <p role="alert" style={{ marginBottom: 16 }} className="reports-list-migrated-3">
          {analysisBlocked}
        </p>
      ) : null}
      {analysisTestNotice ? (
        <div role="status" style={{ marginBottom: 16 }} className="reports-list-migrated-4">
          <strong>Labeled test analysis.</strong>{' '}
          {analysisTestNotice.message ||
            'This Dataset is not ready for ordinary member analysis.'}
          {analysisTestNotice.next_actions.length > 0 ? (
            <ul style={{ margin: '8px 0 0', paddingLeft: 20 }}>
              {analysisTestNotice.next_actions.map((action) => (
                <li key={action}>{action}</li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}

      <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
        {/* ── Header ──────────────────────────────────────────────────────── */}
        <div style={{ display: 'flex', alignItems: 'flex-start', gap: 16 }}>
          <div style={{ flex: 1, minWidth: 0 }}>
            <Breadcrumbs
              labels={
                datasetId && datasetContext?.name
                  ? { [datasetId]: datasetContext.name }
                  : {}
              }
            />
            <h1
              style={{ margin: 0 }}
             className="reports-list-migrated-5">
              Reports
            </h1>
            {isLoaded && (
              <p style={{ margin: '4px 0 0' }} className="reports-list-migrated-6">
                {subtitle}
              </p>
            )}
          </div>
          {canStartReport && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 9, flexShrink: 0 }}>
              <Button
                type="button"
                variant="default"
                size="sm"
                className="dx-btn"
                onClick={handleNewReport}
              >
                <IconPlus />
                New report
              </Button>
            </div>
          )}
        </div>

        {canEditDashboards ? (
          <div role="group" aria-label="Report lifecycle" className="dl-seg">
            <button type="button" aria-pressed={lifecycleMode === 'active'} onClick={() => setLifecycleMode('active')}>Active</button>
            <button type="button" aria-pressed={lifecycleMode === 'archived'} onClick={() => setLifecycleMode('archived')}>Archived</button>
            {canViewTrash ? <button type="button" aria-pressed={lifecycleMode === 'trash'} onClick={() => setLifecycleMode('trash')}>Trash</button> : null}
          </div>
        ) : null}

        {noAccess && (
          <section
            aria-label="Dashboard list access denied"
            style={{ padding: 24 }}
           className="reports-list-migrated-7">
            <h2 style={{ margin: '0 0 8px' }} className="reports-list-migrated-8">
              You don&apos;t have access to this Dataset&apos;s reports.
            </h2>
            <p style={{ margin: '0 0 12px' }} className="reports-list-migrated-9">
              Ask an administrator for Dataset access or choose another Dataset.
            </p>
            <Link to={routePath('datasets')}>Back to datasets</Link>
          </section>
        )}

        {lifecycleMode !== 'active' && isLoaded ? (
          <section aria-label={lifecycleMode === 'archived' ? 'Archived reports' : 'Report Trash'}>
            {dashboards.length === 0 ? (
              <p>{lifecycleMode === 'archived' ? 'No archived reports.' : 'Report Trash is empty.'}</p>
            ) : (
              <ul style={{ listStyle: 'none', padding: 0, display: 'grid', gap: 10 }}>
                {dashboards.map((report) => (
                  <li key={report.id} className="dl-card" style={{ padding: 16, display: 'flex', alignItems: 'center', gap: 12 }}>
                    <span style={{ flex: 1 }}>{report.title}</span>
                    {lifecycleMode === 'archived' ? (
                      <>
                        <Button type="button" variant="secondary" size="sm" className="dx-btn" onClick={() => void handleArchive(report, false)}>Unarchive</Button>
                        <Button type="button" variant="secondary" size="sm" className="dx-btn" onClick={() => void handleDelete(report)}>Move to Trash</Button>
                      </>
                    ) : (
                      <Button type="button" variant="secondary" size="sm" className="dx-btn" onClick={() => void handleRestore(report)}>Restore</Button>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>
        ) : null}

        {lifecycleMode === 'active' && isEmpty && (
          <EmptyState
            className="dl-empty-card"
            title="No reports yet"
            description={canStartReport
              ? 'Describe the report you need in a conversation.'
              : 'Reports shared with this Dataset will appear here.'}
            action={canStartReport ? (
              <Button
                type="button"
                variant="default"
                size="sm"
                className="dx-btn"
                onClick={handleNewReport}
              >
                New report
              </Button>
            ) : chatAccess && datasetSummary?.model_setup ? (
              <ModelSetupHint setup={datasetSummary.model_setup} />
            ) : undefined}
          />
        )}

        {lifecycleMode === 'active' && isLoaded && !isEmpty && (
          <>
            {/* ── Toolbar ──────────────────────────────────────────────────── */}
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
              <div style={{ position: 'relative', flex: 1, minWidth: 220, maxWidth: 320 }}>
                <span style={{ position: 'absolute', left: 11, top: '50%', transform: 'translateY(-50%)' }}>
                  <IconSearch />
                </span>
                <input
                  className="dl-in"
                  aria-label="Search reports"
                  placeholder="Search reports…"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                />
              </div>

              <div className="dl-seg" role="group" aria-label="Filter reports">
                <button type="button" aria-pressed={segment === 'all'} onClick={() => setSegment('all')}>
                  All
                </button>
                <button
                  type="button"
                  aria-pressed={segment === 'reports'}
                  onClick={() => setSegment('reports')}
                >
                  Reports
                </button>
                <button
                  type="button"
                  aria-pressed={segment === 'drafts'}
                  onClick={() => setSegment('drafts')}
                >
                  Drafts
                </button>
              </div>

              <div style={{ flex: 1 }} />

              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <button type="button" className="dl-drop">
                    Sort: {SORT_LABELS[sortMode]}
                    <IconChevronDown />
                  </button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  {(Object.keys(SORT_LABELS) as SortMode[]).map((mode) => (
                    <DropdownMenuItem key={mode} onClick={() => setSortMode(mode)}>
                      {SORT_LABELS[mode]}
                    </DropdownMenuItem>
                  ))}
                </DropdownMenuContent>
              </DropdownMenu>
            </div>

            {/* ── Reports ──────────────────────────────────────────────────── */}
            {reportsVisible && shownReports.length > 0 && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 13 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 9 }}>
                  <span
                    style={{ width: 6, height: 6 }}
                  className="reports-list-migrated-13" />
                  <span  className="reports-list-migrated-14">
                    Reports
                  </span>
                  <span  className="reports-list-migrated-15">
                    {pluralize(shownReports.length, 'report')}
                  </span>
                </div>
                <div
                  style={{
                    display: 'grid',
                    gridTemplateColumns: 'repeat(auto-fill, minmax(300px, 1fr))',
                    gap: 14,
                  }}
                >
                  {shownReports.map((d) => (
                    <ReportCard
                      key={d.id}
                      dashboard={d}
                      now={now}
                      isRenaming={renamingId === d.id}
                      renameValue={renameValue}
                      onRenameValueChange={setRenameValue}
                      onStartRename={handleStartRename}
                      onCommitRename={(dd) => void handleCommitRename(dd)}
                      onCancelRename={handleCancelRename}
                      onDelete={(dd) => void handleDelete(dd)}
                      onArchive={(dd) => void handleArchive(dd, true)}
                      onNavigate={handleNavigateToDashboard}
                      canEdit={canMutateDashboards}
                    />
                  ))}
                </div>
              </div>
            )}

            {/* ── Drafts ───────────────────────────────────────────────────── */}
            {draftsVisible && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 13 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 9 }}>
                  <span
                    style={{ width: 6, height: 6 }}
                  className="reports-list-migrated-16" />
                  <span  className="reports-list-migrated-17">
                    Untitled drafts
                  </span>
                  <span  className="reports-list-migrated-18">
                    {pluralize(draftsAll.length, 'draft')} · awaiting a title
                  </span>
                  <div style={{ flex: 1 }} />
                  {canMutateDashboards && emptyDraftsCount >= 1 &&
                    (cleanupConfirming ? (
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                        <span  className="reports-list-migrated-19">
                          Delete {pluralize(emptyDraftsCount, 'empty draft')}?
                        </span>
                        <button
                          type="button"
                          className="dl-ghostbtn reports-list-migrated-20"

                          disabled={cleanupBusy}
                          onClick={() => void handleCleanupConfirm()}
                        >
                          Confirm
                        </button>
                        <button
                          type="button"
                          className="dl-ghostbtn"
                          disabled={cleanupBusy}
                          onClick={() => setCleanupConfirming(false)}
                        >
                          Cancel
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        className="dl-ghostbtn"
                        onClick={() => setCleanupConfirming(true)}
                      >
                        <IconBroom />
                        Clean up empties
                      </button>
                    ))}
                </div>
                <div
                  style={{
                    display: 'grid',
                    gridTemplateColumns: 'repeat(auto-fill, minmax(230px, 1fr))',
                    gap: 12,
                  }}
                >
                  {shownDrafts.map((d) => (
                    <DraftCard
                      key={d.id}
                      dashboard={d}
                      onNavigate={handleNavigateToDashboard}
                      onArchive={(draft) => void handleArchive(draft, true)}
                      onDelete={(draft) => void handleDelete(draft)}
                      canEdit={canMutateDashboards}
                    />
                  ))}
                  {canStartReport && (
                    <button
                      type="button"
                      className="dl-sentinel"
                      style={{ minHeight: 62 }}
                      onClick={handleNewReport}
                    >
                      <IconPlus />
                      <span  className="reports-list-migrated-21">New report</span>
                    </button>
                  )}
                </div>
              </div>
            )}

            {!hasAnyCard && (
              <p style={{ padding: '8px 0' }} className="reports-list-migrated-22">
                {query ? `No reports match "${search.trim()}".` : 'No reports to show here.'}
              </p>
            )}
          </>
        )}
      </div>
    </div>
  )
}

// ─── Report card ──────────────────────────────────────────────────────────────

interface ReportCardProps {
  dashboard: Dashboard
  now: Date
  isRenaming: boolean
  renameValue: string
  onRenameValueChange: (value: string) => void
  onStartRename: (d: Dashboard) => void
  onCommitRename: (d: Dashboard) => void
  onCancelRename: () => void
  onDelete: (d: Dashboard) => void
  onArchive: (d: Dashboard) => void
  onNavigate: (d: Dashboard) => void
  canEdit: boolean
}

function ReportCard({
  dashboard,
  now,
  isRenaming,
  renameValue,
  onRenameValueChange,
  onStartRename,
  onCommitRename,
  onCancelRename,
  onDelete,
  onArchive,
  onNavigate,
  canEdit,
}: ReportCardProps) {
  const tileCount = tileCountOf(dashboard)
  const shared = isShared(dashboard)
  const goalDerived = looksGoalDerived(dashboard.title)
  const renameInputRef = useRef<HTMLInputElement>(null)

  // Focus + select the field once rename opens (avoids autoFocus, matching
  // the TileTitle pattern in DashboardTile.tsx).
  useEffect(() => {
    if (isRenaming) {
      renameInputRef.current?.focus()
      renameInputRef.current?.select()
    }
  }, [isRenaming])

  return (
    <div
      className="dl-card"
      data-testid="dashboard-card"
      role="link"
      tabIndex={0}
      onClick={() => {
        if (!isRenaming) onNavigate(dashboard)
      }}
      onKeyDown={(e) => {
        if (isRenaming) return
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault()
          onNavigate(dashboard)
        }
      }}
    >
      {canEdit && (
        <div className="dl-actions">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                className="dl-iconbtn"
                aria-label={`More actions for ${dashboard.title}`}
                onClick={(e) => e.stopPropagation()}
              >
                <IconKebab />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent
              align="end"
              onClick={(e) => e.stopPropagation()}
              // The rename item mounts an autoFocus input synchronously on close;
              // without this, Radix's default close-focus-restoration steals focus
              // back to the trigger button and immediately blurs (thus commits)
              // the fresh input before the user can type.
              onCloseAutoFocus={(e) => e.preventDefault()}
            >
              <DropdownMenuItem onClick={() => onStartRename(dashboard)}>Rename</DropdownMenuItem>
              <DropdownMenuItem onClick={() => onArchive(dashboard)}>Archive</DropdownMenuItem>
              <DropdownMenuItem
                onClick={() => onDelete(dashboard)}

               className="reports-list-migrated-23">
                Move to Trash
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      )}

      <DashboardThumb tilePreviews={tilePreviewsOf(dashboard)} tileCount={tileCount} />

      <div style={{ padding: '12px 13px 13px', display: 'flex', flexDirection: 'column', gap: 6 }}>
        {isRenaming ? (
          <input
            className="dl-title-input"
            ref={renameInputRef}
            aria-label="Dashboard title"
            value={renameValue}
            onClick={(e) => e.stopPropagation()}
            onChange={(e) => onRenameValueChange(e.target.value)}
            onBlur={() => onCommitRename(dashboard)}
            onKeyDown={(e) => {
              e.stopPropagation()
              if (e.key === 'Enter') {
                e.preventDefault()
                onCommitRename(dashboard)
              } else if (e.key === 'Escape') {
                e.preventDefault()
                onCancelRename()
              }
            }}
          />
        ) : (
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
            <span
              className="dl-clamp2 reports-list-migrated-24"

            >
              {dashboard.title}
            </span>
            {shared && (
              <span className="dx-pill reports-list-migrated-25" style={{ height: 18, padding: '0 7px', flexShrink: 0 }}>
                <IconLock />
                Shared
              </span>
            )}
            {dashboard.needs_attention && (
              <span className="dx-pill reports-list-migrated-26" style={{ height: 18, padding: '0 7px', flexShrink: 0 }}>
                Needs attention
              </span>
            )}
          </div>
        )}

        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
          <div className="dl-meta">
            <span>{pluralize(tileCount, 'tile')}</span>
            <span className="dl-dot" />
            <span>Edited {formatRelativeTime(lastEditedOf(dashboard), now)}</span>
            <span className="dl-dot" />
            <span>v{dashboard.version}</span>
          </div>
          {canEdit && goalDerived && !isRenaming && (
            <span
              className="dl-rename"
              role="button"
              tabIndex={0}
              onClick={(e) => {
                e.stopPropagation()
                onStartRename(dashboard)
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.stopPropagation()
                  onStartRename(dashboard)
                }
              }}
            >
              <IconPencil />
              Rename
            </span>
          )}
        </div>
      </div>
    </div>
  )
}

// ─── Draft card ───────────────────────────────────────────────────────────────

function DraftCard({
  dashboard,
  onNavigate,
  onArchive,
  onDelete,
  canEdit,
}: {
  dashboard: Dashboard
  onNavigate: (d: Dashboard) => void
  onArchive: (d: Dashboard) => void
  onDelete: (d: Dashboard) => void
  canEdit: boolean
}) {
  const tileCount = tileCountOf(dashboard)
  return (
    <div
      className="dl-card"
      data-testid="draft-card"
      role="link"
      tabIndex={0}
      style={{ flexDirection: 'row', alignItems: 'center', gap: 11, padding: '13px 14px' }}
      onClick={() => onNavigate(dashboard)}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault()
          onNavigate(dashboard)
        }
      }}
    >
      <DraftThumb tilePreviews={tilePreviewsOf(dashboard)} tileCount={tileCount} />
      <div style={{ minWidth: 0 }}>
        <div className="dl-clamp1 reports-list-migrated-27" >
          Untitled report
        </div>
        <div className="dl-meta reports-list-migrated-28" style={{ marginTop: 3 }}>
          {tileCount === 0 ? (
            <span  className="reports-list-migrated-29">Empty</span>
          ) : (
            <span>{pluralize(tileCount, 'tile')}</span>
          )}
          <span className="dl-dot" />
          <span>v{dashboard.version}</span>
        </div>
      </div>
      {canEdit ? (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              className="dl-iconbtn"
              style={{ marginLeft: 'auto' }}
              aria-label="Draft actions"
              onClick={(event) => event.stopPropagation()}
            >
              <IconKebab />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" onClick={(event) => event.stopPropagation()}>
            <DropdownMenuItem onClick={() => onArchive(dashboard)}>Archive</DropdownMenuItem>
            <DropdownMenuItem onClick={() => onDelete(dashboard)}>Move to Trash</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      ) : null}
    </div>
  )
}
