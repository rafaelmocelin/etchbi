import { ModelSetupHint } from '@/components/ModelSetupHint'
import { datasetTitle } from '@/features/datasets/datasetIndex'
import { SectionLabel } from '@/components/ui/section-label'
import { Button } from '@/components/ui/button'
import { Settings } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'

import { Breadcrumbs } from '@/components/Breadcrumbs'
import { DegradationBanner } from '@/components/DegradationBanner'
import { getDegradedStatus, type DegradedStatus } from '@/lib/api/health'
import {
  analysisTestMode,
} from '@/lib/analysisReadiness'
import type { AnswerVisual, VisualKeep } from '@/lib/answerParts'
import { routePath } from '@/lib/routePolicy'
import type { SSEClient, SSEEvent } from '@/lib/sseClient'
import {
  failRunningAgentTimeline,
  finishAgentTimeline,
  reduceAgentTimeline,
  type AgentTimelineStep,
} from '@/features/agentTimeline/agentTimeline'
import {
  storedPublicTimeline,
  storedQueryViews,
} from '@/features/agentTimeline/storedTimeline'
import { ChatSidebar } from './ChatSidebar'
import { datasetStats } from './chatIndex'
import {
  ChatApiError,
  createConversation,
  getConversation,
  getDataset,
  listConversations,
  memberAnalysisBlockedMessage,
  postMessage,
  restoreConversation,
  setConversationArchived,
  softDeleteConversation,
  type AddToReportRef,
  type ConversationSummary,
  type ConversationTurnRecord,
  type DatasetSummary,
} from './api'
import {
  isHiddenUserText,
  isReceiptUndone,
} from '@/features/conversations/conversationShell'
import { AskBar } from './components/AskBar'
import { MessageRenderer } from './components/MessageRenderer'
import { StarterChips } from './components/StarterChips'
import { ChatComposerContext, type ChatComposerApi } from './composerContext'

interface QueryRecord {
  query_id: string
  sql: string
  purpose: string
  rowCount: number
  durationMs: number
  rows: Record<string, unknown>[]
  errorCode?: string
  errorMessage?: string
  /** The query the Answer stands behind (stored turns only). */
  designated?: boolean
}

interface AssistantTurn {
  type: 'assistant'
  timeline: AgentTimelineStep[]
  queries: QueryRecord[]
  widgets: Record<string, unknown>[]
  /** The visuals the answer's text places with `[[visual:<id>]]`, in arrival order. */
  visuals: AnswerVisual[]
  followUps: Array<{ label: string; prefill: string }>
  prose: string
  state: 'streaming' | 'complete' | 'incomplete'
  turnId?: string
  /** Client-side epoch ms captured when the question was sent / when the
   * `done` SSE event arrived — powers the working-header elapsed clock and
   * the answer card's "Read at" timestamp. Absent on turns reconstructed
   * from a persisted conversation (this session never observed them live). */
  startedAt?: number
  completedAt?: number
  keepEligible?: boolean
  keepIneligibleReason?: string | null
  keptAnswerId?: string | null
  keptVisualIds: string[]
  semanticLayerVersion?: string | null
  /** Structured canvas operations applied by this turn. */
  operationIds: string[]
  /** Original question for a new turn while its server row is being reconciled. */
  questionText?: string
  /** Answers already present before this local send; they cannot satisfy it. */
  priorAssistantTurnIds?: string[]
  /** A persisted user turn with no assistant row is historical and needs an
   * explicit retry action; it is never submitted as part of hydration. */
  interruptedQuestion?: string
}

interface UserTurn {
  type: 'user'
  text: string
}

type Turn = UserTurn | AssistantTurn

interface InlineError {
  message: string
}

interface RetrySubmission {
  readonly conversationId: string
  readonly requestId: string
  readonly text: string
  readonly selected?: { readonly selectedTileId?: string; readonly expectedVersion?: number }
  readonly addToReport?: AddToReportRef
}

interface ChatPageProps {
  /** The route often still says `/conversations` after the first send; the
   *  workspace needs the created id immediately so the canvas can open as soon
   *  as a turn builds the report. `null` means New conversation. */
  onConversationReady?: (conversationId: string | null) => void
  /** `contents` drops this component's own flex wrapper from layout so the
   *  conversation rail and the message thread become direct children of the
   *  parent grid. The workspace needs the rail *outside* the resizable split:
   *  while it sat inside, a 413px conversation pane spent 272px on the rail and
   *  left 141px for the thread, which wrapped every line to one word. */
  layout?: 'standalone' | 'contents'
  /** Rendered at the top of the message thread (seed banner only). */
  banner?: ReactNode
  selectedTileId?: string | null
  selectedTileLabel?: string | null
  expectedVersion?: number | null
  composerFocusNonce?: number
  /** Composer chip. It reaches the chat's send path through
   *  `ChatComposerContext` (for example to send "add this to the report"). */
  artifactAction?: ReactNode
  reportTitle?: string | null
  onClearSelectedTile?: () => void
  /** Collapse the conversation rail by default (a canvas shares the viewport). */
  collapseRailByDefault?: boolean
  /** Tells the shared conversation workspace that adjacent report data may
   *  have changed during this turn (a report built or edited) and should be
   *  reloaded from the server. */
  onTurnComplete?: () => void
  /** Operations reverted from the adjacent canvas during this session. */
  undoneOperationIds?: ReadonlySet<string>
}

