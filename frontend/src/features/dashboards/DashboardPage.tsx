import { datasetTitle } from '@/features/datasets/datasetIndex'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/select'
import {
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'

import { Breadcrumbs } from '@/components/Breadcrumbs'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { triggerRefresh } from '@/features/pins/api'
import { parseShareTokenQuery, routePath } from '@/lib/routePolicy'
import { ReportDatasetContext } from '@/lib/useDatasetContext'
import { analysisTestMode, ordinaryAnalysisBlockMessage } from '@/lib/analysisReadiness'
import { applyColumnOrderToSpec, isTabularSpec } from '@/widgets/columnOrder'
import {
  useRegisterWorkspaceSwitchGuard,
  type WorkspaceSwitchGuard,
} from '@/lib/workspaceSwitchGuard'
import type { Layout } from 'react-grid-layout'

import type {
  ControlFilterDeclaration,
  DashboardDateRange,
  DashboardDatasetSummary,
  DashboardFilter,
  HydratedDashboard,
  HydratedLayoutItem,
  LayoutItem,
  ReportVersion,
} from './api'
import {
  DashboardsApiError,
  exportDashboardTileCsv,
  exportPublishedReportPdf,
  fetchFilterValues,
  fetchTileData,
  getDashboard,
  getDashboardDataset,
  listReportVersions,
  openReportConversation,
  refreshPublishedReport,
  reorderTileColumns,
  restoreDashboard,
  restoreReportVersion,
  saveDashboard,
  softDeleteDashboard,
  undoDashboardOperation,
  updateDashboardControls,
  updateReportRefreshPolicy,
} from './api'
import { PublishDialog } from './components/PublishDialog'
import {
  autosaveFailureMessage,
  defaultCsvExportSource,
  derivePublicationStatus,
  restoreConfirmationCopy,
} from './lib/publication'
import {
  classifyDashboardLoadFailure,
  invalidatesRenderedDashboard,
  RELOAD_FAILURE_MESSAGE,
  type DashboardLoadFailure,
} from './loadFailure'
import { buildFilterOptions } from './filterOptions'
import { DashboardFilterBar } from './components/DashboardFilterBar'
import {
  getControlPeriod,
  needsPeriodRead,
  periodChip,
  reportCompares,
  periodSpecToDateRange,
  periodTileQuery,
  readingView,
  reportWindow,
  samePeriod,
} from './lib/reportPeriod'
import { awaitingFirstResult, PERIOD_READ_FAILED, tileDataRefreshFailed } from './lib/reportRefresh'
import { tileScopeMarker } from './lib/tileScope'
import { breakdownRequestParam, getBreakdown, type TileRead, visibleTileReads } from './lib/breakdown'
import { DashboardGrid } from './components/DashboardGrid'
import { ShareDialog } from './components/ShareDialog'
import {
  draftAction,
  linkedTileId,
  parseReaderView,
  readerViewHref,
  shouldScrollToLinkedTile,
  type ReaderView,
} from './lib/readerView'
import {
  dropStaleDescendantSelections,
  getControlDeclarations,
  upsertDeclaration,
} from './lib/controls'

interface DashboardPageProps {
  workspaceId: string
  canEdit?: boolean
  canRefresh?: boolean
  authorizationVersion?: string
}

function toPersistedLayout(tiles: HydratedLayoutItem[]): LayoutItem[] {
  return tiles.map(({ i, x, y, w, h, item_type, widget_override, widget_spec, pin_title_override, user_placed }) => ({
    i,
    x: Number.isFinite(x) ? x : 0,
    y: Number.isFinite(y) ? y : 0,
    w,
    h,
    item_type: item_type === 'decoration' ? 'decoration' : undefined,
    widget_override: widget_override ?? undefined,
    widget_spec: item_type === 'decoration' ? widget_spec : undefined,
    pin_title_override: pin_title_override ?? undefined,
    user_placed: user_placed || undefined,
  }))
}

function initialControlState(loaded: HydratedDashboard): {
  filters: DashboardFilter[]
  dateRange: DashboardDateRange | null
} {
  if (loaded.saved_view?.version === 1) {
    return {
      filters: Array.isArray(loaded.saved_view.filters) ? loaded.saved_view.filters : [],
      dateRange: loaded.saved_view.date_range ?? null,
    }
  }

  return { filters: [], dateRange: null }
}

/** Bring a canvas object (tile or control) into view. Tiles
 * are found by their grid-item id; controls share the one filter bar. */
function scrollCanvasObjectIntoView(object: { id: string; kind: 'tile' | 'control' }) {
  const target =
    object.kind === 'tile'
      ? Array.from(document.querySelectorAll('[data-grid-item-id]')).find(
          (node) => node.getAttribute('data-grid-item-id') === object.id,
        )
      : document.querySelector('.dx-filterbar')
  if (target instanceof HTMLElement && typeof target.scrollIntoView === 'function') {
    target.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }
}

export function DashboardPage({
  workspaceId,
  canEdit = true,
  canRefresh = canEdit,
  authorizationVersion = 'default',
}: DashboardPageProps) {
  const { datasetId, dashboardId } = useParams<{
    datasetId: string
    dashboardId: string
  }>()
  const workspaceSwitchGuardInstanceId = useId()
  const workspaceSwitchGuardScopeId = [
    workspaceSwitchGuardInstanceId,
    workspaceId,
    dashboardId ?? '',
  ].join(':')
  const location = useLocation()
  const navigate = useNavigate()
  const shareTokenQuery = parseShareTokenQuery(location.search)
  const shareToken = shareTokenQuery.kind === 'valid' ? shareTokenQuery.token : null
  const invalidShareToken = shareTokenQuery.kind === 'invalid'
  // An editor's reader view (`?view=published|draft`): the report as readers
  // see it, without the conversation redirect or any editing controls.
  const readerView: ReaderView | null =
    canEdit && !shareToken ? parseReaderView(location.search) : null
  const readerSource = readerView === 'published' ? ('published' as const) : undefined
  const [dashboard, setDashboard] = useState<HydratedDashboard | null>(null)
  const [datasetSummary, setDatasetSummary] = useState<DashboardDatasetSummary | null>(null)
  const [hydratedAuthorizationVersion, setHydratedAuthorizationVersion] = useState<string | null>(
    canEdit ? authorizationVersion : null,
  )
  const previousCapabilitiesRef = useRef({
    canEdit,
    canRefresh,
    authorizationVersion,
  })
  const canEditReport =
    canEdit &&
    !shareToken &&
    !invalidShareToken &&
    hydratedAuthorizationVersion === authorizationVersion &&
    dashboard?.workspace_id === workspaceId &&
    dashboard.id === dashboardId &&
    dashboard.dataset_id === datasetId &&
    dashboard.can_edit === true
  const effectiveCanEdit = canEditReport && readerView === null
  const editingPublishedReport = effectiveCanEdit && Boolean(dashboard?.published_version)
  // File-only installations reach the draft directly. Only the dedicated
  // management route should bypass the normal conversation redirect.
  const managingPublication = editingPublishedReport && new URLSearchParams(location.search).get('manage') === '1'
  const hasDatasetAccess = datasetSummary !== null
  const useConversationEditor = hasDatasetAccess && !datasetSummary.model_setup
  const effectiveCanRefresh = effectiveCanEdit && canRefresh && hasDatasetAccess
  const [isDeleted, setIsDeleted] = useState(false)
  const canShare = effectiveCanEdit && !isDeleted && dashboard?.can_manage_sharing === true
  const previewAction =
    readerView === 'draft' && canEditReport && !isDeleted ? draftAction(dashboard) : null
  const [isBusy, setIsBusy] = useState(false)
  // Failures that leave a dashboard on screen. UX-007 Slice C item 2 moved the
  // load path off this for the case where nothing survives the failure — that
  // owns `loadFailure` and the terminal screen — but a save/delete/restore, and
  // (UX-018 Slice B item 3) a RELOAD that fails while a dashboard is still
  // rendered, all belong here: there is something to stand under, so an inline
  // banner is the right size of statement.
  const [error, setError] = useState<string | null>(null)
  const [loadFailure, setLoadFailure] = useState<DashboardLoadFailure | null>(null)
  // UX-005 — a share token that is unknown, revoked, expired, or points at a
  // deleted dashboard denies with a 404, and so does a signed-in visitor who is
  // not a member of the report's workspace (a share link opens for members only,
  // ADR 0011). That is a different terminal state from an authenticated load
  // failure: there is nothing to retry, so it gets its own named explanation
  // and the one safe action the viewer has.
  const [shareUnavailable, setShareUnavailable] = useState(invalidShareToken)

  // Edit mode state
  const [isEditing, setIsEditing] = useState(false)
  const activeEditing = isEditing && effectiveCanEdit
  const [isShareOpen, setIsShareOpen] = useState(false)
  const [isVersionHistoryOpen, setIsVersionHistoryOpen] = useState(false)
  const [reportVersions, setReportVersions] = useState<ReportVersion[]>([])
  const [publicationBusy, setPublicationBusy] = useState(false)
  const [pendingTitle, setPendingTitle] = useState<string | null>(null)
  const pendingTitleRef = useRef<string | null>(null)
  const analysisBlocked = ordinaryAnalysisBlockMessage(datasetSummary?.analysis_readiness)
  const analysisTestNotice = analysisTestMode(datasetSummary?.analysis_readiness)
  const [versionConflict, setVersionConflict] = useState(false)
  const [showDeleteConfirm, setShowDeleteConfirm] = useState(false)
  const [autoSaveStatus, setAutoSaveStatus] = useState<'idle' | 'saving' | 'saved'>('idle')
  const [layoutWorkState, setLayoutWorkState] = useState<'clean' | 'pending' | 'failed'>('clean')
  // A visible, recoverable autosave failure (any non-409 error). 409s get the
  // existing version-conflict toast instead — this is for everything else,
  // which used to fail into `layoutWorkState === 'failed'` with nothing on
  // screen to show for it.
  const [autosaveErrorMessage, setAutosaveErrorMessage] = useState<string | null>(null)
  const [isPublishOpen, setIsPublishOpen] = useState(false)
  const [openingEditor, setOpeningEditor] = useState(false)
  // Set right after a restore so the header can offer Undo bound to the
  // operation the restore was recorded as (PRD REP — restore is itself an
  // undoable structural edit, not a separate mechanism).
  const [restoreUndo, setRestoreUndo] = useState<{
    operationId: string
    restoredVersion: number
  } | null>(null)
  // Which version row in the History dialog is showing the in-app "Replace
  // draft?" confirmation in place of its "Restore as draft" button — native
  // `window.confirm` is off-brand and gets auto-dismissed in embedded
  // browsers, so this state drives an inline replacement instead.
  const [restoreConfirmVersion, setRestoreConfirmVersion] = useState<number | null>(null)
  const [activeFilters, setActiveFilters] = useState<DashboardFilter[]>([])
  const [savedFilters, setSavedFilters] = useState<DashboardFilter[]>([])
  const [activeDateRange, setActiveDateRange] = useState<DashboardDateRange | null>(null)
  const [savedDateRange, setSavedDateRange] = useState<DashboardDateRange | null>(null)
  const [tileReads, setTileReads] = useState<Record<string, TileRead>>({})
  const readTokens = useRef(new Map<string, symbol>())
  // Bumped by the events that must re-query the warehouse even though the
  // controls and the set of tiles are unchanged — a finished refresh being the
  // one that matters, since its whole point is that the data moved.
  const [tileDataNonce, setTileDataNonce] = useState(0)
  const clearTileReads = useCallback(() => {
    readTokens.current.clear()
    setTileReads({})
    setTileDataNonce((nonce) => nonce + 1)
  }, [])
  // The breakdown column each tile is grouped by: session state, never saved,
  // reset on reload. The ref is what the async tile fetches read.
  const [tileBreakdowns, setTileBreakdowns] = useState<Record<string, string>>({})
  const tileBreakdownsRef = useRef<Record<string, string>>({})

  // Current live tiles (may differ from persisted layout during edit)
  const [liveTiles, setLiveTiles] = useState<HydratedLayoutItem[]>([])
  const [dashboardVersion, setDashboardVersion] = useState(1)
  const [refreshTilesPhase, setRefreshTilesPhase] = useState<'idle' | 'queueing' | 'refreshing'>(
    'idle',
  )
  const [refreshTilesNotice, setRefreshTilesNotice] = useState<string | null>(null)
  const [exportBusy, setExportBusy] = useState(false)

  // Debounce ref for autosave
  const autosaveTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const autosaveInFlightRef = useRef<Promise<number> | null>(null)
  const editRevisionRef = useRef(0)
  const savedRevisionRef = useRef(0)
  const loadEpochRef = useRef(0)
  const accessEpochRef = useRef(0)
  const currentVersionRef = useRef<number>(1)
  // Mirrors of state read from the unmount-flush cleanup and from the Publish
  // dialog's pre-flush, both of which need the LATEST values without
  // re-running (or being stale inside) a `useCallback` closure. Synced after
  // every render via a plain effect — the same pattern `ReportCanvas` uses for
  // `notifyRef` — never read during render itself.
  const liveTilesRef = useRef<HydratedLayoutItem[]>([])
  const idsRef = useRef({ workspaceId, dashboardId })
  useEffect(() => {
    liveTilesRef.current = liveTiles
    idsRef.current = { workspaceId, dashboardId }
  })
  const refreshPollTimers = useRef<ReturnType<typeof setTimeout>[]>([])
  // UX-018 — the load path has to know whether a dashboard is ALREADY on screen
  // before it decides how loudly to fail, and it has to know it from inside an
  // async `catch` that runs long after the render it belongs to. Same reason
  // `currentVersionRef` exists: `loadDashboard`'s deps are the route inputs
  // only, and adding `dashboard` would churn the callback on every state
  // change and re-fire the capability-transition effect that depends on it.
  //
  // Only PRESENCE is read, and every direct assignment goes through
  // `commitDashboard`. The functional `setDashboard(prev => …)` updaters below
  // are left alone because none of them can turn a rendered dashboard into an
  // absent one — which is the direction that matters, since a stale non-null
  // ref would make a terminal failure preserve a dashboard that is gone.
  //
  // One updater CAN disagree the other way: `handleDeclareControl` falls back
  // to `updated` when `prev` is null, so a control save still in flight when a
  // poll invalidates the page leaves state non-null while this ref reads null.
  // That is harmless and deliberately not "fixed": the terminal screen keys on
  // `loadFailure` rather than on `dashboard`, so it still wins, and a ref that
  // under-reports presence only ever makes a later failure MORE terminal, never
  // less. Every path that clears `loadFailure` re-syncs the ref.
  const dashboardRef = useRef<HydratedDashboard | null>(null)
  const conversationOpenAttempt = useRef<string | null>(null)

  const commitDashboard = useCallback((next: HydratedDashboard | null) => {
    dashboardRef.current = next
    setDashboard(next)
  }, [])

  useEffect(() => {
    if (!dashboard?.can_edit || !datasetId || readerView || managingPublication || !useConversationEditor) return
    // Publish… and Share… from the conversation canvas land here with
    // `?publish=1` / `?share=1`; the intent effects below open the dialog and
    // strip the parameter. Stay on this page while the dialog is open, then
    // return to the conversation.
    const intent = new URLSearchParams(location.search)
    if (intent.get('publish') === '1' || intent.get('share') === '1' || shareToken) return
    if (isPublishOpen || isShareOpen) return
    let active = true
    const open = (conversationId: string) => {
      if (!active) return
      navigate(routePath('datasetConversation', { datasetId, conversationId }), {
        replace: true,
        state: { openReport: true },
      })
    }
    if (conversationOpenAttempt.current === dashboard.id) return
    conversationOpenAttempt.current = dashboard.id
    void openReportConversation(workspaceId, dashboard.id).then(open).catch(() => {
      // If the member can view this report but cannot author in its Dataset,
      // keep the direct report view available.
    })
    return () => { active = false }
  }, [dashboard?.id, dashboard?.can_edit, dashboard?.authoring_conversation_id, datasetId, isPublishOpen, isShareOpen, location.search, navigate, readerView, managingPublication, shareToken, useConversationEditor, workspaceId])

  const clearAutosaveTimer = useCallback(() => {
    if (autosaveTimer.current) {
      clearTimeout(autosaveTimer.current)
      autosaveTimer.current = null
    }
  }, [])

  // A debounced autosave that is only ever CLEARED on unmount silently drops
  // whatever the reader typed or dragged in the 800ms window before they
  // navigated away — the timer never fires, and clearTimeout alone throws
  // its callback away with it. Flush it instead: fire the save with the
  // latest known tiles/title (read from refs, since state from the
  // unmounting render is what is being lost) and let it run fire-and-forget;
  // there is no component left to update when it resolves.
  useEffect(() => {
    return () => {
      if (!autosaveTimer.current) return
      clearTimeout(autosaveTimer.current)
      autosaveTimer.current = null
      const { workspaceId: ws, dashboardId: id } = idsRef.current
      if (!id) return
      // `Promise.resolve(...)` rather than calling `.catch` on the result
      // directly: a test double for `saveDashboard` with no configured
      // resolution returns `undefined`, and this cleanup has no test-visible
      // effect to assert on anyway, so it must never throw regardless of
      // what the call returns.
      void Promise.resolve(
        saveDashboard(ws, id, {
          title: pendingTitleRef.current ?? undefined,
          layout: toPersistedLayout(liveTilesRef.current),
          expected_version: currentVersionRef.current,
        }),
      ).catch(() => {
        // Nothing left to show an error to — the page is gone. A failed
        // flush is no worse than the pre-fix behavior (silently dropped).
      })
    }
    // Intentionally mount-only: refs carry the latest values, so this must
    // register once and run its cleanup exactly at unmount, not on every
    // render.
  }, [])

  // Warn before an actual page unload (not an in-app route change, which
  // React Router navigates without firing this) while a layout/title edit is
  // still debouncing or mid-flight, so a reader closing the tab gets the
  // browser's own "leave site?" prompt instead of a silent loss.
  useEffect(() => {
    if (layoutWorkState !== 'pending' && autoSaveStatus !== 'saving') return
    const handler = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', handler)
    return () => window.removeEventListener('beforeunload', handler)
  }, [layoutWorkState, autoSaveStatus])

  const clearRefreshPollTimers = useCallback(() => {
    for (const timer of refreshPollTimers.current) {
      clearTimeout(timer)
    }
    refreshPollTimers.current = []
  }, [])

  useEffect(() => {
    return clearRefreshPollTimers
  }, [clearRefreshPollTimers])

  // The single place a failed load decides what it costs the reader, shared by
  // the mount load and every reload (UX-018 Slice B item 3). A failure is
  // terminal when there is nothing usable to preserve, OR when continuing to
  // show what is on screen would be wrong — see `invalidatesRenderedDashboard`
  // for why `retryable` is the one kind that is neither.
  //
  // `preserveRendered` is the caller's answer to "does what is on screen belong
  // to the load that just failed?". Only a RELOAD can say yes.
  const applyLoadFailure = useCallback(
    (err: unknown, options: { preserveRendered: boolean }) => {
      const failure = classifyDashboardLoadFailure(err, {
        shareToken: Boolean(shareToken),
      })
      if (failure === 'share-unavailable') {
        // A dead share link (or one opened by a non-member) is its own terminal
        // state, and there is nothing on screen worth preserving.
        commitDashboard(null)
        setLiveTiles([])
        clearTileReads()
        setDatasetSummary(null)
        setLoadFailure(null)
        setShareUnavailable(true)
        return
      }
      setShareUnavailable(false)
      if (
        options.preserveRendered &&
        dashboardRef.current &&
        !invalidatesRenderedDashboard(failure)
      ) {
        // A transient reload failure over a rendered dashboard: keep the
        // dashboard, the live tiles (which may hold unsaved layout edits) and
        // any open panel exactly as they are, and say what happened
        // through the inline banner instead of the whole-page screen.
        setError(RELOAD_FAILURE_MESSAGE)
        return
      }
      // A terminal authorization decision must retire data already held by
      // this mounted page, including filtered results and pending tile reads.
      ++accessEpochRef.current
      ++loadEpochRef.current
      clearAutosaveTimer()
      clearRefreshPollTimers()
      clearTileReads()
      setDatasetSummary(null)
      commitDashboard(null)
      setLiveTiles([])
      setLoadFailure(failure)
    },
    [shareToken, clearAutosaveTimer, clearRefreshPollTimers, commitDashboard, setLiveTiles, clearTileReads],
  )

  const loadDashboard = useCallback(
    async (options?: { resetFilters?: boolean; preserveTileData?: boolean; signal?: AbortSignal }) => {
      if (!dashboardId) return
      const loadEpoch = ++loadEpochRef.current
      if (invalidShareToken) {
        setShareUnavailable(true)
        return null
      }
      const resetFilters = options?.resetFilters ?? false
      try {
        const loaded = shareToken
          ? await getDashboard(workspaceId, dashboardId, { shareToken })
          : readerSource
            ? await getDashboard(workspaceId, dashboardId, { source: readerSource })
            : await getDashboard(workspaceId, dashboardId)
        if (options?.signal?.aborted || loadEpoch !== loadEpochRef.current) return null
        const periodChanged = !samePeriod(
          getControlPeriod(dashboardRef.current?.controls), getControlPeriod(loaded.controls),
        )
        commitDashboard(loaded)
        setLiveTiles(loaded.layout)
        setIsDeleted(Boolean(loaded.soft_deleted_at))
        setLoadFailure(null)
        // A preserved reload failure must not outlive the reload that fixes it.
        // Scoped to the load path: this clears the banner `applyLoadFailure` set.
        setError(null)
        currentVersionRef.current = loaded.version
        setDashboardVersion(loaded.version)
        // A status poll re-reads the dashboard every 1.5s. Discarding the
        // control-filtered view each time left the canvas showing each pin's
        // saved all-time result under a bar promising a window, for as long as
        // the polling ran.
        if (!options?.preserveTileData || periodChanged) {
          clearTileReads()
        }
        if (resetFilters) {
          const controls = initialControlState(loaded)
          setSavedDateRange(controls.dateRange)
          setSavedFilters(controls.filters)
          setActiveDateRange(controls.dateRange)
          setActiveFilters(controls.filters)
        }
        return loaded
      } catch (err) {
        if (options?.signal?.aborted || loadEpoch !== loadEpochRef.current) return null
        applyLoadFailure(err, { preserveRendered: true })
        return null
      }
    },
    [
      workspaceId,
      dashboardId,
      shareToken,
      readerSource,
      invalidShareToken,
      applyLoadFailure,
      commitDashboard,
      setDashboardVersion,
      setLiveTiles,
      clearTileReads,
    ],
  )

  // The only Retry the terminal screen offers, and only for the `retryable`
  // kind. Reuses the load path with `resetFilters: false` for the same reason
  // the section retry does (see the comment on `handlePageRetry`): a retry must
  // not silently discard the control selections the reader already made, which
  // survive precisely because a failed load never resets them.
  const handleLoadFailureRetry = useCallback(() => {
    void loadDashboard({ resetFilters: false })
  }, [loadDashboard])

  // A viewer grant can change in another session without changing this
  // session's capabilities. Revalidate the report when the viewer returns.
  useEffect(() => {
    if (canEdit || shareToken || !dashboardId) return
    const revalidate = () => {
      if (dashboardRef.current) void loadDashboard()
    }
    const onVisibilityChange = () => {
      if (document.visibilityState === 'visible') revalidate()
    }
    window.addEventListener('focus', revalidate)
    document.addEventListener('visibilitychange', onVisibilityChange)
    return () => {
      window.removeEventListener('focus', revalidate)
      document.removeEventListener('visibilitychange', onVisibilityChange)
    }
  }, [canEdit, shareToken, dashboardId, loadDashboard])

  // Session capabilities can change without a route or Workspace change.
  // Retire every editing surface immediately, then rehydrate the entity
  // before allowing a newly granted edit capability to become effective.
  useEffect(() => {
    const previous = previousCapabilitiesRef.current
    if (
      previous.canEdit === canEdit &&
      previous.canRefresh === canRefresh &&
      previous.authorizationVersion === authorizationVersion
    )
      return
    previousCapabilitiesRef.current = {
      canEdit,
      canRefresh,
      authorizationVersion,
    }

    if (!canRefresh) {
      clearRefreshPollTimers()
      setRefreshTilesPhase('idle')
      setRefreshTilesNotice(null)
    }
    const editAuthorizationChanged =
      previous.canEdit !== canEdit || previous.authorizationVersion !== authorizationVersion
    if (!editAuthorizationChanged) return

    ++accessEpochRef.current
    ++loadEpochRef.current
    editRevisionRef.current = 0
    savedRevisionRef.current = 0
    clearAutosaveTimer()
    clearRefreshPollTimers()
    setHydratedAuthorizationVersion(null)
    // Through `commitDashboard` so the ref is null BEFORE the reload below
    // starts: a capability transition deliberately clears the canvas, so a
    // failure during its reload has nothing left to preserve and must stay
    // terminal.
    commitDashboard(null)
    setLiveTiles([])
    setIsEditing(false)
    setIsShareOpen(false)
    setPendingTitle(null)
    setShowDeleteConfirm(false)
    setLayoutWorkState('clean')
    setAutoSaveStatus('idle')
    setAutosaveErrorMessage(null)
    setIsPublishOpen(false)
    setRestoreUndo(null)
    setRefreshTilesPhase('idle')
    setRefreshTilesNotice(null)
    setVersionConflict(false)
    setLoadFailure(null)
    setError(null)

    let cancelled = false
    void loadDashboard({ resetFilters: true }).then((loaded) => {
      if (!cancelled && canEdit && loaded) {
        setHydratedAuthorizationVersion(authorizationVersion)
      }
    })
    return () => {
      cancelled = true
    }
  }, [
    canEdit,
    canRefresh,
    authorizationVersion,
    clearAutosaveTimer,
    clearRefreshPollTimers,
    commitDashboard,
    loadDashboard,
  ])

  useEffect(() => {
    let cancelled = false

    async function loadInitialDashboard() {
      if (!dashboardId) return
      if (invalidShareToken) {
        setShareUnavailable(true)
        return
      }
      try {
        const loaded = shareToken
          ? await getDashboard(workspaceId, dashboardId, { shareToken })
          : readerSource
            ? await getDashboard(workspaceId, dashboardId, { source: readerSource })
            : await getDashboard(workspaceId, dashboardId)
        if (cancelled) return
        commitDashboard(loaded)
        setLiveTiles(loaded.layout)
        setIsDeleted(Boolean(loaded.soft_deleted_at))
        setLoadFailure(null)
        currentVersionRef.current = loaded.version
        setDashboardVersion(loaded.version)
        clearTileReads()
        const controls = initialControlState(loaded)
        setSavedDateRange(controls.dateRange)
        setSavedFilters(controls.filters)
        setActiveDateRange(controls.dateRange)
        setActiveFilters(controls.filters)
      } catch (err) {
        if (!cancelled) {
          // Terminal for every kind, unchanged. This is the load that
          // ESTABLISHES what belongs on screen, so anything already rendered
          // came from a previous route or hydration and is not a stale version
          // of this dashboard to fall back on. (`App.tsx` keys the page on the
          // pathname so it remounts anyway — this states the guarantee locally
          // instead of depending on that.)
          applyLoadFailure(err, { preserveRendered: false })
        }
      }
    }

    void loadInitialDashboard()
    return () => {
      cancelled = true
    }
  }, [workspaceId, dashboardId, shareToken, readerSource, invalidShareToken, applyLoadFailure, commitDashboard, clearTileReads])

  const [, setReportDataset] = useContext(ReportDatasetContext)
  const authorizedDatasetId =
    dashboard?.workspace_id === workspaceId && dashboard.id === dashboardId &&
    dashboard.dataset_id === datasetId ? datasetId : null

  useEffect(() => {
    // Share-link hydration is token-scoped and must not make a second,
    // ambient-session Dataset metadata request. Authenticated detail routes
    // also wait for primary Dashboard authorization before issuing a child
    // Dataset request.
    if (!authorizedDatasetId || shareToken || invalidShareToken) return
    let cancelled = false
    const accessEpoch = accessEpochRef.current
    getDashboardDataset(workspaceId, authorizedDatasetId)
      .then((loaded) => {
        if (cancelled || accessEpoch !== accessEpochRef.current) return
        setDatasetSummary(loaded)
        setReportDataset({
          datasetId: authorizedDatasetId,
          name: datasetTitle(loaded),
          schema_version: loaded.schema_version ?? '',
          canChat: loaded.can_chat === true,
        })
      })
      .catch(() => {
        if (!cancelled && accessEpoch === accessEpochRef.current) setDatasetSummary(null)
      })
    return () => {
      cancelled = true
      setReportDataset(null)
    }
  }, [workspaceId, authorizedDatasetId, shareToken, invalidShareToken, setReportDataset])

  // The `breakdown` a tile's request carries: undefined unless the tile is
  // grouped by a non-default column, so other tiles' requests are unchanged.
  const breakdownParamFor = useCallback((tileId: string): string | undefined => {
    const tile = liveTilesRef.current.find((item) => item.i === tileId)
    return breakdownRequestParam(tile ? getBreakdown(tile) : null, tileBreakdownsRef.current[tileId])
  }, [])

  const loadTileData = useCallback(
    (tileId: string) => {
      if (!dashboardId) {
        return Promise.resolve(null)
      }
      const payload = periodTileQuery(activeDateRange, activeFilters)
      const breakdown = breakdownParamFor(tileId)
      const breakdownOption = breakdown ? { breakdown } : {}
      if (shareToken) {
        return fetchTileData(workspaceId, dashboardId, tileId, payload, { shareToken, ...breakdownOption })
      }
      if (readerSource) {
        return fetchTileData(workspaceId, dashboardId, tileId, payload, {
          source: readerSource,
          ...breakdownOption,
        })
      }
      if (breakdown) {
        return fetchTileData(workspaceId, dashboardId, tileId, payload, { breakdown })
      }
      return fetchTileData(workspaceId, dashboardId, tileId, payload)
    },
    [workspaceId, dashboardId, activeFilters, activeDateRange, shareToken, readerSource, breakdownParamFor],
  )

  const hasActiveControls = activeFilters.length > 0 || activeDateRange !== null
  const controlPeriod = getControlPeriod(dashboard?.controls)
  const periodReadIds = new Set(liveTiles
    .filter((tile) => needsPeriodRead(tile, controlPeriod))
    .map((tile) => tile.i))
  const { data: tileFilterData, loading: loadingTileIds } = visibleTileReads(
    liveTiles, tileReads, tileBreakdowns, hasActiveControls, periodReadIds,
  )

  // A single-tile grouping can supersede part of a period or filter request.
  // Only the last request for that tile may change its result or its selection.
  const readTile = useCallback(async (tileId: string, onFailure?: () => void) => {
    const accessEpoch = accessEpochRef.current
    const token = Symbol()
    readTokens.current.set(tileId, token)
    const breakdown = breakdownParamFor(tileId)
    const data = await loadTileData(tileId).catch(() => null)
    if (accessEpoch !== accessEpochRef.current || readTokens.current.get(tileId) !== token) return
    readTokens.current.delete(tileId)
    if (onFailure && tileDataRefreshFailed(data)) {
      onFailure()
      return
    }
    setTileReads((prev) => ({ ...prev, [tileId]: { breakdown, data } }))
  }, [breakdownParamFor, loadTileData])

  // What this effect is keyed on decides how often the customer's warehouse is
  // queried, because it runs one query per tile. It was keyed on the whole
  // `liveTiles` array, whose identity changes on every drag, rename and
  // refresh-status poll — and "Refresh tiles" polls six times. One click
  // therefore sent eight tile queries per tick into a pooler already running
  // the refresh itself; two of sixteen came back as connection errors, and a
  // failed request degrades a tile to its saved all-time result. That is how a
  // button that refreshes eight tiles reported a dead database and showed
  // all-time numbers under a bar reading "Last 30 days".
  //
  // Keyed on *which* tiles exist instead, plus a nonce the events that genuinely
  // need fresh data bump.
  const pinTileIdsKey = liveTiles
    .filter((tile) => tile.item_type !== 'decoration' && !tile.pin_unavailable)
    .map((tile) => tile.i)
    .join('|')
  const periodReadKey = [...periodReadIds].join('|')

  useEffect(() => {
    if (!dashboardId) return
    const tokens = readTokens.current
    const periodReads = new Set(periodReadKey.split('|'))
    for (const tileId of pinTileIdsKey.split('|').filter(Boolean)) {
      if (hasActiveControls || periodReads.has(tileId) || breakdownParamFor(tileId) !== undefined) {
        void readTile(tileId)
      }
    }
    return () => tokens.clear()
  }, [dashboardId, pinTileIdsKey, periodReadKey, hasActiveControls, tileDataNonce, readTile, breakdownParamFor])

  function writeTileBreakdown(tileId: string, column: string | undefined) {
    const next = { ...tileBreakdownsRef.current }
    if (column === undefined) delete next[tileId]
    else next[tileId] = column
    tileBreakdownsRef.current = next
    setTileBreakdowns(next)
  }

  // A tile's breakdown dropdown changed: keep the new selection and fetch that
  // tile alone. If the fetch fails the tile keeps the grouping it showed before.
  function handleBreakdownChange(tileId: string, column: string) {
    if (!dashboardId) return
    const previous = tileReads[tileId]
    writeTileBreakdown(tileId, column)
    void readTile(tileId, () => {
      writeTileBreakdown(tileId, previous?.breakdown)
      // The prior period read may itself have been in flight. Don't leave
      // the tile waiting on a request that this grouping just superseded.
      if (!previous && (hasActiveControls || periodReadIds.has(tileId))) {
        setTileReads((prev) => ({ ...prev, [tileId]: { data: null } }))
      }
      setError('Could not load that grouping. The previous grouping is still selected.')
    })
  }

  // The save body shared by the debounced timer, the unmount flush is a
  // separate fire-and-forget call (it has no state left to update), the
  // explicit Retry action on a failed autosave, and the Publish dialog's
  // pre-flush. Always reads the LATEST tiles/title from refs rather than
  // taking them as arguments, so whichever caller fires it never races a
  // more recent edit.
  const performAutosaveNow = useCallback(async (): Promise<number> => {
    while (autosaveInFlightRef.current) {
      try {
        await autosaveInFlightRef.current
      } catch {
        // The earlier save already surfaced its own failure. A newer edit
        // still gets a chance to save against the unchanged server version.
      }
    }
    if (editRevisionRef.current <= savedRevisionRef.current) {
      return currentVersionRef.current
    }
    const { workspaceId: ws, dashboardId: id } = idsRef.current
    if (!id) return currentVersionRef.current
    const plain = toPersistedLayout(liveTilesRef.current)
    const revision = editRevisionRef.current
    const accessEpoch = accessEpochRef.current
    const save = async (): Promise<number> => {
      try {
        setLayoutWorkState('clean')
        setAutoSaveStatus('saving')
        const updated = await saveDashboard(ws, id, {
          title: pendingTitleRef.current ?? undefined,
          layout: plain,
          // Read at fire time: a controls PUT may bump the version while
          // the debounce is pending, and a stale capture would 409.
          expected_version: currentVersionRef.current,
        })
        if (accessEpoch !== accessEpochRef.current) return updated.version
        commitDashboard(updated)
        currentVersionRef.current = updated.version
        setDashboardVersion(updated.version)
        savedRevisionRef.current = revision
        if (revision === editRevisionRef.current) {
          setLiveTiles(updated.layout)
          setLayoutWorkState('clean')
          setAutoSaveStatus('saved')
          setTimeout(() => {
            if (editRevisionRef.current === revision) setAutoSaveStatus('idle')
          }, 2000)
        }
        setAutosaveErrorMessage(null)
        return updated.version
      } catch (err) {
        if (accessEpoch !== accessEpochRef.current) throw err
        setLayoutWorkState('failed')
        if (err instanceof DashboardsApiError && err.status === 409) {
          setVersionConflict(true)
          setAutosaveErrorMessage(null)
        } else {
          setAutosaveErrorMessage(
            autosaveFailureMessage(err instanceof DashboardsApiError ? err.status : null),
          )
        }
        setAutoSaveStatus('idle')
        throw err
      }
    }
    const pending = save()
    autosaveInFlightRef.current = pending
    try {
      return await pending
    } finally {
      if (autosaveInFlightRef.current === pending) autosaveInFlightRef.current = null
    }
  }, [commitDashboard, setDashboardVersion, setLiveTiles])

  const scheduleAutosave = useCallback(
    (tiles: HydratedLayoutItem[]) => {
      if (!effectiveCanEdit) return
      ++editRevisionRef.current
      clearAutosaveTimer()
      setLayoutWorkState('pending')
      // `tiles` is already reflected in `liveTilesRef` by the time this
      // fires (800ms is well past the render the caller's `setLiveTiles`
      // triggers) — `performAutosaveNow` reads the ref, not this argument.
      void tiles
      autosaveTimer.current = setTimeout(() => {
        autosaveTimer.current = null
        void performAutosaveNow().catch(() => {})
      }, 800)
    },
    [effectiveCanEdit, clearAutosaveTimer, performAutosaveNow],
  )

  /** Flushes any pending debounced autosave immediately and resolves with the
   * dashboard's current version — used by the Publish dialog, which must
   * check readiness (and later publish) against the reader's latest edits,
   * not a version that is still sitting in an 800ms debounce. Resolves even
   * if the flush itself fails, since the caller's own next step (re-fetching
   * readiness) will surface the true state either way. */
  const flushAutosave = useCallback(async (): Promise<number> => {
    if (
      autosaveTimer.current ||
      autosaveInFlightRef.current ||
      editRevisionRef.current > savedRevisionRef.current
    ) {
      clearAutosaveTimer()
      try {
        await performAutosaveNow()
      } catch {
        // Surfaced already via `autosaveErrorMessage` / the conflict toast.
      }
    }
    return currentVersionRef.current
  }, [clearAutosaveTimer, performAutosaveNow])

  function handleLayoutChange(newLayout: Layout[]) {
    if (!activeEditing) return
    setLiveTiles((prev) => {
      const updated: HydratedLayoutItem[] = prev.map((tile) => {
        const pos = newLayout.find((l) => l.i === tile.i)
        if (!pos) return tile
        return { ...tile, x: pos.x, y: pos.y, w: pos.w, h: pos.h }
      })
      scheduleAutosave(updated)
      return updated
    })
  }

  function handleRemoveTile(pinId: string) {
    if (!activeEditing) return
    setLiveTiles((prev) => {
      const updated = prev.filter((t) => t.i !== pinId)
      scheduleAutosave(updated)
      return updated
    })
  }

  function handleSwapTile(pinId: string, spec: Record<string, unknown>) {
    if (!activeEditing) return
    setLiveTiles((prev) => {
      const updated = prev.map((tile) =>
        tile.i === pinId
          ? {
              ...tile,
              widget_override: spec,
              widget_spec: spec,
            }
          : tile,
      )
      scheduleAutosave(updated)
      return updated
    })
  }

  function handleRenameTile(pinId: string, title: string) {
    if (!activeEditing) return
    setLiveTiles((prev) => {
      const updated = prev.map((tile) =>
        tile.i === pinId ? { ...tile, pin_title: title, pin_title_override: title } : tile,
      )
      scheduleAutosave(updated)
      return updated
    })
  }

  async function handleReorderColumns(pinId: string, orderedKeys: string[]) {
    if (!activeEditing) return
    const tile = liveTiles.find((item) => item.i === pinId)
    const spec = tile?.widget_spec
    if (!tile || !spec || !isTabularSpec(spec) || tile.widget_override) return
    const nextSpec = applyColumnOrderToSpec(spec, orderedKeys)
    if (!nextSpec) return
    const previousSpec = spec
    const previous = tileReads[pinId]
    const overlaySpec = previous?.data?.widget_spec
    const ordered = overlaySpec && applyColumnOrderToSpec(overlaySpec, orderedKeys)
    const overlay = previous?.data && ordered
      ? { ...previous, data: { ...previous.data, widget_spec: ordered } }
      : null
    setLiveTiles((prev) =>
      prev.map((item) => (item.i === pinId ? { ...item, widget_spec: nextSpec } : item)),
    )
    if (overlay) {
      setTileReads((prev) => prev[pinId] === previous ? { ...prev, [pinId]: overlay } : prev)
    }
    try {
      await reorderTileColumns(workspaceId, pinId, orderedKeys)
    } catch (error) {
      setLiveTiles((prev) =>
        prev.map((item) => (item.i === pinId && item.widget_spec === nextSpec
          ? { ...item, widget_spec: previousSpec }
          : item)),
      )
      if (overlay) {
        setTileReads((prev) => prev[pinId] === overlay ? { ...prev, [pinId]: previous } : prev)
      }
      console.error('Failed to reorder columns', error)
    }
  }

  const controlDeclarations = useMemo(() => getControlDeclarations(dashboard), [dashboard])
  const loadFilterValues = useCallback(
    (column: string, upstream: DashboardFilter[]) => {
      if (!dashboardId) {
        return Promise.reject(new Error('Dashboard not loaded'))
      }
      return fetchFilterValues(workspaceId, dashboardId, column, upstream, {
        shareToken,
      })
    },
    [workspaceId, dashboardId, shareToken],
  )

  async function handleDeclareControl(declaration: ControlFilterDeclaration) {
    if (!dashboardId || !activeEditing) return
    try {
      const updated = await updateDashboardControls(
        workspaceId,
        dashboardId,
        upsertDeclaration(controlDeclarations, declaration),
      )
      // Persisting controls bumps the dashboard version server-side; track it
      // without clobbering liveTiles (edit mode may hold unsaved layout).
      setDashboard((prev) =>
        prev ? { ...prev, controls: updated.controls, version: updated.version } : updated,
      )
      currentVersionRef.current = updated.version
      setDashboardVersion(updated.version)
    } catch {
      setError('Could not save filter settings.')
    }
  }

  function handleApplyFilter(filter: DashboardFilter) {
    clearTileReads()
    setActiveFilters((prev) => {
      const previous = prev.find((item) => item.column === filter.column)
      const next = [...prev.filter((item) => item.column !== filter.column), filter]
      if (previous && sameValueSet(previous.values, filter.values)) {
        return next
      }
      // The parent selection changed — child selections picked under the old
      // context are likely out of scope and would AND tiles down to nothing.
      return dropStaleDescendantSelections(next, filter.column, controlDeclarations)
    })
  }

  function handleRemoveFilter(column: string) {
    clearTileReads()
    setActiveFilters((prev) =>
      dropStaleDescendantSelections(
        prev.filter((item) => item.column !== column),
        column,
        controlDeclarations,
      ),
    )
  }

  function handleApplyDateRange(dateRange: DashboardDateRange | null) {
    clearTileReads()
    setActiveDateRange(dateRange)
  }

  function handleRemoveDateRange() {
    clearTileReads()
    setActiveDateRange(null)
  }

  const scheduleRefreshStatusPolls = useCallback(function poll(
    targetPinIds: string[] | null, attemptsLeft = 6, signal?: AbortSignal,
  ) {
    clearRefreshPollTimers()
    if (attemptsLeft <= 0) {
      setRefreshTilesPhase('idle')
      setRefreshTilesNotice('Refresh queued. Check back in a moment.')
      return
    }
    refreshPollTimers.current.push(
      setTimeout(() => {
        void (async () => {
          if (signal?.aborted) return
          const loaded = await loadDashboard({ preserveTileData: true, signal })
          if (signal?.aborted) return
          if (!loaded) {
            // A preserved (retryable) failure leaves the dashboard on screen and
            // is worth another attempt — the refresh it is polling for may still
            // land. A TERMINAL one is not: access was revoked or the row is gone,
            // so the remaining attempts would fire authenticated requests at a
            // resource this reader provably cannot read, and re-render the
            // terminal screen once per attempt. `dashboardRef` is null in exactly
            // that case.
            if (dashboardRef.current === null) {
              setRefreshTilesPhase('idle')
              return
            }
            poll(targetPinIds, attemptsLeft - 1, signal)
            return
          }
          const stillRefreshing = loaded.layout.some(
            (tile) => targetPinIds
              ? targetPinIds.includes(tile.i) && tile.refresh_status === 'refreshing'
              : awaitingFirstResult(tile),
          )
          if (stillRefreshing) {
            poll(targetPinIds, attemptsLeft - 1, signal)
            return
          }
          setRefreshTilesPhase('idle')
          setRefreshTilesNotice(targetPinIds ? 'Tile refresh finished.' : null)
          // The tiles hold new numbers now, so the control-filtered view has to
          // be recomputed — once, here, rather than on every poll tick.
          clearTileReads()
        })()
      }, targetPinIds ? 1500 : Math.min(1500 * 2 ** (6 - attemptsLeft), 15_000)),
    )
  }, [clearRefreshPollTimers, loadDashboard, clearTileReads])

  // A file replacement may already be in progress when the Report opens.
  // Observe that work without queuing another read or overwriting local edits.
  const waitingForResults = liveTiles.some(awaitingFirstResult)
  useEffect(() => {
    if (!waitingForResults || activeEditing || refreshTilesPhase !== 'idle') return
    const controller = new AbortController()
    scheduleRefreshStatusPolls(null, 6, controller.signal)
    return () => controller.abort()
  }, [waitingForResults, activeEditing, refreshTilesPhase, scheduleRefreshStatusPolls])

  async function handleRefreshTiles() {
    if (!effectiveCanRefresh || refreshTilesPhase !== 'idle' || liveTiles.length === 0) return
    const uniquePinIds = [
      ...new Set(liveTiles.filter((tile) => tile.item_type !== 'decoration').map((tile) => tile.i)),
    ]
    setRefreshTilesPhase('queueing')
    setRefreshTilesNotice(null)
    let enteredRefreshingState = false
    try {
      const results = await Promise.allSettled(
        uniquePinIds.map((pinId) => triggerRefresh(workspaceId, pinId)),
      )
      const queued = results.filter((result) => result.status === 'fulfilled').length
      if (queued === 0) {
        setRefreshTilesNotice('Could not queue tile refreshes.')
        setRefreshTilesPhase('idle')
        return
      }
      const queuedPinIds = uniquePinIds.filter(
        (_pinId, index) => results[index]?.status === 'fulfilled',
      )
      setLiveTiles((prev) =>
        prev.map((tile) =>
          queuedPinIds.includes(tile.i) ? { ...tile, refresh_status: 'refreshing' } : tile,
        ),
      )
      setRefreshTilesPhase('refreshing')
      enteredRefreshingState = true
      setRefreshTilesNotice(
        queued === uniquePinIds.length
          ? `Refreshing ${queued} tile${queued === 1 ? '' : 's'}…`
          : `Refreshing ${queued} of ${uniquePinIds.length} tiles…`,
      )
      scheduleRefreshStatusPolls(queuedPinIds)
    } finally {
      if (!enteredRefreshingState) {
        setRefreshTilesPhase('idle')
      }
    }
  }

  async function handleExplicitSave() {
    if (!dashboardId || !dashboard || !activeEditing) return
    clearAutosaveTimer()
    const priorLayoutWorkState = layoutWorkState
    setLayoutWorkState('clean')
    setIsBusy(true)
    try {
      const plain = toPersistedLayout(liveTiles)
      const updated = await saveDashboard(workspaceId, dashboardId, {
        title: pendingTitle ?? undefined,
        layout: plain,
        expected_version: currentVersionRef.current,
      })
      commitDashboard(updated)
      setLiveTiles(updated.layout)
      currentVersionRef.current = updated.version
      setDashboardVersion(updated.version)
      setSavedDateRange(activeDateRange)
      setSavedFilters(activeFilters)
      setPendingTitle(null)
      pendingTitleRef.current = null
      setIsEditing(false)
    } catch (err) {
      if (priorLayoutWorkState !== 'clean') {
        setLayoutWorkState('failed')
      }
      if (err instanceof DashboardsApiError && err.status === 409) {
        setVersionConflict(true)
      } else {
        setError('Could not save report.')
      }
    } finally {
      setIsBusy(false)
    }
  }

  // The readiness fetch, blocker/gap/source-outage acknowledgement, and the
  // publish call itself all live in `PublishDialog` — it is the one place
  // that knows the full refusal vocabulary. The page's job is just to open
  // it, and to give it the three recoverable actions a blocker can trigger.
  function openPublishDialog() {
    if (!dashboardId || !dashboard || !effectiveCanEdit || activeEditing) return
    setIsPublishOpen(true)
  }

  const handleRefreshTileForPublish = useCallback(
    async (tileId: string) => {
      await triggerRefresh(workspaceId, tileId)
    },
    [workspaceId],
  )

  const handleSelectTileForPublish = useCallback(
    (tileId: string) => {
      scrollCanvasObjectIntoView({ id: tileId, kind: 'tile' })
    },
    [],
  )

  const handlePublished = useCallback(() => {
    void loadDashboard({ resetFilters: false, preserveTileData: true })
  }, [loadDashboard])

  // "Use this title" (REP-012 / UX 8.1) accepts a title inline inside the
  // Publish dialog via the same editor update client `handleExplicitSave`
  // uses — sync the page's own title/version state the same way
  // `ShareDialog`'s `onUpdated` does, so a later save doesn't fight a stale
  // `currentVersionRef`.
  const handleTitleAcceptedForPublish = useCallback(
    (updated: HydratedDashboard) => {
      commitDashboard(updated)
      setDashboardVersion(updated.version)
      currentVersionRef.current = updated.version
    },
    [commitDashboard, setDashboardVersion],
  )

  async function handleOpenVersionHistory() {
    if (!dashboardId) return
    setIsVersionHistoryOpen(true)
    setRestoreConfirmVersion(null)
    setPublicationBusy(true)
    setError(null)
    try {
      setReportVersions(await listReportVersions(workspaceId, dashboardId))
    } catch {
      setError('Could not load report history.')
    } finally {
      setPublicationBusy(false)
    }
  }

  async function handleRefreshPublishedReport() {
    if (!dashboardId || !dashboard?.published_version || !effectiveCanEdit) return
    setPublicationBusy(true)
    setError(null)
    setRefreshTilesNotice(null)
    const access = accessEpochRef.current
    try {
      const result = await refreshPublishedReport(workspaceId, dashboardId)
      if (access !== accessEpochRef.current) return
      await loadDashboard({ resetFilters: false })
      if (access !== accessEpochRef.current) return
      if (result.status === 'failed') {
        setError('Published refresh failed. Viewers still have the last successful results.')
      } else {
        setRefreshTilesNotice('Published data refreshed.')
      }
    } catch (err) {
      if (access !== accessEpochRef.current) return
      if (err instanceof DashboardsApiError && err.status === 409) {
        setVersionConflict(true)
      } else {
        setError('Could not refresh the published report.')
      }
    } finally {
      setPublicationBusy(false)
    }
  }

  async function handleRefreshSchedule(schedule: 'off' | 'daily') {
    if (!dashboardId || !dashboard || !effectiveCanEdit) return
    setPublicationBusy(true)
    setError(null)
    try {
      const updated = await updateReportRefreshPolicy(workspaceId, dashboardId, {
        freshness_policy_seconds: dashboard.freshness_policy_seconds ?? 86_400,
        refresh_schedule: schedule,
      })
      commitDashboard(updated)
    } catch {
      setError('Could not update the report refresh schedule.')
    } finally {
      setPublicationBusy(false)
    }
  }

  function downloadExport(blob: Blob, filename: string) {
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = filename
    anchor.click()
    URL.revokeObjectURL(url)
  }

  function activeExportQuery() {
    return periodTileQuery(activeDateRange, activeFilters)
  }

  async function handleExportPdf() {
    if (!dashboardId || !dashboard?.published_version) return
    setExportBusy(true)
    setError(null)
    try {
      const file = await exportPublishedReportPdf(
        workspaceId,
        dashboardId,
        activeExportQuery(),
        shareToken ? { shareToken } : undefined,
      )
      downloadExport(file.blob, file.filename)
    } catch (err) {
      if (err instanceof DashboardsApiError && err.status === 403) {
        applyLoadFailure(err, { preserveRendered: true })
      } else {
        setError('Could not export the published report.')
      }
    } finally {
      setExportBusy(false)
    }
  }

  async function handleExportCsv(tileId: string, source: 'draft' | 'published') {
    if (!dashboardId) return
    setExportBusy(true)
    setError(null)
    try {
      const file = await exportDashboardTileCsv(
        workspaceId,
        dashboardId,
        tileId,
        activeExportQuery(),
        // A viewer never has a draft to export — only an editor's request can
        // legitimately ask for one.
        {
          source:
            readerView === 'draft' ? 'draft' : shareToken || !effectiveCanEdit ? 'published' : source,
          ...(shareToken ? { shareToken } : {}),
          ...(breakdownParamFor(tileId) ? { breakdown: breakdownParamFor(tileId) } : {}),
        },
      )
      downloadExport(file.blob, file.filename)
    } catch (err) {
      if (err instanceof DashboardsApiError && err.status === 403) {
        applyLoadFailure(err, { preserveRendered: true })
      } else {
        setError('Could not export this data artifact.')
      }
    } finally {
      setExportBusy(false)
    }
  }

  /** Whether restoring right now would overwrite unpublished draft work —
   * the signal that decides whether "Restore as draft" needs a confirm step
   * at all. */
  function isDraftDirtyForRestore(): boolean {
    return (
      Boolean(dashboard?.has_unpublished_changes) ||
      layoutWorkState !== 'clean' ||
      autoSaveStatus === 'saving'
    )
  }

  /** Entry point for the "Restore as draft" button on a version row. A clean
   * draft has nothing to lose, so it restores immediately; a dirty one swaps
   * the row into an in-app confirm state instead of a native
   * `window.confirm` (off-brand, and silently auto-dismissed in embedded
   * browsers — see the live P9 defect). */
  function handleRestoreButtonClick(reportVersion: number) {
    if (!isDraftDirtyForRestore()) {
      void handleRestoreReportVersion(reportVersion)
      return
    }
    setRestoreConfirmVersion(reportVersion)
  }

  async function handleRestoreReportVersion(reportVersion: number) {
    if (!dashboardId || !dashboard || !effectiveCanEdit) return
    setRestoreConfirmVersion(null)
    // The restored version supersedes whatever is mid-debounce — cancel it
    // rather than flush it, or a stale autosave could land right after the
    // restore and clobber it back out.
    clearAutosaveTimer()
    setLayoutWorkState('clean')
    setPublicationBusy(true)
    setError(null)
    try {
      const restored = await restoreReportVersion(workspaceId, dashboardId, reportVersion, {
        expected_version: currentVersionRef.current,
      })
      commitDashboard(restored)
      setLiveTiles(restored.layout)
      currentVersionRef.current = restored.version
      setDashboardVersion(restored.version)
      clearTileReads()
      tileBreakdownsRef.current = {}
      setTileBreakdowns({})
      setIsVersionHistoryOpen(false)
      setIsEditing(true)
      if (restored.operation_id) {
        setRestoreUndo({ operationId: restored.operation_id, restoredVersion: reportVersion })
      }
    } catch (err) {
      if (err instanceof DashboardsApiError && err.status === 409) {
        setVersionConflict(true)
      } else {
        setError('Could not restore that report version.')
      }
    } finally {
      setPublicationBusy(false)
    }
  }

  async function handleUndoRestore() {
    if (!dashboardId || !restoreUndo) return
    setPublicationBusy(true)
    setError(null)
    try {
      const result = await undoDashboardOperation(workspaceId, dashboardId, restoreUndo.operationId)
      commitDashboard(result.dashboard)
      setLiveTiles(result.dashboard.layout)
      currentVersionRef.current = result.dashboard.version
      setDashboardVersion(result.dashboard.version)
      clearTileReads()
      tileBreakdownsRef.current = {}
      setTileBreakdowns({})
      setRestoreUndo(null)
    } catch {
      setError('Could not undo the restore.')
    } finally {
      setPublicationBusy(false)
    }
  }

  const handleCancelEdit = useCallback(() => {
    clearAutosaveTimer()
    setLayoutWorkState('clean')
    setAutoSaveStatus('idle')
    setAutosaveErrorMessage(null)
    setPendingTitle(null)
    pendingTitleRef.current = null
    setLiveTiles(dashboard?.layout ?? [])
    setActiveDateRange(savedDateRange)
    clearTileReads()
    tileBreakdownsRef.current = {}
    setTileBreakdowns({})
    setActiveFilters(savedFilters)
    setIsEditing(false)
  }, [
    clearAutosaveTimer,
    dashboard?.layout,
    savedDateRange,
    savedFilters,
    setLiveTiles,
    clearTileReads,
  ])

  async function handleDelete() {
    if (!dashboardId || isBusy || !activeEditing) return
    setIsBusy(true)
    setError(null)
    try {
      await softDeleteDashboard(workspaceId, dashboardId)
      setIsDeleted(true)
    } catch {
      setError('Could not move report to Trash.')
    } finally {
      setIsBusy(false)
    }
  }

  async function handleRestore() {
    if (!dashboardId || isBusy || !effectiveCanEdit) return
    setIsBusy(true)
    setError(null)
    try {
      const restored = await restoreDashboard(workspaceId, dashboardId)
      commitDashboard(restored)
      setLiveTiles(restored.layout)
      currentVersionRef.current = restored.version
      setDashboardVersion(restored.version)
      clearTileReads()
      tileBreakdownsRef.current = {}
      setTileBreakdowns({})
      setIsDeleted(false)
    } catch {
      setError('Could not restore report.')
    } finally {
      setIsBusy(false)
    }
  }

  const isRefreshingTiles = refreshTilesPhase !== 'idle'
  const refreshTilesButtonLabel =
    refreshTilesPhase === 'queueing'
      ? 'Queueing refresh…'
      : refreshTilesPhase === 'refreshing'
        ? 'Refreshing tiles…'
        : editingPublishedReport ? 'Refresh draft' : 'Refresh tiles'
  const editIntent = new URLSearchParams(location.search).get('edit') === '1'
  const handledEditIntentRef = useRef<string | null>(null)

  useEffect(() => {
    const intentKey = `${dashboardId ?? ''}:${location.search}`
    if (
      editIntent &&
      dashboard &&
      effectiveCanEdit &&
      !isDeleted &&
      handledEditIntentRef.current !== intentKey
    ) {
      setIsEditing(true)
      handledEditIntentRef.current = intentKey
    }
  }, [dashboard, dashboardId, editIntent, effectiveCanEdit, isDeleted, location.search])

  // A link to one Report view (`?tile=<id>`, as MCP tool results carry) scrolls that
  // view into sight once the Report is on screen.
  const linkedTile = linkedTileId(location.search)
  const linkedTileShown = dashboard !== null && shouldScrollToLinkedTile(readerView, linkedTile)
  useEffect(() => {
    if (linkedTileShown && linkedTile) scrollCanvasObjectIntoView({ id: linkedTile, kind: 'tile' })
  }, [linkedTileShown, linkedTile])

  // The conversation canvas's toolbar Publish… action can't render the
  // dialog itself (it lives in a different route tree), so it navigates here
  // with `?publish=1` instead. Unlike `edit=1` above, this one is consumed
  // and then stripped from the URL — a reload or back-forward into this
  // entry should not silently reopen the dialog.
  const publishIntent = new URLSearchParams(location.search).get('publish') === '1'
  const handledPublishIntentRef = useRef<string | null>(null)

  useEffect(() => {
    if (!publishIntent || !dashboard) return
    const intentKey = `${dashboardId ?? ''}:${location.search}`
    if (handledPublishIntentRef.current === intentKey) return
    handledPublishIntentRef.current = intentKey
    if (effectiveCanEdit && !isDeleted) {
      setIsPublishOpen(true)
    }
    const nextParams = new URLSearchParams(location.search)
    nextParams.delete('publish')
    const nextSearch = nextParams.toString()
    navigate(
      { pathname: location.pathname, search: nextSearch ? `?${nextSearch}` : '', hash: location.hash },
      { replace: true },
    )
  }, [
    publishIntent,
    dashboard,
    dashboardId,
    effectiveCanEdit,
    isDeleted,
    location.pathname,
    location.search,
    location.hash,
    navigate,
  ])

  // The conversation and draft preview both open sharing without changing the layout.
  const shareIntent = new URLSearchParams(location.search).get('share') === '1'
  const handledShareIntentRef = useRef<string | null>(null)

  useEffect(() => {
    if (!shareIntent || !dashboard) return
    const intentKey = `${dashboardId ?? ''}:${location.search}`
    if (handledShareIntentRef.current === intentKey) return
    handledShareIntentRef.current = intentKey
    if (canShare) setIsShareOpen(true)
    const nextParams = new URLSearchParams(location.search)
    nextParams.delete('share')
    const nextSearch = nextParams.toString()
    navigate(
      { pathname: location.pathname, search: nextSearch ? `?${nextSearch}` : '', hash: location.hash },
      { replace: true },
    )
  }, [
    shareIntent,
    dashboard,
    dashboardId,
    canShare,
    location.pathname,
    location.search,
    location.hash,
    navigate,
  ])

  const filterOptions = buildFilterOptions(datasetSummary, liveTiles)
  // The Period control is the bar's only date control. What the popover opens
  // on is the viewer's own choice, else the report's period.
  const periodControl = periodChip({
    window: reportWindow(liveTiles, tileFilterData),
    selection: activeDateRange,
    controlPeriod,
    compares: reportCompares(liveTiles),
  })
  const periodSelection = activeDateRange ?? periodSpecToDateRange(controlPeriod)
  const filterDirty =
    isEditing &&
    effectiveCanEdit &&
    (!filtersEqual(activeFilters, savedFilters) ||
      !dateRangeEqual(activeDateRange, savedDateRange))
  const hasStagedDashboardChanges =
    isEditing &&
    effectiveCanEdit &&
    ((pendingTitle !== null && pendingTitle !== dashboard?.title) || filterDirty)
  const hasDirtyDashboardWork = hasStagedDashboardChanges || layoutWorkState !== 'clean'
  const pauseWorkspaceSwitch = useCallback(() => {
    clearAutosaveTimer()
  }, [clearAutosaveTimer])
  const resumeWorkspaceSwitch = useCallback(() => {
    if (layoutWorkState === 'pending') {
      scheduleAutosave(liveTiles)
    }
  }, [layoutWorkState, liveTiles, scheduleAutosave])
  const workspaceSwitchGuard = useMemo<WorkspaceSwitchGuard | null>(
    () =>
      hasDirtyDashboardWork
        ? {
            scopeId: workspaceSwitchGuardScopeId,
            title: 'Discard unsaved report changes?',
            description:
              'Unsaved title, filter, and layout changes will be discarded. Layout changes already saving or saved automatically will stay saved.',
            confirmLabel: 'Discard and switch',
            pause: pauseWorkspaceSwitch,
            resume: resumeWorkspaceSwitch,
          }
        : null,
    [
      hasDirtyDashboardWork,
      pauseWorkspaceSwitch,
      resumeWorkspaceSwitch,
      workspaceSwitchGuardScopeId,
    ],
  )
  useRegisterWorkspaceSwitchGuard(workspaceSwitchGuard)
  const displayTiles = liveTiles.map((tile) => {
    const tileData = tileFilterData[tile.i]
    if (tileData?.empty_reason) {
      return tile
    }
    return tileData?.widget_spec ? { ...tile, widget_spec: tileData.widget_spec } : tile
  })
  const emptyStateReasons = Object.fromEntries(
    liveTiles.map((tile) => {
      const data = tileFilterData[tile.i]
      return [tile.i, periodReadIds.has(tile.i) && data !== undefined && tileDataRefreshFailed(data)
        ? PERIOD_READ_FAILED
        : data?.empty_reason ?? null]
    }),
  )
  // A tile whose filtered view could not be fetched falls back to its saved
  // result, which is a *different window* from the one the control bar is
  // promising. Silently, that reads as the dashboard answering the question it
  // was asked; checkpoint 4 saw all-time numbers under "Last 30 days" this way
  // and nothing on the page admitted it.
  const savedResultNotes = Object.fromEntries(
    liveTiles.map((tile) => [
      tile.i,
      tileFilterData[tile.i] !== undefined && tileDataRefreshFailed(tileFilterData[tile.i])
        ? 'Showing this tile’s saved result — the filtered view could not be loaded.'
        : null,
    ]),
  )
  const filterScopes = Object.fromEntries(
    liveTiles.map((tile) => [
      tile.i,
      // A report view without period slots says so, and a filter on a column
      // the view sets itself says that; see `tileScopeMarker`.
      tileScopeMarker(tile, tileFilterData[tile.i], {
        filters: activeFilters,
        dateRange: activeDateRange,
      }),
    ]),
  )
  // The Reading under each view, with what it was written for; a shared or
  // published report shows it to its readers as the conversation canvas does.
  const readings = Object.fromEntries(
    liveTiles.map((tile) => [
      tile.i,
      readingView(tile, tileFilterData[tile.i], tile.reading ?? null),
    ]),
  )
  const displayTitle = pendingTitle ?? dashboard?.title ?? 'Loading report'
  const reportPath =
    datasetId && dashboardId ? routePath('dashboardDetail', { datasetId, dashboardId }) : ''

  // Edit from the reader view goes straight to the report's conversation.
  // Routing through the plain report page instead would paint the editor's
  // report for a moment before its own redirect to the conversation.
  async function handleEditFromReaderView() {
    if (!datasetId || !dashboardId || openingEditor) return
    if (!useConversationEditor) {
      navigate(reportPath)
      return
    }
    setOpeningEditor(true)
    try {
      const conversationId = await openReportConversation(workspaceId, dashboardId)
      navigate(routePath('datasetConversation', { datasetId, conversationId }), {
        state: { openReport: true },
      })
    } catch {
      setOpeningEditor(false)
      navigate(reportPath)
    }
  }
  const publicationStatus = derivePublicationStatus({
    published_version: dashboard?.published_version ?? null,
    has_unpublished_changes: dashboard?.has_unpublished_changes,
  })
  const publishedRelative = relativeTimeFromNow(dashboard?.published_at)
  const publicationStatusLabel =
    publicationStatus.tone === 'published' && publishedRelative
      ? `${publicationStatus.label} · ${publishedRelative}`
      : publicationStatus.label
  const controlCount = controlDeclarations.length
  const updatedRelative = newestRefreshRelative(liveTiles)
  const dashboardSubtitle =
    liveTiles.length === 0
      ? 'No tiles yet'
      : `${liveTiles.length} tile${liveTiles.length === 1 ? '' : 's'}` +
        (controlCount > 0 ? ` · ${controlCount} control${controlCount === 1 ? '' : 's'}` : '') +
        (updatedRelative ? ` · updated ${updatedRelative}` : '')
  // UX-005 — a dead share is a terminal state, not a dashboard that failed to
  // paint. Returning early is what keeps the rest of the page's chrome off it:
  // rendered inline, the shell still showed a permanent "Loading dashboard"
  // title, a breadcrumb naming the parent Dataset to someone who cannot see it,
  // and a "Read-only viewer" pill for a dashboard that is not there.
  if (shareUnavailable) {
    return (
      <main
        className="reports-page reports-page--unavailable reports-page-migrated-1"
        aria-label="Shared report unavailable"
        style={{ minHeight: '100vh', display: 'grid', placeItems: 'center', padding: 32 }}
      >
        <section
          style={{ maxWidth: 520, padding: 32 }}
         className="reports-page-migrated-2">
          <h1 style={{ margin: '0 0 8px' }} className="reports-page-migrated-3">
            This shared link is no longer available
          </h1>
          <p style={{ margin: 0 }} className="reports-page-migrated-4">
            The link may have been revoked or expired, the report may have been removed, or you may
            not be a member of the workspace it belongs to. Ask whoever shared it for a new link.
          </p>
          <Link to={routePath('datasets')} style={{ display: 'inline-block', marginTop: 16 }}>
            Back to Datasets
          </Link>
        </section>
      </main>
    )
  }

  // UX-007 Slice C item 2 — the authenticated twin of the screen above, and for
  // the same reason. A 403 used to render an inline card and every other load
  // failure a bare crimson line, both under a header titled "Loading dashboard"
  // for a dashboard that will never arrive. One terminal state, four honest
  // identities, and a Retry only where retrying can change the answer.
  if (loadFailure) {
    return (
      <DashboardLoadFailureScreen
        failure={loadFailure}
        datasetId={datasetId}
        shareToken={shareToken}
        onRetry={handleLoadFailureRetry}
      />
    )
  }

  return (
    <div className="reports-page reports-page--detail">
      {/* Version conflict toast */}
      {versionConflict && (
        <div
          data-testid="version-conflict-toast"
          role="alert"
          style={{ position: 'fixed', bottom: 24, right: 24, padding: '12px 16px', zIndex: 200, display: 'flex', alignItems: 'center', gap: 10 }}
         className="reports-page-migrated-6">
          Dashboard updated elsewhere — reload to get the latest version.
          <button
            type="button"
            onClick={() => setVersionConflict(false)}
            style={{ cursor: 'pointer', padding: 0 }}
           className="reports-page-migrated-7">
            ×
          </button>
        </div>
      )}

      {/* Restore-undo toast — a restore replaces the whole draft, so it gets
          its own escape hatch bound to the operation the restore was
          recorded as, distinct from the general operations-history undo. */}
      {restoreUndo && (
        <div
          data-testid="restore-undo-toast"
          role="status"
          style={{ position: 'fixed', bottom: 24, right: 24, padding: '12px 16px', zIndex: 200, display: 'flex', alignItems: 'center', gap: 10 }}
         className="reports-page-migrated-8">
          Restored version {restoreUndo.restoredVersion} as the draft.
          <button
            type="button"
            onClick={() => void handleUndoRestore()}
            disabled={publicationBusy}
            style={{ padding: 0 }}
           className="reports-page-migrated-9">
            Undo
          </button>
          <button
            type="button"
            aria-label="Dismiss"
            onClick={() => setRestoreUndo(null)}
            style={{ cursor: 'pointer', padding: 0 }}
           className="reports-page-migrated-10">
            ×
          </button>
        </div>
      )}

      <header
        style={{
          display: 'flex',
          alignItems: 'flex-start',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 16,
          marginBottom: 24,
        }}
      >
        <div style={{ flex: '1 1 280px', minWidth: 0 }}>
          <Breadcrumbs
            disableLinks={Boolean(shareToken)}
            labels={
              datasetId && datasetSummary?.table_name
                ? { [datasetId]: datasetTitle(datasetSummary) }
                : {}
            }
          />
          {activeEditing ? (
            <input
              data-testid="dashboard-title-input"
              type="text"
              value={pendingTitle ?? dashboard?.title ?? ''}
              onChange={(e) => {
                const title = e.target.value
                pendingTitleRef.current = title
                setPendingTitle(title)
                scheduleAutosave(liveTiles)
              }}
              style={{ padding: '2px 8px', width: '100%', maxWidth: 460 }}
            className="reports-page-migrated-11" />
          ) : (
            <h1
              style={{ margin: '2px 0 0', overflowWrap: 'anywhere', wordBreak: 'break-word' }}
             className="reports-page-migrated-12">
              {displayTitle}
            </h1>
          )}
          {!activeEditing && dashboard && !isDeleted ? (
            <p
              data-testid="dashboard-subtitle"
              style={{ margin: '4px 0 0' }}
             className="reports-page-migrated-13">
              {dashboardSubtitle}
            </p>
          ) : null}
        </div>

        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            flexWrap: 'wrap',
            justifyContent: 'flex-end',
            gap: 8,
            maxWidth: '100%',
          }}
        >
          {effectiveCanEdit && dashboard ? (
            <span
              data-testid="published-version-pill"
              className={`reports-page-migrated-14 reports-page-publication-${publicationStatus.tone}`}
              style={{ padding: '3px 8px' }}
            >
              {publicationStatusLabel}
            </span>
          ) : dashboard?.published_version && readerView !== 'draft' ? (
            <span
              data-testid="published-version-pill"
              style={{ padding: '3px 8px' }}
             className="reports-page-migrated-15">
              Published v{dashboard.published_version}
            </span>
          ) : null}
          {dashboard?.published_refresh_error ? (
            <span
              role="status"
              title={effectiveCanEdit ? dashboard.published_refresh_error : undefined}
              style={{ padding: '3px 8px' }}
             className="reports-page-migrated-16">
              Refresh failed · showing last good
              {dashboard.published_last_refreshed_at
                ? ` · ${relativeTimeFromNow(dashboard.published_last_refreshed_at)}`
                : ''}
            </span>
          ) : null}
          {dashboard?.published_is_stale && !dashboard.published_refresh_error ? (
            <span
              role="status"
              style={{ padding: '3px 8px' }}
             className="reports-page-migrated-17">
              {dashboard.published_refresh_started_at
                ? 'Stale · refreshing in background'
                : 'Stale · background refresh queued'}
            </span>
          ) : null}

          {editingPublishedReport && dashboard && !isDeleted && !activeEditing ? (
            <Select
              aria-label="Published refresh schedule"
              size="compact"
              options={[
                { value: 'off', label: 'Refresh: on open' },
                { value: 'daily', label: 'Refresh: daily' },
              ]}
              value={dashboard.refresh_schedule ?? 'off'}
              disabled={publicationBusy}
              onValueChange={(value) => void handleRefreshSchedule(value as 'off' | 'daily')}
            />
          ) : null}

          {/* Autosave status pill */}
          {autoSaveStatus === 'saved' && (
            <span
              style={{ padding: '3px 8px' }}
             className="reports-page-migrated-19">
              Saved
            </span>
          )}

          {/* Autosave failure — visible and recoverable, not a silent
              `layoutWorkState === 'failed'` with nothing on screen. 409s are
              handled by the version-conflict toast instead. */}
          {activeEditing && autosaveErrorMessage ? (
            <span
              role="alert"
              data-testid="autosave-error"
              style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '3px 8px' }}
             className="reports-page-migrated-20">
              {autosaveErrorMessage}
              <button
                type="button"
                onClick={() => void performAutosaveNow().catch(() => {})}
                style={{ cursor: 'pointer', padding: 0 }}
               className="reports-page-migrated-21">
                Retry
              </button>
            </span>
          ) : null}

          {/* Unsaved changes pill */}
          {activeEditing &&
          ((pendingTitle !== null && pendingTitle !== dashboard?.title) || filterDirty) ? (
            <span
              style={{ padding: '3px 8px' }}
             className="reports-page-migrated-22">
              Unsaved changes
            </span>
          ) : null}

          {/* Read-only viewer pill */}
          {!effectiveCanEdit && !readerView && (
            <span
              style={{ padding: '3px 8px' }}
             className="reports-page-migrated-23">
              Read-only viewer
            </span>
          )}

          {readerView && dashboard && datasetId && dashboardId ? (
            <>
              <div
                role="group"
                aria-label="Version to view"
                data-testid="reader-view-switch"
                className="dl-seg"
              >
                <button
                  type="button"
                  aria-pressed={readerView === 'published'}
                  disabled={readerView === 'draft' && !dashboard.published_version}
                  title={
                    readerView === 'draft' && !dashboard.published_version
                      ? 'Not published yet'
                      : undefined
                  }
                  onClick={() => navigate(readerViewHref(reportPath, 'published'))}
                >
                  Published
                </button>
                <button
                  type="button"
                  aria-pressed={readerView === 'draft'}
                  onClick={() => navigate(readerViewHref(reportPath, 'draft'))}
                >
                  Draft
                </button>
              </div>
              <button
                type="button"
                data-testid="reader-view-edit"
                onClick={() => void handleEditFromReaderView()}
                disabled={openingEditor}
                aria-busy={openingEditor}
                style={{ cursor: 'pointer', padding: '4px 10px' }}
                className="reports-page-migrated-27"
              >
                {openingEditor ? 'Opening…' : 'Edit'}
              </button>
              {previewAction && (
                <button
                  type="button"
                  className="reports-page-migrated-27 px-2.5 py-1"
                  disabled={openingEditor}
                  onClick={() => navigate(reportPath + previewAction.search)}
                >
                  {previewAction.label}
                </button>
              )}
            </>
          ) : null}

          {dashboard && effectiveCanRefresh && !isDeleted && liveTiles.length > 0 && (
            <button
              type="button"
              onClick={handleRefreshTiles}
              disabled={isRefreshingTiles}
              className="report-header-action"
            >
              {refreshTilesButtonLabel}
            </button>
          )}

          {dashboard &&
          !isDeleted &&
          (dashboard.published_version ||
            liveTiles.some((tile) => tile.item_type !== 'decoration')) ? (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <button
                  type="button"
                  disabled={exportBusy}
                  className="report-header-action"
                >
                  {exportBusy ? 'Exporting…' : 'Export'}
                </button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                {dashboard.published_version ? (
                  <DropdownMenuItem onClick={() => void handleExportPdf()}>
                    Published report PDF
                  </DropdownMenuItem>
                ) : null}
                {dashboard.published_version &&
                liveTiles.some((tile) => tile.item_type !== 'decoration') ? (
                  <DropdownMenuSeparator />
                ) : null}
                {liveTiles
                  .filter((tile) => tile.item_type !== 'decoration')
                  .map((tile) =>
                    effectiveCanEdit && dashboard.published_version ? (
                      // An editor looking at a published dashboard can export
                      // either the draft they're editing or what viewers see
                      // — those can disagree, so the label says which.
                      <div key={tile.i}>
                        <DropdownMenuItem onClick={() => void handleExportCsv(tile.i, 'draft')}>
                          {tile.pin_title || 'Data artifact'} CSV (draft)
                        </DropdownMenuItem>
                        <DropdownMenuItem onClick={() => void handleExportCsv(tile.i, 'published')}>
                          {tile.pin_title || 'Data artifact'} CSV (published)
                        </DropdownMenuItem>
                      </div>
                    ) : (
                      <DropdownMenuItem
                        key={tile.i}
                        onClick={() =>
                          void handleExportCsv(tile.i, defaultCsvExportSource(effectiveCanEdit))
                        }
                      >
                        {tile.pin_title || 'Data artifact'} CSV
                      </DropdownMenuItem>
                    ),
                  )}
              </DropdownMenuContent>
            </DropdownMenu>
          ) : null}

          {effectiveCanEdit && dashboard && !isDeleted && !activeEditing && (
            <>
              {dashboard.published_version ? (
                <>
                  <button
                    type="button"
                    onClick={() => void handleRefreshPublishedReport()}
                    disabled={publicationBusy}
                    style={{ padding: '4px 10px' }}
                   className="reports-page-migrated-25">
                    Refresh published
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleOpenVersionHistory()}
                    disabled={publicationBusy}
                    style={{ padding: '4px 10px' }}
                   className="reports-page-migrated-26">
                    History
                  </button>
                </>
              ) : null}
              <button
                type="button"
                data-testid="open-publish-dialog"
                onClick={openPublishDialog}
                style={{ cursor: 'pointer', padding: '4px 10px' }}
               className="reports-page-migrated-27">
                {dashboard.published_version ? 'Republish…' : 'Publish…'}
              </button>
            </>
          )}

          {effectiveCanEdit && dashboard && !isDeleted && !activeEditing && (
            <button
              type="button"
              onClick={() => managingPublication ? void handleEditFromReaderView() : setIsEditing(true)}
              disabled={openingEditor}
              className="report-header-action"
            >
              Edit
            </button>
          )}

          {canShare && (
            <button
              type="button"
              onClick={() => setIsShareOpen(true)}
              className="report-header-action"
            >
              Share
            </button>
          )}

          {/* Edit mode: Done flushes the debounce before leaving; the draft
              otherwise autosaves continuously. */}
          {activeEditing && (
            <>
              <button
                type="button"
                onClick={handleExplicitSave}
                disabled={isBusy}
                style={{ padding: '4px 10px' }}
               className="reports-page-migrated-30">
                Done
              </button>

              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <button
                    type="button"
                    aria-label="More actions"
                    style={{ cursor: 'pointer', padding: '2px 10px' }}
                   className="reports-page-migrated-31">
                    ⋮
                  </button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem onClick={handleCancelEdit}>Discard changes</DropdownMenuItem>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    onClick={() => setShowDeleteConfirm(true)}

                   className="reports-page-migrated-32">
                    Move report to Trash
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </>
          )}
        </div>
      </header>

      <Dialog open={isVersionHistoryOpen} onOpenChange={setIsVersionHistoryOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Published versions</DialogTitle>
            <DialogDescription>
              Restore copies a published version into a new draft. It never rewrites publication
              history or changes what viewers see until you publish again.
            </DialogDescription>
          </DialogHeader>
          <div style={{ display: 'grid', gap: 8 }}>
            {publicationBusy && reportVersions.length === 0 ? (
              <p role="status" style={{ margin: 0 }} className="reports-page-migrated-33">
                Loading history…
              </p>
            ) : reportVersions.length === 0 ? (
              <p style={{ margin: 0 }} className="reports-page-migrated-34">No published versions yet.</p>
            ) : (
              reportVersions.map((version) => {
                const isConfirming = restoreConfirmVersion === version.version
                return (
                  <div
                    key={version.id}
                    style={{ alignItems: isConfirming ? 'flex-start' : 'center', display: 'flex', flexDirection: isConfirming ? 'column' : 'row', gap: 12, justifyContent: 'space-between', padding: '10px 12px' }}
                   className="reports-page-migrated-35">
                    <div>
                      <strong>Version {version.version}</strong>
                      {version.is_current ? ' · live' : ''}
                      <div  className="reports-page-migrated-36">
                        {new Date(version.published_at).toLocaleString()} ·{' '}
                        {version.layout.filter((item) => item.item_type !== 'decoration').length}{' '}
                        tiles
                      </div>
                    </div>
                    {isConfirming ? (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 8, width: '100%' }}>
                        <p style={{ margin: 0 }} className="reports-page-migrated-37">
                          {restoreConfirmationCopy(true)}
                        </p>
                        <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
                          <button
                            type="button"
                            onClick={() => setRestoreConfirmVersion(null)}
                            disabled={publicationBusy}
                            style={{ padding: '4px 10px' }}
                           className="reports-page-migrated-38">
                            Cancel
                          </button>
                          <button
                            type="button"
                            onClick={() => void handleRestoreReportVersion(version.version)}
                            disabled={publicationBusy}
                            style={{ padding: '4px 10px' }}
                           className="reports-page-migrated-39">
                            Replace draft
                          </button>
                        </div>
                      </div>
                    ) : (
                      <button
                        type="button"
                        onClick={() => handleRestoreButtonClick(version.version)}
                        disabled={publicationBusy}
                        style={{ padding: '4px 10px' }}
                       className="reports-page-migrated-40">
                        Restore as draft
                      </button>
                    )}
                  </div>
                )
              })
            )}
          </div>
        </DialogContent>
      </Dialog>

      {/* Delete confirmation dialog */}
      <Dialog open={showDeleteConfirm && activeEditing} onOpenChange={setShowDeleteConfirm}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Move report to Trash</DialogTitle>
            <DialogDescription>
              This report will move to Trash. You can restore it within 30 days.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <button
              type="button"
              onClick={() => setShowDeleteConfirm(false)}
              style={{ cursor: 'pointer', padding: '6px 14px' }}
             className="reports-page-migrated-41">
              Cancel
            </button>
            <button
              type="button"
              onClick={async () => {
                setShowDeleteConfirm(false)
                await handleDelete()
              }}
              disabled={isBusy}
              style={{ padding: '6px 14px' }}
             className="reports-page-migrated-42">
              Move to Trash
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {editingPublishedReport && !isDeleted ? (
        <p className="mb-3 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-[length:var(--text-ui)] text-[var(--ink-soft)]">
          {activeEditing ? (
            <span>You’re editing the draft. Choose Done to check or refresh the published Report.</span>
          ) : (
            <>
              <span>You’re viewing the draft. Refreshing published data keeps draft edits private.</span>
              <Link className="text-[var(--ink)] underline" to={readerViewHref(reportPath, 'published')}>
                View published report
              </Link>
            </>
          )}
        </p>
      ) : null}
      {/* Mutation failures only — saving, deleting, restoring. A LOAD failure
          never reaches here; it returns the terminal screen above. */}
      {error ? <p role="alert" className="reports-page-migrated-43">{error}</p> : null}
      {analysisBlocked ? (
        <p role="alert"  className="reports-page-migrated-44">
          {analysisBlocked}
        </p>
      ) : null}
      {analysisTestNotice ? (
        <div role="status" style={{ marginBottom: 8 }} className="reports-page-migrated-45">
          <strong>Labeled test analysis.</strong>{' '}
          {analysisTestNotice.message || 'This Dataset is not ready for ordinary member analysis.'}
          {analysisTestNotice.next_actions.length > 0 ? (
            <ul style={{ margin: '8px 0 0', paddingLeft: 20 }}>
              {analysisTestNotice.next_actions.map((action) => (
                <li key={action}>{action}</li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
      {refreshTilesNotice ? (
        <p role="status" className="reports-page-migrated-46">{refreshTilesNotice}</p>
      ) : null}

      {dashboard && isDeleted ? (
        <section
          aria-label="Deleted report"
          style={{ padding: 24 }}
         className="reports-page-migrated-47">
          <p style={{ margin: '0 0 12px' }} className="reports-page-migrated-48">
            {effectiveCanEdit
              ? 'This report is in Trash. Restore it within 30 days to keep editing.'
              : 'This report is in Trash and is no longer available to edit.'}
          </p>
          {effectiveCanEdit && (
            <button
              type="button"
              onClick={handleRestore}
              disabled={isBusy}
              style={{ padding: '8px 14px' }}
             className="reports-page-migrated-49">
              Restore dashboard
            </button>
          )}
        </section>
      ) : null}

      {dashboard && !isDeleted && datasetId && dashboardId ? (
        <>
          <DashboardFilterBar
            filters={activeFilters}
            dateRange={periodSelection}
            period={periodControl}
            options={filterOptions}
            tiles={liveTiles}
            semanticColumns={getSemanticColumns(datasetSummary)}
            latestDataDate={dashboard.latest_data_date ?? null}
            lastRefreshedLabel={formatLastRefreshed(liveTiles)}
            declarations={controlDeclarations}
            canDeclare={activeEditing}
            allowAdHocFilters={!shareToken}
            loadFilterValues={loadFilterValues}
            onDeclareControl={handleDeclareControl}
            onApplyFilter={handleApplyFilter}
            onRemoveFilter={handleRemoveFilter}
            onApplyDateRange={handleApplyDateRange}
            onRemoveDateRange={handleRemoveDateRange}
          />
          <DashboardGrid
            workspaceId={workspaceId}
            dashboardId={dashboardId}
            dashboardVersion={dashboardVersion}
            datasetId={datasetId}
            tiles={displayTiles}
            filterScopes={filterScopes}
            readings={readings}
            emptyStateReasons={emptyStateReasons}
            loadingTileIds={loadingTileIds}
            savedResultNotes={savedResultNotes}
            isEditing={activeEditing}
            canNavigateToPin={!shareToken && canRefresh && hasDatasetAccess}
            onLayoutChange={handleLayoutChange}
            onSwapTile={handleSwapTile}
            onRemoveTile={handleRemoveTile}
            onRenameTile={effectiveCanEdit ? handleRenameTile : undefined}
            onReorderColumns={activeEditing ? handleReorderColumns : undefined}
            breakdownSelections={tileBreakdowns}
            onBreakdownChange={handleBreakdownChange}
          />
        </>
      ) : null}

      <ShareDialog
        open={isShareOpen && canShare}
        workspaceId={workspaceId}
        dashboard={dashboard}
        onOpenChange={setIsShareOpen}
        onUpdated={(updated) => {
          commitDashboard(updated)
          setLiveTiles(updated.layout)
          setDashboardVersion(updated.version)
          currentVersionRef.current = updated.version
        }}
      />

      {dashboardId ? (
        <PublishDialog
          open={isPublishOpen && effectiveCanEdit}
          workspaceId={workspaceId}
          dashboardId={dashboardId}
          onOpenChange={setIsPublishOpen}
          flushAutosave={flushAutosave}
          onRefreshTile={handleRefreshTileForPublish}
          onSelectTile={handleSelectTileForPublish}
          onTitleAccepted={handleTitleAcceptedForPublish}
          onPublished={handlePublished}
        />
      ) : null}
    </div>
  )
}

function getSemanticColumns(datasetSummary: DashboardDatasetSummary | null): ReadonlySet<string> {
  const layer = datasetSummary?.semantic_layer
  if (!isRecord(layer) || !Array.isArray(layer.columns)) return new Set<string>()
  const names: string[] = []
  for (const col of layer.columns) {
    if (isRecord(col) && typeof col.name === 'string') {
      names.push(col.name)
    }
  }
  return new Set(names)
}

function filtersEqual(left: DashboardFilter[], right: DashboardFilter[]): boolean {
  if (left.length !== right.length) {
    return false
  }

  return left.every((filter, index) => {
    const other = right[index]
    const leftValues = orderedValues(filter.values)
    const rightValues = other ? orderedValues(other.values) : []
    return (
      other !== undefined &&
      filter.column === other.column &&
      filter.kind === other.kind &&
      leftValues.length === rightValues.length &&
      leftValues.every((value, valueIndex) => value === rightValues[valueIndex])
    )
  })
}

function orderedValues(values: DashboardFilter['values']): string[] {
  return values.map(value => JSON.stringify(value)).sort()
}

function sameValueSet(left: DashboardFilter['values'], right: DashboardFilter['values']): boolean {
  const leftOrdered = orderedValues(left)
  const rightOrdered = orderedValues(right)
  return (
    leftOrdered.length === rightOrdered.length &&
    leftOrdered.every((value, index) => value === rightOrdered[index])
  )
}

function dateRangeEqual(
  left: DashboardDateRange | null,
  right: DashboardDateRange | null,
): boolean {
  if (left === null || right === null) {
    return left === right
  }

  return (
    left.preset === right.preset &&
    left.start === right.start &&
    left.end === right.end &&
    left.label === right.label
  )
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

/** Relative "just now" / "5m ago" from a single ISO timestamp; null when
 * absent or unparseable. Used for the publication pill's "Published vN ·
 * <relative>" and shared with `newestRefreshRelative` below. */
function relativeTimeFromNow(iso: string | null | undefined): string | null {
  if (!iso) return null
  const ms = new Date(iso).getTime()
  if (!Number.isFinite(ms)) return null
  const diffMinutes = Math.floor((Date.now() - ms) / 60000)
  if (diffMinutes < 1) return 'just now'
  if (diffMinutes < 60) return `${diffMinutes}m ago`
  const diffHours = Math.floor(diffMinutes / 60)
  if (diffHours < 24) return `${diffHours}h ago`
  return `${Math.floor(diffHours / 24)}d ago`
}

/** Relative "just now" / "5m ago" from the newest tile refresh time; null when
 * no tile has ever refreshed. Shared by the header subtitle + filter pill. */
function newestRefreshRelative(tiles: HydratedLayoutItem[]): string | null {
  const times = tiles
    .map((tile) => tile.last_refreshed_at)
    .filter((value): value is string => Boolean(value))
    .map((value) => new Date(value).getTime())
    .filter((ms) => Number.isFinite(ms))
  if (times.length === 0) return null
  return relativeTimeFromNow(new Date(Math.max(...times)).toISOString())
}

/** "Last refreshed {relative}" for the filter-bar pill. */
function formatLastRefreshed(tiles: HydratedLayoutItem[]): string | null {
  const relative = newestRefreshRelative(tiles)
  return relative ? `Last refreshed ${relative}` : null
}

// ── Terminal load-failure screen (UX-007 Slice C item 2) ────────────────────
// Structurally the twin of the share-unavailable early return above: the same
// centred `<main>` / card `<section>` shape and the same tokens, because both
// are the same kind of statement — "there is no dashboard here, and this is
// what you can do instead".

type DashboardLoadFailureAction = { kind: 'retry' } | { kind: 'link'; to: string; label: string }

/** Landmark labels are per-kind so a reader (or a test) can name the state
 * without reading its prose. `Dashboard access denied` is load-bearing — a
 * browser test and a unit test both address the 403 screen by it. */
/**
 * One weight for every recovery action on this screen.
 *
 * Found by driving the real app, not by a test: Retry carried a full pill while
 * the sibling links rendered as bare `<a>` — no border, no background, no
 * padding — so on `missing` the card offered two undifferentiated runs of text
 * where its Dataset Settings twin one screen away offers a real button. The
 * actions did not read as actions. Sharing one constant is what stops the two
 * branches drifting apart again.
 */
const LOAD_FAILURE_ARIA_LABEL: Readonly<Record<DashboardLoadFailure['kind'], string>> = {
  forbidden: 'Dashboard access denied',
  missing: 'Dashboard not found',
  invalid: 'Invalid report address',
  retryable: 'Dashboard could not load',
}

function DashboardLoadFailureScreen({
  failure,
  datasetId,
  shareToken,
  onRetry,
}: {
  failure: DashboardLoadFailure
  datasetId: string | undefined
  shareToken: string | null
  onRetry: () => void
}) {
  const { heading, body, actions } = dashboardLoadFailureCopy(failure, {
    datasetId,
    shareToken,
  })

  return (
    <main
      aria-label="Dashboard unavailable"
      style={{ minHeight: '100vh', display: 'grid', placeItems: 'center', padding: 32 }}
     className="reports-page reports-page--unavailable reports-page-migrated-51">
      <section
        aria-label={LOAD_FAILURE_ARIA_LABEL[failure.kind]}
        style={{ maxWidth: 520, padding: 32 }}
       className="reports-page-migrated-52">
        {/* On a failed load this card IS the page — the header that carried the
            `h1` is gone — so the heading is an `h1`, sized by the style rather
            than by the tag. */}
        <h1 style={{ margin: '0 0 8px' }} className="reports-page-migrated-53">{heading}</h1>
        <p style={{ margin: 0 }} className="reports-page-migrated-54">{body}</p>
        {/* A share-token `forbidden` has no destination its viewer could reach,
            so it gets no action row at all rather than an empty one. */}
        {actions.length === 0 ? null : (
          <div
            style={{
              display: 'flex',
              flexWrap: 'wrap',
              alignItems: 'center',
              gap: 16,
              marginTop: 16,
            }}
          >
            {actions.map((action) =>
              action.kind === 'retry' ? (
                <Button variant="outline"
                  key="retry"
                  type="button"
                  onClick={onRetry}
                  className="reports-page-load-action"
                >
                  Retry
                </Button>
              ) : (
                <Link
                  key={action.label}
                  to={action.to}

                 className="reports-page-load-action reports-page-migrated-55">
                  {action.label}
                </Link>
              ),
            )}
          </div>
        )}
      </section>
    </main>
  )
}

/**
 * Copy + recovery per the UX-027 matrix row
 * `| Dashboard missing/deleted | Dashboards / Recently deleted if authorized | Datasets |`.
 * Every destination goes through `routePath`, never a literal, so a typo is a
 * type error rather than a link into Not Found.
 */
function dashboardLoadFailureCopy(
  failure: DashboardLoadFailure,
  context: { datasetId: string | undefined; shareToken: string | null },
): { heading: string; body: string; actions: DashboardLoadFailureAction[] } {
  const toDatasets: DashboardLoadFailureAction = {
    kind: 'link',
    to: routePath('datasets'),
    label: 'Go to datasets',
  }
  // A share-token load belongs to someone with no session: every authenticated
  // destination would be a dead end for them, so they are offered none. The
  // only kind they can reach here is `retryable` (a 404 routes to the
  // share-unavailable screen instead), and Retry is the action that fits.
  const toDashboards: DashboardLoadFailureAction | null =
    context.shareToken || !context.datasetId
      ? null
      : {
          kind: 'link',
          to: routePath('datasetDashboards', { datasetId: context.datasetId }),
          label: 'Go to reports',
        }

  switch (failure.kind) {
    case 'forbidden':
      // Byte-identical to the inline card this replaced, deliberately. Naming
      // the dashboard is honest HERE — `_get_dashboard_with_view_access`
      // raises 404 for an absent row before it ever evaluates access, so a 403
      // does imply existence (see `loadFailure.ts`). The Dataset twin has to
      // stay silent about existence; this one does not.
      //
      // A permission decision the reader cannot change from this page gets no
      // Retry, and the destination stays `Back to datasets` under exactly the
      // original condition: an authenticated load of a route that named a
      // dataset.
      return {
        heading: "You don't have access to this report.",
        body: 'Ask a report manager to change its visibility or share it with you.',
        actions:
          !context.shareToken && context.datasetId
            ? [{ kind: 'link', to: routePath('datasets'), label: 'Back to datasets' }]
            : [],
      }
    case 'missing':
      // Deletion is offered as a possibility, not asserted as fact: the read
      // route calls `get_dashboard` with `include_deleted=False`, so a 404 is
      // equally an id that never existed or one from another workspace.
      return {
        heading: "We couldn't find that report",
        body: 'It may be in Trash, or the link may point at a report in another Workspace.',
        actions: toDashboards ? [toDashboards, toDatasets] : [toDatasets],
      }
    case 'invalid':
      return {
        heading: "That isn't a report address",
        body: 'The id in this link is malformed. Check the link, or pick a report from the list.',
        actions: [toDashboards ?? toDatasets],
      }
    case 'retryable':
      // The one kind where retrying can change the answer. Filter selections
      // survive it — `handleLoadFailureRetry` passes `resetFilters: false`.
      return {
        heading: "We couldn't load this report",
        body: 'Something went wrong while loading this report. Your filter selections are kept — try again.',
        actions: toDashboards ? [{ kind: 'retry' }, toDashboards] : [{ kind: 'retry' }],
      }
  }
}
