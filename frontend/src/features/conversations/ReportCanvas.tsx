import { datasetTitle } from '@/features/datasets/datasetIndex'
import { defaultReaderView, type ReaderView } from '@/features/dashboards/lib/readerView'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Banner } from '@/components/ui/banner'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { Layout } from 'react-grid-layout'

import { getActiveWorkspaceId } from '@/lib/auth'
import {
  fetchFilterValues,
  fetchTileData,
  getDashboard,
  getDashboardDataset,
  listDashboardOperations,
  undoDashboardOperation,
  updateReading,
  type DashboardDatasetSummary,
  type DashboardDateRange,
  type DashboardFilter,
  type DashboardTileDataQuery,
  type HydratedDashboard,
  type HydratedLayoutItem,
  type TileDataResponse,
} from '@/features/dashboards/api'
import {
  breakdownRequestParam,
  getBreakdown,
  resolveBreakdownSelection,
  type TileRead,
  visibleTileReads,
} from '@/features/dashboards/lib/breakdown'
import { DashboardFilterBar } from '@/features/dashboards/components/DashboardFilterBar'
import { buildFilterOptions } from '@/features/dashboards/filterOptions'
import { DashboardGrid } from '@/features/dashboards/components/DashboardGrid'
import { derivePublicationStatus } from '@/features/dashboards/lib/publication'
import {
  classifyDashboardLoadFailure,
  invalidatesRenderedDashboard,
  type DashboardLoadFailure,
} from '@/features/dashboards/loadFailure'
import {
  getControlPeriod,
  isReportView,
  needsPeriodRead,
  periodChip,
  reportCompares,
  periodNote,
  periodSpecToDateRange,
  periodTileQuery,
  readingView,
  reportWindow,
  samePeriod,
} from '@/features/dashboards/lib/reportPeriod'
import type { TileFilterPillState } from '@/features/dashboards/components/TileFilterPill'
import { tileScopeMarker } from '@/features/dashboards/lib/tileScope'
import {
  PERIOD_READ_FAILED,
  reportRefreshFailureMarker,
  reportRefreshFailureNote,
  currentViewQuery,
  reportSelectionKey,
  tileDataRefreshFailed,
  type ReportRefreshFailure,
  type ReportSelection,
} from '@/features/dashboards/lib/reportRefresh'

import { applyConversationEdit, type ConversationEditResult } from './api'
import { undoneOperationIdsFromPage } from './conversationShell'
import {
  conflictCopy,
  HISTORY_UNAVAILABLE_COPY,
  reportLoadFailureCopy,
  REPORT_RELOAD_FAILURE_COPY,
  sessionControlsDirty,
  updatingNote,
} from './reportSurface'

/** The breakdown a tile's request carries: undefined unless the tile is grouped
 * by a non-default column. */
function tileBreakdownParam(
  tile: HydratedLayoutItem | undefined,
  selections: Record<string, string>,
): string | undefined {
  return breakdownRequestParam(tile ? getBreakdown(tile) : null, tile ? selections[tile.i] : undefined)
}

/** `fetchTileData`, sending `breakdown` only when there is one, so requests for
 * tiles without a grouping are unchanged. */
function fetchTileDataFor(
  workspaceId: string,
  dashboardId: string,
  tileId: string,
  query: DashboardTileDataQuery,
  breakdown: string | undefined,
): Promise<TileDataResponse> {
  return breakdown
    ? fetchTileData(workspaceId, dashboardId, tileId, query, { breakdown })
    : fetchTileData(workspaceId, dashboardId, tileId, query)
}

interface ReportCanvasProps {
  reportId: string
  conversationId: string
  lastOperationId: string | null
  refreshRevision?: number
  selectedTileId: string | null
  onSelectTile: (tileId: string, title: string) => void
  onAskAboutTile: (tileId: string, title: string) => void
  onDashboardVersion?: (version: number) => void
  onUndo?: (operationId: string) => void
  /** Operation ids the server already reports as undone, surfaced on every
   *  load so a receipt reverted before this canvas mounted (or in another
   *  tab/session) is still marked once its turn carries that operation id. */
  onUndoneOperations?: (operationIds: readonly string[]) => void
  /** The toolbar's Publish… action (editors only): hands off to the report
   * page's own publish flow rather than duplicating it here. Routing lives in
   * the parent (`ConversationWorkspace`, which already has the dataset id and
   * a Router) so this component stays router-agnostic and testable without a
   * `<MemoryRouter>` wrapper. */
  onOpenPublish?: () => void
  /** The toolbar's Share… action (people who manage sharing): hands off to the
   * report page's own share dialog, the same way Publish… does. */
  onOpenShare?: () => void
  onManagePublication?: () => void
  /** The toolbar's View action (editors only): opens the report the way its
   * readers see it — the published version, or the draft before a first
   * publish. */
  onOpenView?: (view: ReaderView) => void
}