export function ChatPage({
  onConversationReady,
  layout = 'standalone',
  banner,
  selectedTileId = null,
  selectedTileLabel = null,
  expectedVersion = null,
  composerFocusNonce,
  artifactAction,
  reportTitle = null,
  onClearSelectedTile,
  collapseRailByDefault = false,
  onTurnComplete,
  undoneOperationIds = EMPTY_OPERATION_IDS,
}: ChatPageProps = {}) {
  const { datasetId, conversationId: routeConversationId } = useParams<{
    datasetId: string
    conversationId?: string
  }>()
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const [conversations, setConversations] = useState<ConversationSummary[]>([])
  const [turns, setTurns] = useState<Turn[]>([])
  const [hydratedUndoneOperationIds, setHydratedUndoneOperationIds] = useState<
    ReadonlySet<string>
  >(EMPTY_OPERATION_IDS)
  const [isStreaming, setIsStreaming] = useState(false)
  const [pendingTimedOut, setPendingTimedOut] = useState(false)
  const [retryAvailable, setRetryAvailable] = useState(false)
  const [statusRefreshNonce, setStatusRefreshNonce] = useState(0)
  // The clock the working header's elapsed time is measured against, advanced
  // every 200ms while streaming. It holds the timestamp rather than a bare
  // counter so render can subtract from state instead of calling `Date.now()`
  // mid-render — reading the wall clock during render is impure, and the React
  // compiler rejects it outright.
  const [streamNow, setStreamNow] = useState(() => Date.now())
  const [isLoadingConversations, setIsLoadingConversations] = useState(true)
  const [inlineError, setInlineError] = useState<InlineError | null>(null)
  const [conversationError, setConversationError] = useState<string | null>(null)
  const [isAccessDenied, setIsAccessDenied] = useState(false)
  // Keep grants, source and model availability together. Nothing from an old
  // request should enable a question while the next Dataset is loading.
  const [loadedDataset, setLoadedDataset] = useState<DatasetSummary | null>(null)
  const dataset = loadedDataset?.id === datasetId ? loadedDataset : null
  const canChat = dataset ? dataset.can_chat === true : null
  const canViewTrace = dataset?.can_view_trace === true
  const canPin = canChat === true && dataset?.can_pin === true
  const schemaVersion = dataset?.schema_version ?? ''
  const starterQuestions = dataset?.starter_questions ?? []
  const modelSetup = dataset?.model_setup
  const analysisUnavailable = !!memberAnalysisBlockedMessage(dataset?.analysis_readiness)
  const analysisBlocked = analysisUnavailable || !!modelSetup
  const analysisNextActions = dataset?.analysis_readiness?.next_actions ?? []
  const analysisTestNotice = analysisTestMode(dataset?.analysis_readiness)
  const [degradedStatus, setDegradedStatus] = useState<DegradedStatus | null>(null)
  const [includeDeleted, setIncludeDeleted] = useState(false)
  const [includeArchived, setIncludeArchived] = useState(false)
  const [createdConversationId, setCreatedConversationId] = useState<string | null>(null)
  const isSnapshot = dataset?.engine === 'file'
  const datasetName = dataset ? datasetTitle(dataset) : ''
  const stats = useMemo(
    () => datasetStats(dataset?.profiling ?? {}, dataset?.semantic_layer ?? {}),
    [dataset],
  )
  const [composerPrefill, setComposerPrefill] = useState<{ text: string; nonce: number } | undefined>(undefined)
  const conversationId = routeConversationId ?? createdConversationId
  const conversationIdRef = useRef(conversationId)
  const sseClientRef = useRef<SSEClient | null>(null)
  const sendInFlightRef = useRef(false)
  const submissionRequestIdRef = useRef<string | null>(null)
  const retrySubmissionRef = useRef<RetrySubmission | null>(null)
  const onTurnCompleteRef = useRef(onTurnComplete)
  const pendingAssistant = [...turns].reverse().find(
    (turn): turn is AssistantTurn => turn.type === 'assistant' && turn.state === 'streaming',
  )
  const hasPendingAssistant = pendingAssistant !== undefined
  const pendingTurnIdentity = pendingAssistant?.turnId ?? 'local-pending'
  const pendingTurnStartedAt = pendingAssistant?.startedAt

  useEffect(() => {
    onTurnCompleteRef.current = onTurnComplete
  }, [onTurnComplete])

  useEffect(() => {
    conversationIdRef.current = conversationId
  }, [conversationId])

  useEffect(() => {
    onConversationReady?.(conversationId ?? null)
  }, [conversationId, onConversationReady])
  const scrollRef = useRef<HTMLDivElement>(null)
  const sqlBufferRef = useRef<Record<string, Partial<QueryRecord>>>({})
  const appliedQuestionPrefillRef = useRef(false)

  const loadConversations = useCallback(async () => {
    if (!datasetId) return

    setIsLoadingConversations(true)
    try {
      const loaded = await listConversations(datasetId, includeDeleted, includeArchived)
      setConversations(
        loaded.filter((item) =>
          includeDeleted
            ? Boolean(item.soft_deleted_at)
            : includeArchived
              ? Boolean(item.archived_at)
              : !item.soft_deleted_at && !item.archived_at,
        ),
      )
      setConversationError(null)
    } catch (error) {
      if (isAccessDeniedError(error)) {
        setIsAccessDenied(true)
        setConversationError(null)
        return
      }
      setConversationError(
        error instanceof Error
          ? error.message
          : 'Unable to load conversation history.',
      )
    } finally {
      setIsLoadingConversations(false)
    }
  }, [datasetId, includeDeleted, includeArchived])

  useEffect(() => {
    if (!datasetId) return
    let cancelled = false
    getDataset(datasetId)
      .then((ds) => {
        if (cancelled) return
        setLoadedDataset(ds)
        setIsAccessDenied(false)
        const blocked = memberAnalysisBlockedMessage(ds.analysis_readiness)
        setInlineError(blocked ? { message: blocked } : null)
      })
      .catch((error) => {
        if (cancelled) return
        if (isAccessDeniedError(error)) {
          setIsAccessDenied(true)
          setInlineError(null)
          return
        }
        setInlineError({ message: 'Unable to load this dataset.' })
      })
    return () => { cancelled = true }
  }, [datasetId])

  useEffect(() => {
    if (!datasetId) {
      return
    }

    let cancelled = false

    const pollDegradedStatus = () => {
      void getDegradedStatus()
        .then((status) => {
          if (!cancelled) {
            setDegradedStatus(status)
          }
        })
        .catch(() => {
          if (!cancelled) {
            setDegradedStatus(null)
          }
        })
    }

    pollDegradedStatus()
    const intervalId = window.setInterval(pollDegradedStatus, 30_000)

    return () => {
      cancelled = true
      window.clearInterval(intervalId)
    }
  }, [datasetId])

  useEffect(() => {
    // One-time prefill from a "Try asking" link (configurator finalized state,
    // starter-question rows): `?q=` seeds the composer draft without sending.
    // The composer's own draft state lives inside AskBar, so on mount it is
    // always empty — apply once and leave the param in the URL untouched.
    if (appliedQuestionPrefillRef.current) return
    const question = searchParams.get('q')
    if (!question) return

    appliedQuestionPrefillRef.current = true
    setComposerPrefill({ text: question, nonce: Date.now() })
  }, [searchParams])

  useEffect(() => {
    void Promise.resolve().then(() => loadConversations())
  }, [loadConversations])

  useEffect(() => {
    return () => {
      sseClientRef.current?.close()
    }
  }, [])

  useEffect(() => {
    if (!isStreaming && !hasPendingAssistant) return
    // No synchronous reset here: at the start of a stream the stored clock is
    // stale from the previous one, which makes `streamNow - startedAt`
    // negative, and the clamp at the call site renders that as 0 until the
    // first tick lands 200ms later. Correct either way, and it keeps the
    // effect free of a synchronous setState.
    const intervalId = window.setInterval(() => setStreamNow(Date.now()), 200)
    return () => window.clearInterval(intervalId)
  }, [hasPendingAssistant, isStreaming])

  useEffect(() => {
    let cancelled = false

    if (!routeConversationId) {
      void Promise.resolve().then(() => {
        if (!cancelled) {
          setHydratedUndoneOperationIds(EMPTY_OPERATION_IDS)
          if (!createdConversationId) {
            setTurns([])
            sendInFlightRef.current = false
          }
        }
      })
      return () => {
        cancelled = true
      }
    }

    // The first send replace()s `/conversations` → `/conversations/:id` on
    // this same ChatPage. Reloading here closed the SSE and wiped the turns
    // we had just appended, so the question never posted.
    if (createdConversationId === routeConversationId) {
      return () => {
        cancelled = true
      }
    }

    sseClientRef.current?.close()
    sseClientRef.current = null
    void Promise.resolve().then(() => {
      if (!cancelled) {
        setIsStreaming(false)
      }
    })

    void getConversation(routeConversationId)
      .then((conversation) => {
        if (!cancelled) {
          setHydratedUndoneOperationIds(
            new Set(conversation.undone_operation_ids ?? []),
          )
          const hydrated = mapStoredTurns(conversation.turns)
          setTurns(hydrated)
          sendInFlightRef.current = hydrated.some(
            (turn) => turn.type === 'assistant' && turn.state === 'streaming',
          )
          setPendingTimedOut(false)
          setIsAccessDenied(false)
        }
      })
      .catch((error) => {
        if (!cancelled) {
          if (isAccessDeniedError(error)) {
            setIsAccessDenied(true)
            setInlineError(null)
            return
          }
          setInlineError({
            message:
              error instanceof Error
                ? error.message
                : 'Unable to load this conversation.',
          })
        }
      })

    return () => {
      cancelled = true
    }
  }, [createdConversationId, routeConversationId])

  // A streaming assistant row is durable work, not proof of completion. Once
  // the SSE stream is absent (for example after reload, navigation, Stop, or a
  // disconnect), re-read the same conversation until the backend marks that
  // same turn terminal. A slow or unavailable poll never invents failure and
  // never resubmits the user's question.
  useEffect(() => {
    if (!conversationId || !hasPendingAssistant || isStreaming) return

    let cancelled = false
    let requestInFlight = false
    let intervalId: number | undefined
    const startedAt = pendingTurnStartedAt ?? Date.now()
    const remainingMs = Math.max(0, PENDING_TURN_TIMEOUT_MS - (Date.now() - startedAt))

    setPendingTimedOut(false)

    const refreshStatus = async () => {
      if (cancelled || requestInFlight) return
      requestInFlight = true
      try {
        const conversation = await getConversation(conversationId)
        if (cancelled || conversationIdRef.current !== conversationId) return
        const pendingRecord = findPersistedPendingRecord(conversation.turns, pendingAssistant)
        // A local send can reach GET before its accepted turn is visible.
        // Match the pending identity/question and creation time; an older
        // completed Answer in this conversation cannot satisfy this send.
        if (!pendingRecord) return
        setHydratedUndoneOperationIds(new Set(conversation.undone_operation_ids ?? []))
        setTurns(mapStoredTurns(conversation.turns))
        if (pendingRecord.state !== 'streaming') {
          sendInFlightRef.current = false
          setPendingTimedOut(false)
          void loadConversations()
          onTurnCompleteRef.current?.()
        }
      } catch {
        // Keep the pending state visible. A later poll or explicit status
        // reload can recover from a transient read failure.
      } finally {
        requestInFlight = false
      }
    }

    void refreshStatus()
    if (remainingMs > 0) {
      intervalId = window.setInterval(() => void refreshStatus(), PENDING_TURN_POLL_MS)
    } else {
      setPendingTimedOut(true)
    }
    const timeoutId = window.setTimeout(() => {
      if (intervalId !== undefined) window.clearInterval(intervalId)
      setPendingTimedOut(true)
    }, remainingMs)

    return () => {
      cancelled = true
      if (intervalId !== undefined) window.clearInterval(intervalId)
      if (timeoutId !== undefined) window.clearTimeout(timeoutId)
    }
  }, [
    conversationId,
    hasPendingAssistant,
    isStreaming,
    loadConversations,
    pendingTurnIdentity,
    pendingTurnStartedAt,
    pendingAssistant?.questionText,
    statusRefreshNonce,
  ])

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight
    }
  }, [turns])

  const updateLastAssistant = useCallback((updater: (prev: AssistantTurn) => AssistantTurn) => {
    setTurns((prev) => {
      const next = [...prev]
      const last = next[next.length - 1]
      if (last?.type === 'assistant') {
        next[next.length - 1] = updater(last)
      }
      return next
    })
  }, [])

  const handleMessageHttpError = useCallback((status: number, detail: string | null) => {
    const message = detail ?? `The message was not accepted (HTTP ${status}).`
    updateLastAssistant((turn) => ({ ...turn, state: 'incomplete', timeline: failRunningAgentTimeline(turn.timeline, message) }))
    setIsStreaming(false)
    sendInFlightRef.current = false
    submissionRequestIdRef.current = null
    retrySubmissionRef.current = null
    setRetryAvailable(false)
    setInlineError({ message })
    sseClientRef.current?.close()
    sseClientRef.current = null
  }, [updateLastAssistant])

  const handleSSEEvent = useCallback(
    (event: SSEEvent) => {
      if (event.event === 'thinking_trace_entry') {
        updateLastAssistant((t) => ({
          ...t,
          timeline: reduceAgentTimeline(t.timeline, event),
        }))
      } else if (event.event === 'query_started') {
        sqlBufferRef.current[event.query_id] = {
          query_id: event.query_id,
          sql: event.sql,
          purpose: event.purpose,
        }
        updateLastAssistant((t) => ({
          ...t,
          timeline: reduceAgentTimeline(t.timeline, event),
        }))
      } else if (event.event === 'query_completed') {
        const buf = sqlBufferRef.current[event.query_id] ?? {}
        const record: QueryRecord = {
          query_id: event.query_id,
          sql: buf.sql ?? '',
          purpose: buf.purpose ?? '',
          rowCount: event.row_count,
          durationMs: event.duration_ms,
          rows: event.result_sample ?? [],
        }
        delete sqlBufferRef.current[event.query_id]
        updateLastAssistant((t) => ({
          ...t,
          timeline: reduceAgentTimeline(t.timeline, event),
          queries: [...t.queries, record],
        }))
      } else if (event.event === 'query_failed') {
        const buf = sqlBufferRef.current[event.query_id] ?? {}
        const record: QueryRecord = {
          query_id: event.query_id,
          sql: buf.sql ?? '',
          purpose: buf.purpose ?? '',
          rowCount: 0,
          durationMs: event.duration_ms,
          rows: [],
          errorCode: event.error_code,
          errorMessage: event.message,
        }
        delete sqlBufferRef.current[event.query_id]
        updateLastAssistant((t) => ({
          ...t,
          timeline: reduceAgentTimeline(t.timeline, event),
          queries: [...t.queries, record],
        }))
      } else if (event.event === 'prose_chunk') {
        updateLastAssistant((t) => ({ ...t, prose: t.prose + event.markdown }))
      } else if (event.event === 'widget') {
        const visualId = event.visual_id
        updateLastAssistant((t) =>
          visualId
            ? { ...t, visuals: [...t.visuals, { id: visualId, spec: event.spec }] }
            : { ...t, widgets: [...t.widgets, event.spec] },
        )
      } else if (event.event === 'follow_ups') {
        updateLastAssistant((t) => ({ ...t, followUps: event.items }))
      } else if (event.event === 'dashboard_op_applied') {
        if (event.operation_id) {
          updateLastAssistant((t) => ({
            ...t,
            operationIds: t.operationIds.includes(event.operation_id!)
              ? t.operationIds
              : [...t.operationIds, event.operation_id!],
          }))
        }
      } else if (event.event === 'done') {
        updateLastAssistant((t) => ({
          ...t,
          timeline: finishAgentTimeline(t.timeline),
          state: event.state ?? 'complete',
          turnId: event.turn_id ?? t.turnId,
          operationIds: [
            ...new Set([...t.operationIds, ...(event.operation_ids ?? [])]),
          ],
          completedAt: Date.now(),
          ...(event.keep_eligible === undefined
            ? {}
            : {
                keepEligible: event.keep_eligible,
                keepIneligibleReason: event.keep_ineligible_reason ?? null,
              }),
          visuals: withVisualKeep(t.visuals, event.visual_keep),
        }))
        setIsStreaming(false)
        sendInFlightRef.current = false
        submissionRequestIdRef.current = null
        retrySubmissionRef.current = null
        setRetryAvailable(false)
        sseClientRef.current?.close()
        sseClientRef.current = null
        void loadConversations()
        const convId = conversationIdRef.current
        const doneTurnId = event.turn_id
        // Replayed `done` deliberately omits Keep fields. Hydrate the complete
        // durable turn so a replay cannot replace a blank pending row with a
        // blank completed Answer.
        if (convId && event.keep_eligible === undefined) {
          void getConversation(convId)
            .then((conversation) => {
              setTurns((prev) =>
                prev.map((turn) => {
                  if (turn.type !== 'assistant') return turn
                  const stored = conversation.turns.find(
                    (item) => item.id === (turn.turnId ?? doneTurnId),
                  )
                  if (!stored) return turn
                  const restored = mapStoredTurn(stored)
                  return restored?.type === 'assistant'
                    ? { ...restored, completedAt: Date.now() }
                    : turn
                }),
              )
            })
            .catch(() => {
              /* Keep stays off until a later reload applies eligibility. */
            })
        }
        onTurnComplete?.()
      } else if (event.event === 'error') {
        updateLastAssistant((t) => ({
          ...t,
          timeline: failRunningAgentTimeline(t.timeline, event.message),
          state: 'incomplete',
        }))
        setIsStreaming(false)
        sendInFlightRef.current = false
        submissionRequestIdRef.current = null
        retrySubmissionRef.current = null
        setRetryAvailable(false)
        sseClientRef.current?.close()
        sseClientRef.current = null
        if (event.surface === 'inline' || event.surface === 'banner' || event.surface === 'user') {
          setInlineError({ message: event.message })
        }
      }
    },
    [loadConversations, onTurnComplete, updateLastAssistant],
  )

  const sendQuestion = useCallback(
    async (
      text: string,
      options?: {
        hideUser?: boolean
        addToReport?: AddToReportRef
      },
    ) => {
      if (!datasetId) return
      // Fails closed independently of the composer being hidden: the prefill
      // signal, a follow-up chip, and a seeded route all reach this callback.
      if (canChat !== true) return
      if (analysisBlocked) return
      if (sendInFlightRef.current || isStreaming || hasPendingAssistant) return
      // Claim synchronously so a rapid second activation cannot create
      // another conversation while the first create request is still pending.
      sendInFlightRef.current = true
      const requestId = crypto.randomUUID()
      submissionRequestIdRef.current = requestId
      retrySubmissionRef.current = null
      setRetryAvailable(false)
      setPendingTimedOut(false)
      setIsStreaming(true)
      setInlineError(null)

      try {
        // Create conversation on first send, unless the route already names one.
        let convId = conversationId
        if (!convId) {
          const conv = await createConversation(datasetId)
          convId = conv.id
          setCreatedConversationId(convId)
          void loadConversations()
          // The route still names the collection (`/conversations`) at this
          // point. Move it to the per-conversation URL so a reload — or a
          // share of the current URL — rehydrates this same conversation
          // instead of landing on a blank composer. Replace, not push: Back
          // should return to wherever the user was before Chat, not to an
          // empty composer that no longer represents anything.
          navigate(
            routePath('datasetConversation', { datasetId, conversationId: convId }),
            { replace: true },
          )
        }

        // Add user turn and empty assistant turn.
        setTurns((prev) => [
          ...prev,
          ...(options?.hideUser || isHiddenUserText(text)
            ? []
            : [{ type: 'user' as const, text }]),
          {
            type: 'assistant',
            timeline: [],
            queries: [],
            widgets: [],
            visuals: [],
            keptVisualIds: [],
            followUps: [],
            prose: '',
            state: 'streaming',
            turnId: undefined,
            startedAt: Date.now(),
            operationIds: [],
            questionText: text,
            priorAssistantTurnIds: prev.flatMap((turn) =>
              turn.type === 'assistant' && turn.turnId ? [turn.turnId] : [],
            ),
          },
        ])

        setIsStreaming(true)
        sqlBufferRef.current = {}
        conversationIdRef.current = convId
        sseClientRef.current?.close()
        const selected =
          selectedTileId || expectedVersion != null
            ? {
                selectedTileId: selectedTileId ?? undefined,
                expectedVersion: expectedVersion ?? undefined,
              }
            : undefined
        retrySubmissionRef.current = Object.freeze({
          conversationId: convId,
          requestId,
          text,
          selected: selected ? Object.freeze({ ...selected }) : undefined,
          addToReport: options?.addToReport
            ? Object.freeze({ ...options.addToReport })
            : undefined,
        })
        sseClientRef.current = selected
          ? postMessage(
              datasetId,
              convId,
              text,
              handleSSEEvent,
              () => {
                // Closing SSE does not cancel the accepted backend turn. Keep
                // the Answer pending and reconcile its persisted state.
                setIsStreaming(false)
                sendInFlightRef.current = false
                setInlineError(null)
                setRetryAvailable(true)
                sseClientRef.current?.close()
                sseClientRef.current = null
              },
              selected,
              options?.addToReport,
              requestId,
              handleMessageHttpError,
            )
          : postMessage(
              datasetId,
              convId,
              text,
              handleSSEEvent,
              () => {
                // Closing SSE does not cancel the accepted backend turn. Keep
                // the Answer pending and reconcile its persisted state.
                setIsStreaming(false)
                sendInFlightRef.current = false
                setInlineError(null)
                setRetryAvailable(true)
                sseClientRef.current?.close()
                sseClientRef.current = null
              },
              undefined,
              options?.addToReport,
              requestId,
              handleMessageHttpError,
            )
      } catch (error) {
        setIsStreaming(false)
        sendInFlightRef.current = false
        if (retrySubmissionRef.current) setRetryAvailable(true)
        if (isAccessDeniedError(error)) {
          setIsAccessDenied(true)
          return
        }
        setInlineError({
          message: error instanceof Error ? error.message : 'Unable to send your question.',
        })
      }
    },
    [analysisBlocked, canChat, conversationId, datasetId, expectedVersion, handleSSEEvent, handleMessageHttpError, hasPendingAssistant, isStreaming, loadConversations, navigate, selectedTileId],
  )

  const retryPendingSubmission = useCallback(() => {
    const retry = retrySubmissionRef.current
    if (!retry || !datasetId || sendInFlightRef.current || isStreaming) return
    sendInFlightRef.current = true
    submissionRequestIdRef.current = retry.requestId
    setIsStreaming(true)
    setRetryAvailable(false)
    setPendingTimedOut(false)
    setInlineError(null)
    sseClientRef.current?.close()
    sseClientRef.current = postMessage(
      datasetId,
      retry.conversationId,
      retry.text,
      handleSSEEvent,
      () => {
        setIsStreaming(false)
        sendInFlightRef.current = false
        setRetryAvailable(true)
        sseClientRef.current?.close()
        sseClientRef.current = null
      },
      retry.selected,
      retry.addToReport,
      retry.requestId,
      handleMessageHttpError,
    )
  }, [datasetId, handleSSEEvent, handleMessageHttpError, isStreaming])

  const handleSelectConversation = useCallback(
    (nextConversationId: string) => {
      if (!datasetId) return
      setCreatedConversationId(null)
      setInlineError(null)
      navigate(
        routePath('datasetConversation', { datasetId, conversationId: nextConversationId }),
      )
    },
    [datasetId, navigate],
  )

  const handleDeleteConversation = useCallback(
    async (targetConversationId: string) => {
      if (!datasetId || canChat !== true) return

      try {
        await softDeleteConversation(targetConversationId)
        if (conversationId === targetConversationId) {
          setCreatedConversationId(null)
          setTurns([])
          navigate(routePath('datasetChat', { datasetId }))
        }
        await loadConversations()
        setConversationError(null)
      } catch (error) {
        setConversationError(
          error instanceof Error
            ? error.message
            : 'Unable to delete this conversation.',
        )
      }
    },
    [canChat, conversationId, datasetId, loadConversations, navigate],
  )

  const handleRestoreConversation = useCallback(
    async (targetConversationId: string) => {
      if (canChat !== true) return
      try {
        await restoreConversation(targetConversationId)
        await loadConversations()
        setConversationError(null)
      } catch (error) {
        setConversationError(
          error instanceof Error
            ? error.message
            : 'Unable to restore this conversation.',
        )
      }
    },
    [canChat, loadConversations],
  )

  const handleArchiveConversation = useCallback(
    async (targetConversationId: string, archived: boolean) => {
      if (!datasetId || canChat !== true) return
      try {
        await setConversationArchived(targetConversationId, archived)
        if (archived && conversationId === targetConversationId) {
          setCreatedConversationId(null)
          setTurns([])
          navigate(routePath('datasetChat', { datasetId }))
        }
        await loadConversations()
        setConversationError(null)
      } catch (error) {
        setConversationError(
          error instanceof Error ? error.message : 'Unable to update this conversation.',
        )
      }
    },
    [canChat, conversationId, datasetId, loadConversations, navigate],
  )

  const sendAddToReport = useCallback(
    (text: string, ref: AddToReportRef) => {
      void sendQuestion(text, { addToReport: ref })
    },
    [sendQuestion],
  )

  const composerApi = useMemo<ChatComposerApi>(
    () => ({ sendAddToReport, isStreaming: isStreaming || hasPendingAssistant }),
    [sendAddToReport, hasPendingAssistant, isStreaming],
  )

  const handleAddToReport = useCallback(
    (ref: AddToReportRef) => {
      if (!('turn_id' in ref)) return
      const text = ref.scope === 'visual'
        ? 'Add this visual to the report'
        : ref.scope === 'answer'
          ? 'Add all visuals from this answer to the report'
          : 'Add this answer to the report'
      sendAddToReport(text, ref)
    },
    [sendAddToReport],
  )

  const handleSelectFollowUp = useCallback(
    (followUp: AssistantTurn['followUps'][number]) => {
      if (canChat !== true) return
      setComposerPrefill({ text: followUp.prefill, nonce: Date.now() })
    },
    [canChat],
  )

  const handleNewConversation = useCallback(() => {
    if (!datasetId) return
    setCreatedConversationId(null)
    setTurns([])
    navigate(routePath('datasetChat', { datasetId }))
  }, [datasetId, navigate])

  const canStartNewConversation =
    Boolean(datasetId) && canChat === true && !analysisBlocked

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (!canStartNewConversation) return
      if (!(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== 'k') return
      event.preventDefault()
      handleNewConversation()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [canStartNewConversation, handleNewConversation])

  const handleStop = useCallback(() => {
    sseClientRef.current?.close()
    sseClientRef.current = null
    setIsStreaming(false)
    setInlineError(null)
  }, [])

  const handleReloadStatus = useCallback(async () => {
    const targetConversationId = conversationIdRef.current
    if (!targetConversationId) return
    if (hasPendingAssistant) {
      setPendingTimedOut(false)
      try {
        const conversation = await getConversation(targetConversationId)
        if (conversationIdRef.current !== targetConversationId) return
        const matchingRecord = findPersistedPendingRecord(conversation.turns, pendingAssistant)
        if (!matchingRecord) {
          const last = conversation.turns.at(-1)
          const lastCreatedAt = last?.created_at ? Date.parse(last.created_at) : Number.NaN
          const isOldMatchingTrailingUser =
            last?.role === 'user' &&
            last.content === pendingAssistant.questionText &&
            Number.isFinite(lastCreatedAt) &&
            Date.now() - lastCreatedAt >= PENDING_TURN_TIMEOUT_MS
          if (!isOldMatchingTrailingUser) {
            setStatusRefreshNonce((value) => value + 1)
            return
          }
        }
        const hydrated = mapStoredTurns(conversation.turns)
        setHydratedUndoneOperationIds(new Set(conversation.undone_operation_ids ?? []))
        setTurns(hydrated)
        if (!hydrated.some((turn) => turn.type === 'assistant' && turn.state === 'streaming')) {
          sendInFlightRef.current = false
          void loadConversations()
          onTurnCompleteRef.current?.()
        }
      } catch {
        setInlineError({ message: 'Unable to reload this conversation. Try again.' })
      }
      return
    }
    try {
      const conversation = await getConversation(targetConversationId)
      if (conversationIdRef.current !== targetConversationId) return
      const hydrated = mapStoredTurns(conversation.turns)
      setHydratedUndoneOperationIds(new Set(conversation.undone_operation_ids ?? []))
      setTurns(hydrated)
      sendInFlightRef.current = hydrated.some(
        (turn) => turn.type === 'assistant' && turn.state === 'streaming',
      )
      setPendingTimedOut(false)
      void loadConversations()
      onTurnCompleteRef.current?.()
    } catch {
      setInlineError({ message: 'Unable to reload this conversation. Try again.' })
    }
  }, [hasPendingAssistant, loadConversations, pendingAssistant])

  const isEmpty = turns.length === 0
  const firstUserTurnText = turns.find((turn): turn is UserTurn => turn.type === 'user')?.text
  const pageTitle = reportTitle?.trim()
    || conversations.find((c) => c.id === conversationId)?.title?.trim()
    || firstUserTurnText
    || (conversationId || !isEmpty ? 'Conversation' : 'New conversation')

  if (isAccessDenied) {
    return (
      <main
        aria-label="Chat page"
        className="chat-access-page"
        style={{
          minHeight: '100vh',
          display: 'grid',
          placeItems: 'center',
          padding: '32px',
        }}
      >
        <section
          className="chat-access-card"
          style={{
            maxWidth: 520,
            padding: '32px',
            textAlign: 'center',
          }}
        >
          <h1
            className="chat-access-title"
            style={{
              margin: 0,
            }}
          >
            You don&apos;t have access to this dataset.
          </h1>
          <p
            className="chat-access-copy"
            style={{
              margin: '12px 0 0',
            }}
          >
            Ask an admin for access.
          </p>
        </section>
      </main>
    )
  }

  return (
    <div
      className={layout === 'contents' ? 'cv-conversation' : 'chat-page-root'}
      style={
        layout === 'contents'
          ? undefined
          : {
              display: 'flex',
              height: '100vh',
            }
      }
    >
      <ChatSidebar
        conversations={conversations}
        selectedConversationId={conversationId ?? undefined}
        includeDeleted={includeDeleted}
        archivedMode={includeArchived}
        canManageDeleted={canViewTrace}
        isLoading={isLoadingConversations}
        errorMessage={conversationError}
        onSelect={handleSelectConversation}
        onDelete={(targetConversationId) => {
          void handleDeleteConversation(targetConversationId)
        }}
        onRestore={(targetConversationId) => {
          void handleRestoreConversation(targetConversationId)
        }}
        onArchive={(targetConversationId, archived) => {
          void handleArchiveConversation(targetConversationId, archived)
        }}
        canModifyConversations={canChat === true}
        onToggleIncludeDeleted={(nextValue) => {
          setIncludeDeleted(nextValue)
          if (nextValue) setIncludeArchived(false)
        }}
        onToggleArchived={(nextValue) => {
          setIncludeArchived(nextValue)
          if (nextValue) setIncludeDeleted(false)
        }}
        onNewConversation={canStartNewConversation ? handleNewConversation : undefined}
        collapseByDefault={collapseRailByDefault}
      />

      <div
        className="cx-thread"
        style={{
          flex: 1,
          display: 'flex',
          flexDirection: 'column',
          minWidth: 0,
          ...(layout === 'contents' ? { height: '100%', overflow: 'hidden' } : {}),
        }}
      >
        {banner}
        {degradedStatus?.degraded || degradedStatus?.authoring_pool?.degraded ? (
          <DegradationBanner
            reason={
              degradedStatus?.authoring_pool?.degraded
                ? degradedStatus.authoring_pool.reason
                : degradedStatus?.reason
            }
          />
        ) : null}
        <header
          aria-label="Dataset header"
          className="chat-page-header"
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 16,
            padding: '15px var(--chat-gutter, 26px) 14px',
          }}
        >
          <div style={{ minWidth: 0 }}>
            <Breadcrumbs
              labels={
                datasetId && datasetName
                  ? { [datasetId]: datasetName }
                  : {}
              }
            />
            <div className="chat-title-row" style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 4 }}>
              <span className="chat-page-title"
                style={{
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {pageTitle}
              </span>
              {schemaVersion ? (
                <span className="dx-pill chat-schema-pill" data-tone="ghost">
                  Schema {schemaVersion}
                </span>
              ) : null}
            </div>
          </div>
          <div style={{ flex: 1 }} />
          {datasetId ? (
            <Link
              to={routePath('datasetSettings', { datasetId })}
              className="hx-icon"
              aria-label="Dataset settings"
              title="Dataset settings"
            >
              <Settings size={14} />
            </Link>
          ) : null}
        </header>

        {/* Message area */}
        <div
          ref={scrollRef}
          data-testid="chat-thread"
          style={{ flex: 1, overflowY: 'auto', padding: '22px var(--chat-gutter, 26px) 8px' }}
        >
          <div style={{ maxWidth: 880, margin: '0 auto' }}>
            {isEmpty && canChat === null ? (
              inlineError ? null : <p aria-live="polite" className="chat-empty-copy">Loading dataset…</p>
            ) : isEmpty ? (
              /* Empty state */
              <div style={{ display: 'flex', flexDirection: 'column', gap: 16, paddingTop: 26 }}>
                <div>
                  <div
                    className="chat-empty-title"
                  >
                    {canChat === false ? (
                      'Nothing open yet'
                    ) : modelSetup ? (
                      'Chat needs a model'
                    ) : analysisBlocked ? (
                      'Analysis is not available yet'
                    ) : (
                      <>
                        Ask anything about{' '}
                        <span className="cx-meta chat-empty-dataset">
                          {datasetName}
                        </span>
                      </>
                    )}
                  </div>
                  <div
                    className="chat-empty-copy"
                    style={{
                      marginTop: 7,
                      maxWidth: 620,
                    }}
                  >
                    {canChat === false
                      ? 'Pick a conversation from the history to read it.'
                      : modelSetup
                        ? 'You can read saved conversations and open reports without sending data to a model.'
                        : analysisUnavailable
                        ? analysisNextActions.length > 0
                          ? (
                              <ul style={{ margin: '8px 0 0', paddingLeft: 20 }}>
                                {analysisNextActions.map((action) => (
                                  <li key={action}>{action}</li>
                                ))}
                              </ul>
                            )
                          : 'Finish configuration before analysis.'
                        : isSnapshot
                          ? 'Answers use the latest imported file. Questions, relevant definitions and query results go to the workspace model.'
                          : 'Every answer is written from live SQL against this dataset, and every step is inspectable. Ask in plain language — or start from one of these.'}
                  </div>
                </div>

                {canChat !== false && (stats.rows || stats.columns || stats.coverage) ? (
                  <div className="cx-stats">
                    {stats.rows ? (
                      <div className="cx-stat">
                        <SectionLabel className="cx-eyebrow">Rows</SectionLabel>
                        <div className="cx-stat__value">{stats.rows}</div>
                      </div>
                    ) : null}
                    {stats.columns ? (
                      <div className="cx-stat">
                        <SectionLabel className="cx-eyebrow">Columns</SectionLabel>
                        <div className="cx-stat__value">{stats.columns}</div>
                      </div>
                    ) : null}
                    {stats.coverage ? (
                      <div className="cx-stat" style={{ flex: 1.6 }}>
                        <SectionLabel className="cx-eyebrow">Coverage</SectionLabel>
                        <div className="cx-stat__value chat-stat-coverage">
                          {stats.coverage}
                        </div>
                      </div>
                    ) : null}
                  </div>
                ) : null}

                {canChat !== false && !analysisBlocked && starterQuestions.length > 0 ? (
                  <div className="cx-startercard">
                    <div className="cx-startercard__head">
                      <span className="cx-startercard__title">Starter questions</span>
                      <span className="cx-startercard__hint">shaped by what this dataset can actually answer</span>
                    </div>
                    <StarterChips questions={starterQuestions} onPick={sendQuestion} />
                  </div>
                ) : null}
              </div>
            ) : (
              /* Conversation */
              <>
                {turns.map((turn, i) => {
                  if (turn.type === 'user') {
                    return <MessageRenderer key={i} who="user" text={turn.text} />
                  }
                  return (
                    <div key={i}>
                      {!turn.interruptedQuestion ? <MessageRenderer
                        who="assistant"
                        prose={turn.prose}
                        state={turn.state}
                        timeline={turn.timeline}
                        thinkingStreaming={turn.state === 'streaming' && isStreaming}
                        elapsedMs={
                          turn.startedAt
                            ? Math.max(0, streamNow - turn.startedAt)
                            : 0
                        }
                        onStop={turn.state === 'streaming' && isStreaming ? handleStop : undefined}
                        stopLabel="Continue in background"
                        queries={turn.queries}
                        widgets={turn.widgets}
                        visuals={turn.visuals}
                        followUps={turn.followUps}
                        canViewTrace={canViewTrace}
                        conversationId={conversationId ?? undefined}
                        turnId={turn.turnId}
                        canGiveFeedback={canChat === true}
                        canPin={canPin}
                        completedAt={turn.completedAt}
                        keepEligible={turn.keepEligible}
                        keepIneligibleReason={turn.keepIneligibleReason}
                        keptAnswerId={turn.keptAnswerId}
                        keptVisualIds={turn.keptVisualIds}
                        semanticLayerVersion={turn.semanticLayerVersion}
                        undone={isReceiptUndone(
                          turn.operationIds,
                          new Set([
                            ...hydratedUndoneOperationIds,
                            ...undoneOperationIds,
                          ]),
                        )}
                        onAddToReport={
                          canChat === true
                            ? handleAddToReport
                            : undefined
                        }
                        addToReportDisabled={isStreaming || hasPendingAssistant}
                        onSelectFollowUp={canChat === true ? handleSelectFollowUp : undefined}
                      /> : null}
                      {turn.interruptedQuestion ? (
                        <div
                          role="status"
                          data-testid="interrupted-question-recovery"
                          className="chat-recovery-banner"
                          style={{
                            display: 'flex',
                            flexWrap: 'wrap',
                            alignItems: 'center',
                            gap: 10,
                            margin: '-10px 0 24px',
                            padding: '12px 14px',
                          }}
                        >
                          <span>This question has no saved Answer.</span>
                          <Button variant="ghost" type="button" className="cx-act" onClick={() => void handleReloadStatus()}>
                            Reload status
                          </Button>
                          {canChat === true && (
                            <Button variant="ghost"
                              type="button"
                              className="cx-act"
                              onClick={() =>
                                setComposerPrefill({
                                  text: turn.interruptedQuestion!,
                                  nonce: Date.now(),
                                })
                              }
                            >
                              Use this question again
                            </Button>
                          )}
                        </div>
                      ) : null}
                      {turn.state === 'streaming' && !isStreaming ? (
                        <div
                          role="status"
                          data-testid="pending-answer-status"
                          className="chat-pending-status"
                          style={{
                            display: 'flex',
                            flexWrap: 'wrap',
                            alignItems: 'center',
                            gap: 10,
                            margin: '-10px 0 24px',
                          }}
                        >
                          <span>
                            {pendingTimedOut
                              ? 'This Answer is taking longer than expected. Its status is still unknown.'
                              : 'Connection paused. Checking whether this Answer finished…'}
                          </span>
                          {pendingTimedOut ? (
                            <Button variant="ghost"
                              type="button"
                              className="cx-act"
                              onClick={() => void handleReloadStatus()}
                            >
                              Reload status
                            </Button>
                          ) : null}
                          {retryAvailable ? (
                            <Button
                              variant="ghost"
                              type="button"
                              className="cx-act"
                              onClick={retryPendingSubmission}
                            >
                              Retry exact request
                            </Button>
                          ) : null}
                        </div>
                      ) : null}
                    </div>
                  )
                })}
              </>
            )}
          </div>
        </div>

        {/* Inline error banner */}
        {inlineError && (
          <div
            role="alert"
            className="chat-inline-error"
            style={{
              margin: '0 32px 12px',
              padding: '10px 14px',
            }}
          >
            {inlineError.message}
          </div>
        )}
        {analysisTestNotice && (
          <div
            role="status"
            className="chat-analysis-notice"
            style={{
              margin: '0 32px 12px',
              padding: '12px 16px',
            }}
          >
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
        )}

        {/* Ask bar — replaced by a named notice when this member holds the
            Dataset's VIEW grant but not its CHAT grant. The history above
            stays readable because the server grants exactly that; only the
            composer, whose every submission would be rejected, is withheld.
            Unready Datasets withhold the composer for members too (ANA-006). */}
        {canChat === null ? null : canChat === false ? (
          <div
            className="chat-access-notice"
            style={{
              margin: '0 32px 24px',
              padding: '16px 18px',
            }}
          >
            You can read this dataset&apos;s conversations, but asking questions needs chat
            access on it. Ask a workspace admin for access, or{' '}
            <Link
              to={
                datasetId
                  ? routePath('datasetDashboards', { datasetId })
                  : routePath('datasets')
              }
              className="chat-inline-link"
            >
              open this Dataset&apos;s reports
            </Link>
            .
          </div>
        ) : modelSetup ? (
          <div className="chat-access-notice mx-8 mb-6 space-y-2 px-4 py-4">
            <p><ModelSetupHint setup={modelSetup} /></p>
            {datasetId && (
              <Link className="chat-inline-link inline-block font-medium underline" to={routePath('datasetDashboards', { datasetId })}>
                Open reports
              </Link>
            )}
          </div>
        ) : analysisBlocked ? null : (
          <AskBar
            onSubmit={sendQuestion}
            reportConversation={reportTitle !== null}
            artifactAction={
              artifactAction ? (
                <ChatComposerContext.Provider value={composerApi}>
                  {artifactAction}
                </ChatComposerContext.Provider>
              ) : undefined
            }
            // Send stays disabled until the Dataset read answers, so the
            // unknown window can never post.
            isStreaming={isStreaming || hasPendingAssistant}
            prefillRequest={composerPrefill}
            datasetLabel={datasetName || undefined}
            focusNonce={composerFocusNonce}
            placeholder={
              selectedTileLabel
                ? `Ask about ${selectedTileLabel}…`
                : undefined
            }
            selectedLabel={selectedTileLabel}
            onClearSelected={onClearSelectedTile}
          />
        )}
      </div>
    </div>
  )
}

