import { readerViewHref, type ReaderView } from '@/features/dashboards/lib/readerView'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useLocation, useNavigate, useParams } from 'react-router-dom'

import { ChatPage } from '@/features/chat/ChatPage'
import { useCanvasPresence } from '@/components/canvasPresence'
import { getActiveWorkspaceId } from '@/lib/auth'
import { routePath } from '@/lib/routePolicy'

import { getConversationCanvas } from './api'
import {
  clampConversationWidthPct,
  DEFAULT_CONVERSATION_WIDTH_PCT,
  readStoredSplitPct,
  writeStoredSplitPct,
} from './conversationShell'
import { ReportCanvas } from './ReportCanvas'
import { ComposerArtifactMenu } from './ComposerArtifactMenu'
import { openReportConversation } from '@/features/dashboards/api'

type Pane = 'conversation' | 'report'

export function ConversationWorkspace() {
  const { conversationId: routeConversationId, datasetId } = useParams<{
    datasetId: string
    conversationId?: string
  }>()
  const [liveConversationId, setLiveConversationId] = useState<string | null>(null)
  const conversationId = routeConversationId ?? liveConversationId
  const workspaceId = getActiveWorkspaceId()
  const navigate = useNavigate()
  const location = useLocation()
  const [paneChoice, setPaneChoice] = useState<{ key: string; pane: Pane }>()
  const pane = paneChoice?.key === location.key
    ? paneChoice.pane
    : location.state?.openReport ? 'report' : 'conversation'
  const showPane = (next: Pane) => setPaneChoice({ key: location.key, pane: next })
  const { setCanvasOpen } = useCanvasPresence()
  const [reportId, setReportId] = useState<string | null>(null)
  const [reportTitle, setReportTitle] = useState<string | null>(null)
  const [lastOperationId, setLastOperationId] = useState<string | null>(null)
  const [selectedTileId, setSelectedTileId] = useState<string | null>(null)
  const [selectedTileLabel, setSelectedTileLabel] = useState<string | null>(null)
  const [dashboardVersion, setDashboardVersion] = useState<number | null>(null)
  const [canvasRefreshRevision, setCanvasRefreshRevision] = useState(0)
  const [composerFocusNonce, setComposerFocusNonce] = useState(0)
  const [conversationWidthPct, setConversationWidthPct] = useState(DEFAULT_CONVERSATION_WIDTH_PCT)
  const [undoneOperationIds, setUndoneOperationIds] = useState<ReadonlySet<string>>(
    () => new Set(),
  )
  const canvasConversationId = useRef<string | null>(null)

  useEffect(() => {
    if (!datasetId) return
    setConversationWidthPct(readStoredSplitPct(workspaceId, datasetId))
  }, [datasetId, workspaceId])

  useEffect(() => {
    if (!conversationId) {
      canvasConversationId.current = null
      setReportId(null)
      setReportTitle(null)
      setLastOperationId(null)
      setSelectedTileId(null)
      setSelectedTileLabel(null)
      setDashboardVersion(null)
      setUndoneOperationIds(new Set())
      return
    }
    if (
      canvasConversationId.current !== null &&
      canvasConversationId.current !== conversationId
    ) {
      setReportId(null)
      setReportTitle(null)
      setLastOperationId(null)
      setSelectedTileId(null)
      setSelectedTileLabel(null)
      setDashboardVersion(null)
      setUndoneOperationIds(new Set())
    }
    canvasConversationId.current = conversationId
    let cancelled = false
    void getConversationCanvas(conversationId)
      .then((canvas) => {
        if (cancelled) return
        if (canvas?.report_id) {
          setReportId(canvas.report_id)
          setReportTitle(canvas.title)
          return
        }
        setReportId(null)
        setReportTitle(null)
      })
      .catch(() => {
        if (cancelled) return
        setReportId(null)
        setReportTitle(null)
      })
    return () => {
      cancelled = true
    }
  }, [conversationId])

  // The Report page owns the dialogs, refresh settings and version history.
  function openReportPage(action: 'publish' | 'share' | 'manage') {
    if (!datasetId || !reportId) return
    const path = routePath('dashboardDetail', { datasetId, dashboardId: reportId })
    navigate(`${path}?${action}=1`)
  }

  // Reader view lives on the report page, without the conversation.
  const handleOpenView = useCallback(
    (view: ReaderView) => {
      if (!datasetId || !reportId) return
      navigate(readerViewHref(routePath('dashboardDetail', { datasetId, dashboardId: reportId }), view))
    },
    [datasetId, reportId, navigate],
  )

  const handleTurnComplete = useCallback(() => {
    // An AI canvas tool persists inside the chat request. The canvas is a
    // sibling, so it needs an explicit completion signal to replace its
    // pre-turn snapshot and discover the newest undoable operation.
    setLastOperationId(null)
    setCanvasRefreshRevision((current) => current + 1)
    // A turn that built the conversation's first report has just created its
    // canvas, and one that rebuilt it may have retitled it: read both again.
    // The chat stream hands this callback over once per turn, so it reads the
    // conversation from a ref rather than closing over a stale id.
    const id = canvasConversationId.current
    if (!id) return
    void getConversationCanvas(id)
      .then((canvas) => {
        if (canvasConversationId.current !== id || !canvas?.report_id) return
        setReportId(canvas.report_id)
        setReportTitle(canvas.title)
      })
      .catch(() => undefined)
  }, [])

  const showCanvas = Boolean(reportId && conversationId)
  // The app sidebar reads this to pick its own default width. Reported rather
  // than inferred from the route: the squeeze begins when the canvas opens, not
  // when the conversation does.
  useEffect(() => {
    setCanvasOpen(showCanvas)
    return () => setCanvasOpen(false)
  }, [setCanvasOpen, showCanvas])
  // `auto` is the conversation rail, which ChatPage renders through
  // `display: contents` so it sits outside the split. The thread and canvas
  // then divide only the space that is left, in fr — and the thread carries a
  // floor so it can never be squeezed to an unreadable column.
  const gridTemplate = showCanvas
    ? `auto minmax(360px, ${conversationWidthPct}fr) 8px minmax(0, ${
        100 - conversationWidthPct
      }fr)`
    : 'auto minmax(0, 1fr)'

  return (
    <div className="cv-workspace" style={{ gridTemplateColumns: gridTemplate }} data-pane={showCanvas ? pane : undefined}>
      {showCanvas && (
        <div className="cv-pane-switch" role="group" aria-label="Report workspace">
          <button type="button" aria-pressed={pane === 'conversation'} onClick={() => showPane('conversation')}>
            Conversation
          </button>
          <button type="button" aria-pressed={pane === 'report'} onClick={() => showPane('report')}>
            Report
          </button>
        </div>
      )}
      <ChatPage
        onConversationReady={setLiveConversationId}
        onTurnComplete={handleTurnComplete}
        undoneOperationIds={undoneOperationIds}
        layout="contents"
        collapseRailByDefault={showCanvas}
        selectedTileId={selectedTileId}
        selectedTileLabel={selectedTileLabel}
        expectedVersion={dashboardVersion}
        composerFocusNonce={composerFocusNonce}
        artifactAction={datasetId ? (
          <ComposerArtifactMenu
            workspaceId={workspaceId}
            datasetId={datasetId}
            reportId={reportId}
            onOpenReport={async (targetReportId) => {
              const targetConversationId = await openReportConversation(workspaceId, targetReportId)
              navigate(routePath('datasetConversation', {
                datasetId,
                conversationId: targetConversationId,
              }), { state: { openReport: true } })
            }}
          />
        ) : undefined}
        reportTitle={reportTitle}
        onClearSelectedTile={() => {
          setSelectedTileId(null)
          setSelectedTileLabel(null)
        }}
      />
      {showCanvas && reportId && conversationId ? (
        <>
          <div
            className="cv-splitter"
            role="slider"
            aria-orientation="horizontal"
            aria-label="Resize conversation"
            aria-valuemin={24}
            aria-valuemax={50}
            aria-valuenow={Math.round(conversationWidthPct)}
            aria-valuetext={`${Math.round(conversationWidthPct)}% conversation width`}
            tabIndex={0}
            onKeyDown={(event) => {
              if (!datasetId) return
              const next =
                event.key === 'ArrowLeft'
                  ? conversationWidthPct - 2
                  : event.key === 'ArrowRight'
                    ? conversationWidthPct + 2
                    : event.key === 'Home'
                      ? 24
                      : event.key === 'End'
                        ? 50
                        : null
              if (next === null) return
              event.preventDefault()
              const clamped = clampConversationWidthPct(next)
              setConversationWidthPct(clamped)
              writeStoredSplitPct(workspaceId, datasetId, clamped)
            }}
            onPointerDown={(event) => {
              const shell = event.currentTarget.parentElement
              if (!shell || !datasetId) return
              const rect = shell.getBoundingClientRect()
              // The conversation rail is a grid column too, so the split
              // measures from the thread's left edge over the space the thread
              // and canvas actually share — not over the whole workspace.
              const rail = shell.querySelector('.hx-rail')
              const railWidth = rail ? rail.getBoundingClientRect().width : 0
              const originX = rect.left + railWidth
              const available = rect.width - railWidth
              if (available <= 0) return
              const handle = event.currentTarget
              const pointerId = event.pointerId
              handle.setPointerCapture(pointerId)
              const onMove = (move: PointerEvent) => {
                const pct = ((move.clientX - originX) / available) * 100
                const next = clampConversationWidthPct(pct)
                setConversationWidthPct(next)
                writeStoredSplitPct(workspaceId, datasetId, next)
              }
              const onUp = () => {
                window.removeEventListener('pointermove', onMove)
                window.removeEventListener('pointerup', onUp)
                if (handle.hasPointerCapture(pointerId)) {
                  handle.releasePointerCapture(pointerId)
                }
              }
              window.addEventListener('pointermove', onMove)
              window.addEventListener('pointerup', onUp)
            }}
          />
          <ReportCanvas
            reportId={reportId}
            conversationId={conversationId}
            lastOperationId={lastOperationId}
            refreshRevision={canvasRefreshRevision}
            selectedTileId={selectedTileId}
            onSelectTile={(tileId, title) => {
              setSelectedTileId(tileId)
              setSelectedTileLabel(title)
            }}
            onAskAboutTile={(tileId, title) => {
              showPane('conversation')
              setSelectedTileId(tileId)
              setSelectedTileLabel(title)
              setComposerFocusNonce((current) => current + 1)
            }}
            onDashboardVersion={setDashboardVersion}
            onOpenPublish={() => openReportPage('publish')}
            onOpenShare={() => openReportPage('share')}
            onManagePublication={() => openReportPage('manage')}
            onOpenView={handleOpenView}
            onUndo={(operationId) => {
              setLastOperationId(null)
              setUndoneOperationIds((current) => new Set(current).add(operationId))
            }}
            onUndoneOperations={(operationIds) => {
              setUndoneOperationIds((current) => {
                if (operationIds.every((id) => current.has(id))) return current
                const next = new Set(current)
                for (const id of operationIds) next.add(id)
                return next
              })
            }}
          />
        </>
      ) : null}
    </div>
  )
}