export function ReportCanvas(props: ReportCanvasProps) {
  const identity = `${getActiveWorkspaceId()}:${props.reportId}`
  return <ReportCanvasInstance key={identity} {...props} />
}

function ReportCanvasInstance({
  reportId,
  conversationId,
  lastOperationId,
  refreshRevision = 0,
  selectedTileId,
  onSelectTile,
  onAskAboutTile,
  onDashboardVersion,
  onUndo,
  onUndoneOperations,
  onOpenPublish,
  onOpenShare,
  onManagePublication,
  onOpenView,
}: ReportCanvasProps) {
  const workspaceId = getActiveWorkspaceId()
  const identity = `${workspaceId}:${reportId}`
  const identityRef = useRef(identity)
  const [dashboard, setDashboard] = useState<HydratedDashboard | null>(null)
  const dashboardRef = useRef<HydratedDashboard | null>(null)
  const [arrangeMode, setArrangeMode] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [loadFailure, setLoadFailure] = useState<DashboardLoadFailure | null>(null)
  const [historyFailed, setHistoryFailed] = useState(false)
  const [historyLoading, setHistoryLoading] = useState(true)
  const [conflict, setConflict] = useState(false)
  const [undoOperationId, setUndoOperationId] = useState<string | null>(null)
  const [sessionFilters, setSessionFilters] = useState<DashboardFilter[]>([])
  // The ad-hoc filter picker needs the dataset's semantic columns. Without
  // them "Add filter" opens an empty popover, which reads as broken.
  const [datasetSummary, setDatasetSummary] = useState<DashboardDatasetSummary | null>(null)
  const [sessionDateRange, setSessionDateRange] = useState<DashboardDateRange | null>(null)
  const [tileReads, setTileReads] = useState<
    Record<string, TileRead & { selection: ReportSelection; saved: boolean; forceRefresh?: boolean }>
  >({})
  const latestReads = useRef(tileReads)
  const [tileFailures, setTileFailures] = useState<Record<string, ReportRefreshFailure>>({})
  // The breakdown column each tile is grouped by: session state, never saved.
  // The ref is what the async tile requests read.
  const [breakdownSelections, setBreakdownSelections] = useState<Record<string, string>>({})
  const breakdownRef = useRef<Record<string, string>>({})
  const [updating, setUpdating] = useState(false)
  const [incompatibilities, setIncompatibilities] = useState<string[]>([])
  const loadSequence = useRef(0)
  const tileRequestTokens = useRef<Record<string, number>>({})

  // A conversation edit or Undo can change the saved period without changing
  // any tile IDs. Retire the old results and any requests still in flight.
  const showDashboard = useCallback((next: HydratedDashboard) => {
    if (!samePeriod(getControlPeriod(dashboardRef.current?.controls), getControlPeriod(next.controls))) {
      tileRequestTokens.current = {}
      latestReads.current = {}
      setTileReads({})
      setTileFailures({})
    }
    dashboardRef.current = next
    setDashboard(next)
  }, [])

  // The parent hands these down as inline arrows, so they carry a new identity
  // on every one of its renders — including every streamed chat update while a
  // report is being built. Reading them through a ref keeps `load` keyed to the
  // things that actually mean "re-read the server" (the report, the revision,
  // the last operation), so a parent re-render no longer drags a full
  // dashboard hydration along with it. Notifying a parent is an effect of
  // loading, never a reason to load.
  const notifyRef = useRef({ onDashboardVersion, onUndoneOperations })
  useEffect(() => {
    notifyRef.current = { onDashboardVersion, onUndoneOperations }
  })

  const load = useCallback(() => {
    // Reading the revision makes this callback—and therefore the load effect—
    // advance when the sibling chat completes a turn against this report.
    void refreshRevision
    const sequence = ++loadSequence.current
    setLoadFailure(null)
    setHistoryFailed(false)
    setHistoryLoading(true)
    setUndoOperationId(null)
    void getDashboard(workspaceId, reportId)
      .then((loaded) => {
        if (sequence !== loadSequence.current || identityRef.current !== identity) return
        showDashboard(loaded)
        setActionError(null)
        setConflict(false)
        notifyRef.current.onDashboardVersion?.(loaded.version)
        // Always read the recent operations page — not only when no
        // `lastOperationId` is already known — so a receipt reverted before
        // this canvas mounted (a reload, another tab) is still reported via
        // `onUndoneOperations`, even though the toolbar's own Undo-button
        // affordance only needs the single latest undoable id.
        void listDashboardOperations(workspaceId, loaded.id, { limit: 5 })
          .then((page) => {
            if (sequence !== loadSequence.current || identityRef.current !== identity) return
            setHistoryLoading(false)
            const latest = page.items.find((item) => item.undoable)
            setUndoOperationId(
              lastOperationId &&
                page.items.some((item) => item.id === lastOperationId && item.undoable)
                ? lastOperationId
                : (latest?.id ?? null),
            )
            const undoneIds = undoneOperationIdsFromPage(page.items)
            if (undoneIds.length > 0) notifyRef.current.onUndoneOperations?.(undoneIds)
          })
          .catch(() => {
            if (sequence !== loadSequence.current || identityRef.current !== identity) return
            setHistoryLoading(false)
            setHistoryFailed(true)
            setUndoOperationId(null)
          })
      })
      .catch((err: unknown) => {
        if (sequence !== loadSequence.current || identityRef.current !== identity) return
        const failure = classifyDashboardLoadFailure(err, { shareToken: false })
        if (failure === 'share-unavailable') return
        setHistoryLoading(false)
        setUndoOperationId(null)
        setLoadFailure(failure)
        if (!dashboardRef.current || invalidatesRenderedDashboard(failure)) {
          setDashboard(null)
          dashboardRef.current = null
        }
      })
  }, [identity, lastOperationId, refreshRevision, reportId, workspaceId, showDashboard])

  useEffect(() => {
    identityRef.current = identity
    return () => {
      loadSequence.current += 1
      identityRef.current = ''
    }
  }, [identity])

  useEffect(() => {
    load()
  }, [load])

  useEffect(() => {
    if (!dashboard || !selectedTileId) return
    const tile = dashboard.layout.find((item) => item.i === selectedTileId)
    const title = tile?.pin_title
    if (typeof title === 'string' && title) {
      onSelectTile(selectedTileId, title)
    }
  }, [dashboard, onSelectTile, selectedTileId])

  useEffect(() => {
    const datasetId = dashboard?.dataset_id
    if (!datasetId) return
    let cancelled = false
    void getDashboardDataset(workspaceId, datasetId)
      .then((summary) => {
        if (!cancelled) setDatasetSummary(summary)
      })
      // A missing summary only costs the ad-hoc column list; the declared
      // controls and the rest of the canvas still work.
      .catch(() => {
        if (!cancelled) setDatasetSummary(null)
      })
    return () => {
      cancelled = true
    }
  }, [dashboard?.dataset_id, workspaceId])

  // The selection a view-load must honour is read at the moment it runs, not
  // captured by the effect: loading a view is not a reason to re-run on a
  // control change, and a control change already refreshes every tile itself.
  const selectionRef = useRef({ filters: sessionFilters, dateRange: sessionDateRange })
  useEffect(() => {
    selectionRef.current = { filters: sessionFilters, dateRange: sessionDateRange }
  })
  const tileRequestSeq = useRef(0)
  const tileBatchSeq = useRef(0)

  function reserveTileRequests(tileIds: string[]): Record<string, number> {
    const tokens: Record<string, number> = {}
    for (const tileId of tileIds) {
      const token = ++tileRequestSeq.current
      tokens[tileId] = token
      tileRequestTokens.current[tileId] = token
    }
    return tokens
  }

  const writeBreakdown = useCallback((tileId: string, column: string | undefined) => {
    const next = { ...breakdownRef.current }
    if (column === undefined) delete next[tileId]
    else next[tileId] = column
    breakdownRef.current = next
    setBreakdownSelections(next)
  }, [])

  const settleTileData = useCallback((
    entries: Array<{
      tileId: string
      data: TileDataResponse | null
      selection: ReportSelection
      requestToken: number
      forceRefresh?: boolean
      /** The breakdown the request carried; undefined for the default grouping. */
      breakdown?: string
    }>,
  ) => {
    const currentEntries = entries.filter(
      (entry) => tileRequestTokens.current[entry.tileId] === entry.requestToken,
    )
    if (currentEntries.length === 0) return
    const successful: typeof tileReads = {}
    for (const entry of currentEntries) {
      const { tileId, data, breakdown, selection } = entry
      if (tileDataRefreshFailed(data)) {
        // Restore the grouping that actually produced the retained data.
        // The previous click may itself have been waiting for a response.
        const previous = latestReads.current[tileId]?.breakdown
        if (breakdown !== previous) writeBreakdown(tileId, previous)
        continue
      }
      successful[tileId] = {
        data,
        breakdown,
        selection,
        forceRefresh: entry.forceRefresh,
        saved: entry.forceRefresh !== true &&
          breakdown === undefined &&
          selection.filters.length === 0 &&
          (selection.dateRange === null || data?.period_applies === false),
      }
    }
    latestReads.current = { ...latestReads.current, ...successful }
    setTileReads(latestReads.current)
    setTileFailures((current) => {
      const next = { ...current }
      for (const entry of currentEntries) {
        if (tileDataRefreshFailed(entry.data)) {
          next[entry.tileId] = {
            selection: entry.selection,
            reason: entry.data?.reason ?? null,
          }
        } else {
          delete next[entry.tileId]
        }
      }
      return next
    })
  }, [writeBreakdown])

  function selectionIsCurrent(requestIdentity: string, selection: ReportSelection): boolean {
    return (
      identityRef.current === requestIdentity &&
      reportSelectionKey(selectionRef.current) === reportSelectionKey(selection)
    )
  }

  // Report views answer for the period on screen: read each one once the report
  // loads, so the control can name the window and every Reading its label. A
  // view at the report's own period normally uses its saved result. Keep
  // an explicit refresh visible when a Reading edit reloads the Report.
  useEffect(() => {
    if (!dashboard) return
    const views = dashboard.layout.filter(isReportView)
    if (views.length === 0) return
    const batchSeq = ++tileBatchSeq.current
    const requestTokens = reserveTileRequests(views.map((tile) => tile.i))
    const requestIdentity = identity
    const selection = {
      filters: [...selectionRef.current.filters],
      dateRange: selectionRef.current.dateRange,
    }
    void Promise.all(
      views.map(async (tile) => {
        const breakdown = tileBreakdownParam(tile, breakdownRef.current)
        const query = currentViewQuery(selection, breakdown, latestReads.current[tile.i])
        const read = {
          tileId: tile.i, selection, requestToken: requestTokens[tile.i],
          breakdown, forceRefresh: query.forceRefresh,
        }
        try {
          const data = await fetchTileDataFor(workspaceId, dashboard.id, tile.i, query, breakdown)
          return { ...read, data }
        } catch {
          return { ...read, data: null }
        }
      }),
    ).then((entries) => {
      if (!selectionIsCurrent(requestIdentity, selection)) return
      settleTileData(entries)
      if (batchSeq === tileBatchSeq.current) setUpdating(false)
    })
  }, [dashboard, identity, workspaceId, settleTileData])

  const canEdit = dashboard?.can_edit === true

  async function applyEdit(
    tool: string,
    args: Record<string, unknown> = {},
    extra?: { utterance?: string; tileId?: string },
  ): Promise<ConversationEditResult | null> {
    if (!dashboard) return null
    const actionIdentity = identity
    let result: ConversationEditResult
    try {
      result = await applyConversationEdit(conversationId, {
        tool,
        arguments: args,
        selected_tile_id: extra?.tileId ?? selectedTileId,
        expected_version: dashboard.version,
        utterance: extra?.utterance,
      })
    } catch (error: unknown) {
      if (identityRef.current === actionIdentity) {
        setActionError(error instanceof Error ? error.message : 'Unable to apply that report edit.')
      }
      return null
    }
    if (identityRef.current !== actionIdentity) return null
    if (result.status === 'conflict') {
      setConflict(true)
      return result
    }
    if (result.status === 'denied' || result.status === 'failed') {
      setActionError(result.summary ?? 'Unable to apply that edit.')
      return result
    }
    if (result.status === 'clarify') {
      setActionError(result.clarification ?? 'Which view should I change?')
      return result
    }
    setConflict(false)
    if (result.incompatibilities.length > 0) {
      setIncompatibilities(result.incompatibilities)
    }
    if (result.undoable && result.operation_id) {
      setUndoOperationId(result.operation_id)
    }
    if (result.dashboard_version != null) {
      onDashboardVersion?.(result.dashboard_version)
    }
    load()
    return result
  }

  /**
   * Rewrite one view's Reading for the selection on screen. Throws on a
   * refusal so the tile can show the server's message in its Reading block.
   * On success the report reloads (the new Reading and label arrive with
   * hydration) and every view is read again for the same selection.
   */
  async function handleUpdateReading(tileId: string) {
    if (!dashboard) return
    const actionIdentity = identity
    const tile = dashboard.layout.find((item) => item.i === tileId)
    const declaration = getBreakdown(tile ?? {})
    // The Reading is rewritten for the grouping on screen, when the view has one.
    const breakdown = declaration
      ? resolveBreakdownSelection(declaration, breakdownRef.current[tileId])
      : undefined
    const query = currentViewQuery(
      selectionRef.current,
      tileBreakdownParam(tile, breakdownRef.current),
      latestReads.current[tileId],
    )
    const result = breakdown
      ? await updateReading(workspaceId, dashboard.id, tileId, query, { breakdown })
      : await updateReading(workspaceId, dashboard.id, tileId, query)
    if (identityRef.current !== actionIdentity) return
    setUndoOperationId(result.operation_id)
    load()
  }

  /**
   * A tile's breakdown dropdown changed: keep the new selection and read that
   * tile alone for the current period and filters. If the read fails the tile
   * keeps the grouping it showed before.
   */
  function handleBreakdownChange(tileId: string, column: string) {
    if (!dashboard) return
    writeBreakdown(tileId, column)
    const tile = dashboard.layout.find((item) => item.i === tileId)
    const breakdown = tileBreakdownParam(tile, breakdownRef.current)
    const requestToken = reserveTileRequests([tileId])[tileId]
    const requestIdentity = identity
    const selection = {
      filters: [...selectionRef.current.filters],
      dateRange: selectionRef.current.dateRange,
    }
    void fetchTileDataFor(
      workspaceId,
      dashboard.id,
      tileId,
      periodTileQuery(selection.dateRange, selection.filters),
      breakdown,
    )
      .catch(() => null)
      .then((data) => {
        if (!selectionIsCurrent(requestIdentity, selection)) return
        settleTileData([{ tileId, data, selection, requestToken, breakdown }])
      })
  }

  async function refreshTiles(filters: DashboardFilter[], dateRange: DashboardDateRange | null) {
    if (!dashboard) return
    setUpdating(true)
    const batchSeq = ++tileBatchSeq.current
    const requestIdentity = identity
    const selection = { filters: [...filters], dateRange }
    const tiles = dashboard.layout.filter((tile) => tile.item_type !== 'decoration')
    const requestTokens = reserveTileRequests(tiles.map((tile) => tile.i))
    await Promise.all(
      tiles
        .map(async (tile) => {
          let data: TileDataResponse | null
          const breakdown = tileBreakdownParam(tile, breakdownRef.current)
          try {
            // A report view carries its previous period in its SQL; its date
            // control is the Period control.
            data = await fetchTileDataFor(
              workspaceId,
              dashboard.id,
              tile.i,
              periodTileQuery(dateRange, filters),
              breakdown,
            )
          } catch {
            data = null
          }
          return {
            tileId: tile.i,
            data,
            selection,
            requestToken: requestTokens[tile.i],
            breakdown,
          }
        }),
    )
      .then((entries) => {
        if (!selectionIsCurrent(requestIdentity, selection)) return
        settleTileData(entries)
      })
      .finally(() => {
        if (selectionIsCurrent(requestIdentity, selection) && batchSeq === tileBatchSeq.current) {
          setUpdating(false)
        }
      })
  }

  async function handleLayoutChange(layout: Layout[]) {
    if (!dashboard || !arrangeMode) return
    const actionIdentity = identity
    const next = layout.map((item) => {
      const previous = dashboard.layout.find((tile) => tile.i === item.i)
      const moved =
        previous !== undefined &&
        (previous.x !== item.x ||
          previous.y !== item.y ||
          previous.w !== item.w ||
          previous.h !== item.h)
      return {
        i: item.i,
        x: item.x,
        y: item.y,
        w: item.w,
        h: item.h,
        user_placed: moved ? true : previous?.user_placed === true,
      }
    })
    try {
      await applyEdit('save_layout', { layout: next })
    } catch (err: unknown) {
      if (identityRef.current === actionIdentity) {
        setActionError(err instanceof Error ? err.message : 'Unable to save arrangement.')
      }
    }
  }

  async function handleUndo() {
    if (!dashboard || !undoOperationId) return
    const actionIdentity = identity
    const operationId = undoOperationId
    try {
      const result = await undoDashboardOperation(workspaceId, dashboard.id, operationId)
      if (identityRef.current !== actionIdentity) return
      showDashboard(result.dashboard)
      setUndoOperationId(null)
      onDashboardVersion?.(result.dashboard.version)
      onUndo?.(operationId)
    } catch (err: unknown) {
      if (identityRef.current === actionIdentity) {
        setActionError(err instanceof Error ? err.message : 'Undo is no longer available.')
      }
    }
  }

  async function retryOperationHistory() {
    if (!dashboard) return
    const sequence = loadSequence.current
    setHistoryLoading(true)
    setHistoryFailed(false)
    setUndoOperationId(null)
    try {
      const page = await listDashboardOperations(workspaceId, dashboard.id, { limit: 5 })
      if (sequence !== loadSequence.current || identityRef.current !== identity) return
      setHistoryLoading(false)
      const latest = page.items.find((item) => item.undoable)
      setUndoOperationId(
        lastOperationId && page.items.some((item) => item.id === lastOperationId && item.undoable)
          ? lastOperationId
          : (latest?.id ?? null),
      )
      const undoneIds = undoneOperationIdsFromPage(page.items)
      if (undoneIds.length > 0) notifyRef.current.onUndoneOperations?.(undoneIds)
    } catch {
      if (sequence !== loadSequence.current || identityRef.current !== identity) return
      setHistoryLoading(false)
      setHistoryFailed(true)
    }
  }

  const savedFilters = dashboard?.controls?.filters ?? []
  const controlPeriod = getControlPeriod(dashboard?.controls)
  // The report's period is set by the model and moved by the Period control,
  // which has no saved-default action of its own; only filters are saved.
  const dirty = sessionControlsDirty({ filters: sessionFilters }, { filters: savedFilters })

  const currentSelection = { filters: sessionFilters, dateRange: sessionDateRange }
  const selectionKey = reportSelectionKey(currentSelection)
  const currentFailures = Object.fromEntries(
    Object.entries(tileFailures).filter(([, failure]) => reportSelectionKey(failure.selection) === selectionKey),
  )

  // During a period update this canvas labels the last good result. A
  // grouping change has no such label, so hide the old grouping until read.
  const pendingPeriodReads = new Set((dashboard?.layout ?? [])
    .filter((tile) => !currentFailures[tile.i] && needsPeriodRead(tile, controlPeriod))
    .map((tile) => tile.i))
  const { data: tileData, loading: loadingTileIds } = visibleTileReads(
    dashboard?.layout ?? [], tileReads, breakdownSelections, false, pendingPeriodReads,
  )
  const displayTiles: HydratedLayoutItem[] = (dashboard?.layout ?? []).map((tile) => {
    const data = tileData[tile.i]
    if (data?.empty_reason) return tile
    return {
      ...tile,
      ...(data?.widget_spec ? { widget_spec: data.widget_spec } : {}),
      ...(typeof data?.period_compares === 'boolean'
        ? { period_compares: data.period_compares }
        : {}),
    }
  })
  const periodSelectionActive = sessionDateRange !== null
  const compares = reportCompares(displayTiles)
  const savedResultNotes = Object.fromEntries(
    (dashboard?.layout ?? []).map((tile) => {
      const failure = currentFailures[tile.i]
      const comparisonNote =
        tileData[tile.i]?.comparison_unavailable_reason === 'no_valid_baseline'
          ? 'No valid baseline points were available, so this chart is shown without its comparison.'
          : null
      return [
        tile.i,
        updating
          ? updatingNote(true)
          : failure
            ? reportRefreshFailureNote({
                datasetName: datasetSummary ? datasetTitle(datasetSummary) : dashboard?.dataset_id ?? null,
                tile,
                failedSelection: failure.selection,
                lastGoodSelection: tileReads[tile.i]?.selection ?? null,
                lastGoodData: tileData[tile.i] ?? null,
                lastGoodIsSaved: tileReads[tile.i]?.saved ?? true,
                controlPeriod,
                compares,
              })
            : (comparisonNote ??
              periodNote(tile, tileData[tile.i], periodSelectionActive) ??
              (sessionFilters.length > 0 && tileData[tile.i] === null
                ? 'Showing this tile’s saved result — the filtered view could not be loaded.'
                : null)),
      ]
    }),
  )
  const filterScopes: Record<string, TileFilterPillState | null> = Object.fromEntries(
    (dashboard?.layout ?? []).map((tile) => {
      const failure = currentFailures[tile.i]
      return [
        tile.i,
        failure
          ? reportRefreshFailureMarker(failure.reason)
          : tileScopeMarker(tile, tileData[tile.i], currentSelection),
      ]
    }),
  )
  const readings = Object.fromEntries(
    (dashboard?.layout ?? []).map((tile) => [
      tile.i,
      readingView(tile, tileData[tile.i], tile.reading ?? null, tileReads[tile.i]?.forceRefresh),
    ]),
  )
  const emptyStateReasons = Object.fromEntries(
    (dashboard?.layout ?? [])
      .filter(isReportView)
      .map((tile) => [
        tile.i,
        currentFailures[tile.i] && !tileReads[tile.i] &&
        tile.period_default?.kind === 'preset' && tile.period_applies !== false
          ? PERIOD_READ_FAILED
          : tileData[tile.i]?.empty_reason ?? null,
      ]),
  )
  const periodControl = periodChip({
    // A failed refresh must not let that tile's retained last-good window
    // masquerade as the selection currently being requested. Other report
    // views that answered successfully can still supply the displayed window.
    window: reportWindow(
      dashboard?.layout ?? [],
      Object.fromEntries(
        (dashboard?.layout ?? []).map((tile) => [
          tile.i, currentFailures[tile.i] ? null : tileData[tile.i],
        ]),
      ),
    ),
    selection: sessionDateRange,
    controlPeriod,
    compares,
  })
  // What the popover opens on: the viewer's own choice, else the report's period.
  const periodSelection = sessionDateRange ?? periodSpecToDateRange(controlPeriod)

  if (!dashboard) {
    if (loadFailure) {
      return (
        <div className="cv-canvas-status" role="alert">
          {reportLoadFailureCopy(loadFailure.kind)}
          {loadFailure.kind === 'retryable' ? (
            <Button variant="outline" type="button" className="cv-toolbar-btn" onClick={() => load()}>
              Retry
            </Button>
          ) : null}
        </div>
      )
    }
    return (
      <div className="cv-canvas-status" aria-label="Loading canvas">
        Loading canvas
      </div>
    )
  }

  const conflictMessage = conflictCopy(conflict)
  // Publishing itself has one implementation — DashboardPage's `PublishDialog`
  // — because it needs readiness data, autosave flushing, and gap/outage
  // acknowledgement that this embedded canvas has no reason to duplicate.
  // This toolbar only shows where the report stands and hands off to it.
  const publicationStatus = derivePublicationStatus({
    published_version: dashboard.published_version ?? null,
    has_unpublished_changes: dashboard.has_unpublished_changes,
  })

  return (
    <section className="cv-canvas" aria-label="Report canvas" tabIndex={-1}>
      <header className="cv-canvas-toolbar">
        <h2>{dashboard.title}</h2>
        <div className="cv-canvas-toolbar-actions">
          {canEdit ? (
            <Badge variant="outline"
              className="cv-toolbar-status"
              data-testid="cv-publication-status"
              data-tone={publicationStatus.tone}
            >
              {publicationStatus.label}
            </Badge>
          ) : null}
          {undoOperationId && canEdit && !historyLoading && !historyFailed ? (
            <Button variant="outline" type="button" className="cv-toolbar-btn" onClick={() => void handleUndo()}>
              Undo
            </Button>
          ) : null}
          {canEdit ? (
            <Button variant="outline"
              type="button"
              className="cv-toolbar-btn"
              aria-pressed={arrangeMode}
              onClick={() => setArrangeMode((current) => !current)}
            >
              {arrangeMode ? 'Done arranging' : 'Arrange'}
            </Button>
          ) : null}
          {canEdit && onOpenView ? (
            <Button
              variant="outline"
              type="button"
              className="cv-toolbar-btn"
              data-testid="cv-open-reader-view"
              onClick={() => onOpenView(defaultReaderView(dashboard.published_version))}
            >
              View
            </Button>
          ) : null}
          {canEdit && dashboard.published_version && onManagePublication ? (
            <Button variant="outline" type="button" className="cv-toolbar-btn" onClick={onManagePublication}>
              Refresh &amp; history
            </Button>
          ) : null}
          {canEdit && onOpenPublish ? (
            <Button variant="outline" type="button" className="cv-toolbar-btn cv-toolbar-btn--publish" onClick={onOpenPublish}>
              Publish…
            </Button>
          ) : null}
          {dashboard?.can_manage_sharing && onOpenShare ? (
            <Button variant="outline" type="button" className="cv-toolbar-btn" onClick={onOpenShare}>
              Share…
            </Button>
          ) : null}
        </div>
      </header>
      {conflictMessage ? (
        <Banner variant="warning" className="cv-canvas-banner" role="alert">
          {conflictMessage}{' '}
          <Button variant="outline" type="button" className="cv-toolbar-btn" onClick={() => load()}>
            Reload
          </Button>
        </Banner>
      ) : null}
      {loadFailure ? (
        <Banner variant="negative" className="cv-canvas-banner" role="alert">
          {REPORT_RELOAD_FAILURE_COPY}{' '}
          {loadFailure.kind === 'retryable' ? (
            <Button variant="outline" type="button" className="cv-toolbar-btn" onClick={() => load()}>
              Retry
            </Button>
          ) : null}
        </Banner>
      ) : null}
      {historyFailed ? (
        <Banner variant="warning" className="cv-canvas-banner" role="status">
          {HISTORY_UNAVAILABLE_COPY}{' '}
          <Button variant="outline"
            type="button"
            className="cv-toolbar-btn"
            onClick={() => void retryOperationHistory()}
          >
            Retry history
          </Button>
        </Banner>
      ) : null}
      {actionError ? (
        <Banner variant="negative" className="cv-canvas-banner" role="alert">
          {actionError}
        </Banner>
      ) : null}
      {incompatibilities.length > 0 ? (
        <Banner variant="warning" className="cv-canvas-banner" role="status">
          {incompatibilities.join(' ')}
        </Banner>
      ) : null}
      <DashboardFilterBar
        filters={sessionFilters}
        dateRange={periodSelection}
        period={periodControl}
        options={buildFilterOptions(datasetSummary, dashboard.layout)}
        tiles={dashboard.layout}
        latestDataDate={dashboard.latest_data_date ?? null}
        declarations={dashboard.controls?.filters ?? []}
        canDeclare={canEdit}
        loadFilterValues={(column, upstream) =>
          fetchFilterValues(workspaceId, dashboard.id, column, upstream)
        }
        onDeclareControl={(declaration) => {
          void applyEdit(
            'upsert_filter_control',
            { column: declaration.column, kind: declaration.kind, scope: 'report' },
            { utterance: 'Change the report' },
          )
        }}
        onApplyFilter={(filter) => {
          const next = [...sessionFilters.filter((item) => item.column !== filter.column), filter]
          selectionRef.current = { filters: next, dateRange: sessionDateRange }
          setSessionFilters(next)
          void refreshTiles(next, sessionDateRange)
        }}
        onRemoveFilter={(column) => {
          const next = sessionFilters.filter((item) => item.column !== column)
          selectionRef.current = { filters: next, dateRange: sessionDateRange }
          setSessionFilters(next)
          void refreshTiles(next, sessionDateRange)
        }}
        onApplyDateRange={(dateRange) => {
          selectionRef.current = { filters: sessionFilters, dateRange }
          setSessionDateRange(dateRange)
          void refreshTiles(sessionFilters, dateRange)
        }}
        onRemoveDateRange={() => {
          selectionRef.current = { filters: sessionFilters, dateRange: null }
          setSessionDateRange(null)
          void refreshTiles(sessionFilters, null)
        }}
      />
      {canEdit && dirty ? (
        <div className="cv-canvas-defaults">
          <Button variant="outline"
            type="button"
            className="cv-toolbar-btn"
            onClick={() => {
              void applyEdit('save_control_default', {
                filters: sessionFilters.map((filter) => ({
                  column: filter.column,
                  kind: filter.kind,
                })),
              })
            }}
          >
            Save as default
          </Button>
        </div>
      ) : null}
      <DashboardGrid
        workspaceId={workspaceId}
        dashboardId={dashboard.id}
        dashboardVersion={dashboard.version}
        datasetId={dashboard.dataset_id}
        tiles={displayTiles}
        filterScopes={filterScopes}
        loadingTileIds={loadingTileIds}
        emptyStateReasons={emptyStateReasons}
        readings={readings}
        onUpdateReading={canEdit ? handleUpdateReading : undefined}
        breakdownSelections={breakdownSelections}
        onBreakdownChange={handleBreakdownChange}
        savedResultNotes={savedResultNotes}
        isEditing={arrangeMode}
        showTileMenu
        tileMenuVariant="canvas"
        menuCanMutate={canEdit}
        canNavigateToPin={false}
        selectedTileId={selectedTileId}
        onSelectTile={(tileId) => {
          const tile = dashboard.layout.find((item) => item.i === tileId)
          onSelectTile(tileId, tile?.pin_title ?? tileId)
        }}
        onLayoutChange={(layout) => void handleLayoutChange(layout)}
        onSwapTile={() => undefined}
        onRemoveTile={(tileId) => {
          void applyEdit('remove_tile', { tile_id: tileId }, { utterance: 'remove this tile' })
        }}
        onRenameTile={
          canEdit
            ? (tileId, title) => {
                void applyEdit('retitle_tile', { tile_id: tileId, title })
              }
            : undefined
        }
        onTileAskAboutTile={(tileId) => {
          const tile = dashboard.layout.find((item) => item.i === tileId)
          onAskAboutTile(tileId, tile?.pin_title ?? tileId)
        }}
        onTileRefresh={(tileId) => {
          const requestToken = reserveTileRequests([tileId])[tileId]
          const requestIdentity = identity
          const selection = {
            filters: [...selectionRef.current.filters],
            dateRange: selectionRef.current.dateRange,
          }
          const breakdown = tileBreakdownParam(
            dashboard.layout.find((item) => item.i === tileId),
            breakdownRef.current,
          )
          void fetchTileDataFor(
            workspaceId,
            dashboard.id,
            tileId,
            {
              ...periodTileQuery(selection.dateRange, selection.filters),
              forceRefresh: true,
            },
            breakdown,
          )
            .then((data) => {
              if (!selectionIsCurrent(requestIdentity, selection)) return
              settleTileData([
                { tileId, data, selection, requestToken, forceRefresh: true, breakdown },
              ])
            })
            .catch(() => {
              if (!selectionIsCurrent(requestIdentity, selection)) return
              settleTileData([{ tileId, data: null, selection, requestToken, breakdown }])
            })
        }}
        onTileSelectWidget={
          canEdit
            ? async (tileId, widget) => {
                await applyEdit('swap_widget', {
                  tile_id: tileId,
                  target_widget: widget,
                })
              }
            : undefined
        }
      />
    </section>
  )
}