/** The visuals with Keep's decision for each, once the turn's `done` (or a reload) supplies it. */
function withVisualKeep(
  visuals: AnswerVisual[],
  visualKeep: Record<string, VisualKeep> | null | undefined,
): AnswerVisual[] {
  if (!visualKeep) return visuals
  return visuals.map((visual) => ({ ...visual, keep: visualKeep[visual.id] ?? visual.keep }))
}

function mapStoredTurns(records: ConversationTurnRecord[]): Turn[] {
  const mapped: Turn[] = []
  records.forEach((record, index) => {
    const turn = mapStoredTurn(record)
    if (!turn) return
    if (turn.type === 'assistant' && turn.state === 'streaming') {
      const priorUser = records
        .slice(0, index)
        .reverse()
        .find((item) => item.role === 'user')
      if (priorUser?.content && !isHiddenUserText(priorUser.content)) {
        turn.questionText = priorUser.content
      }
    }
    mapped.push(turn)
  })

  const lastRecord = records.at(-1)
  if (
    lastRecord?.role === 'user' &&
    lastRecord.content &&
    !isHiddenUserText(lastRecord.content) &&
    mapped.at(-1)?.type === 'user'
  ) {
    const createdAtMs = lastRecord.created_at ? Date.parse(lastRecord.created_at) : Number.NaN
    const isRecent =
      Number.isFinite(createdAtMs) && Date.now() - createdAtMs < PENDING_TURN_TIMEOUT_MS
    mapped.push({
      type: 'assistant',
      timeline: [],
      queries: [],
      widgets: [],
      visuals: [],
      keptVisualIds: [],
      followUps: [],
      prose: '',
      state: isRecent ? 'streaming' : 'incomplete',
      operationIds: [],
      ...(isRecent
        ? { questionText: lastRecord.content, startedAt: createdAtMs }
        : { interruptedQuestion: lastRecord.content }),
    })
  }
  return mapped
}

function findPersistedPendingRecord(
  records: ConversationTurnRecord[],
  pending: AssistantTurn,
): ConversationTurnRecord | undefined {
  if (pending.turnId) {
    return records.find((record) => record.role === 'assistant' && record.id === pending.turnId)
  }

  const startedAt = pending.startedAt
  const notOlderThanPending = (record: ConversationTurnRecord) => {
    const createdAt = record.created_at ? Date.parse(record.created_at) : Number.NaN
    // Allow a small client/server clock skew while excluding older history.
    return Number.isFinite(createdAt) && (startedAt === undefined || createdAt >= startedAt - 10_000)
  }

  if (pending.questionText) {
    const userIndex = records.findLastIndex(
      (record) =>
        record.role === 'user' &&
        record.content === pending.questionText &&
        notOlderThanPending(record),
    )
    if (userIndex < 0) return undefined
    const assistant = records.slice(userIndex + 1).find((record) => record.role === 'assistant')
    if (assistant && pending.priorAssistantTurnIds?.includes(assistant.id)) return undefined
    return assistant
  }

  return records.findLast(
    (record) => record.role === 'assistant' && notOlderThanPending(record),
  )
}

function mapStoredTurn(turn: ConversationTurnRecord): Turn | null {
  if (turn.role === 'user') {
    if (isHiddenUserText(turn.content ?? '')) return null
    return {
      type: 'user',
      text: turn.content ?? '',
    }
  }

  const visuals: AnswerVisual[] = (turn.visuals ?? []).flatMap((visual) =>
    visual.widget_spec
      ? [
          {
            id: visual.id,
            spec: visual.widget_spec,
            title: visual.title,
            queryId: visual.query_id,
            keep: turn.visual_keep?.[visual.id],
          },
        ]
      : [],
  )
  const createdAt = turn.created_at
  const createdAtMs = createdAt ? Date.parse(createdAt) : Number.NaN

  return {
    type: 'assistant',
    timeline: storedPublicTimeline(turn.id, turn.thinking_trace, turn.sql_runs),
    queries: storedQueryViews(turn.id, turn.sql_runs),
    // A turn with visuals draws its answer visual among them; only a turn
    // written before visual blocks falls back to its one widget.
    widgets: visuals.length === 0 && turn.widget_spec ? [turn.widget_spec] : [],
    visuals,
    followUps: turn.follow_ups,
    prose: turn.content ?? '',
    state: turn.state,
    turnId: turn.id,
    startedAt:
      turn.state === 'streaming' && Number.isFinite(createdAtMs)
        ? createdAtMs
        : undefined,
    keepEligible: turn.keep_eligible,
    keepIneligibleReason: turn.keep_ineligible_reason,
    keptAnswerId: turn.kept_answer_id ?? null,
    keptVisualIds: turn.kept_visual_ids ?? [],
    semanticLayerVersion: turn.semantic_layer_version,
    operationIds: turn.operation_ids ?? [],
  }
}

const EMPTY_OPERATION_IDS: ReadonlySet<string> = new Set()
const PENDING_TURN_POLL_MS = 2_000
const PENDING_TURN_TIMEOUT_MS = 3 * 60_000

function isAccessDeniedError(error: unknown): boolean {
  return error instanceof ChatApiError && error.status === 403
}
