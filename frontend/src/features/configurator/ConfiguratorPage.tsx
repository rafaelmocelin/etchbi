import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'

import { ModelSetupHint, type ModelSetup } from '@/components/ModelSetupHint'
import { routePath } from '@/lib/routePolicy'
import {
  configuratorMessagesPath,
  ModelSetupRequiredError,
  ConfiguratorAlreadyRunningError,
  createDataset,
  DatasetExistsError,
  finalizeConfigurator,
  getConfiguratorSession,
  getDataset,
  listConnections,
  listTables,
  postAnswer,
  previewRelation,
  startConfigurator,
  type ConnectionSummary,
  type DatasetRecord,
  type RelationPreview,
  type TableReference,
} from '@/features/configurator/api'
import {
  activeClarificationQuestion,
  clarificationMessagesFromSession,
  pairClarificationMessages,
  pendingClarificationFromSession,
} from '@/features/configurator/clarifyPairs'
import { ClarifyCard } from '@/features/configurator/components/ClarifyCard'
import { DatasetReadyCard } from '@/features/configurator/components/DatasetReadyCard'
import { ProfileTrace } from '@/features/configurator/components/ProfileTrace'
import {
  ProgressRail,
  type RailSegment,
  type RailSegmentState,
} from '@/features/configurator/components/ProgressRail'
import { Step1Connection } from '@/features/configurator/components/Step1Connection'
import { Step2Table } from '@/features/configurator/components/Step2Table'
import { directConnections, isConnectionUsable } from '@/features/configurator/connectionPicker'
import type { ClarificationQuestion, ProfileStep, TraceItem } from '@/features/configurator/types'
import { FileImportPage } from '@/features/imports/FileImportPage'
import { importRouteSelection } from '@/features/imports/importModel'
import { authFetch } from '@/lib/auth'
import { createSSEClient, type SSEClient, type SSEEvent } from '@/lib/sseClient'

const PURPOSE_LABELS: Record<string, string> = {
  list_tables: 'Discovering tables in schema',
  inspect_columns: 'Reading the column schema',
  column_stats: 'Profiling distributions and null rates',
  top_k_categories: 'Sampling top values for low-cardinality columns',
  sample_rows: 'Sampling rows for end-to-end sanity',
}

const MAX_STREAM_RECONNECT_ATTEMPTS = 2
const PREVIEW_DEBOUNCE_MS = 250
const IDLE_SESSION_POLL_MS = 4000
const STREAM_RECONNECTING_MESSAGE = 'The configurator stream disconnected. Reconnecting...'

type ConfiguratorStep = 1 | 2 | 3 | 4

interface ConfiguratorQueryPrefill {
  connectionId: string | null
  schemaName: string | null
  tableName: string | null
}

function readConfiguratorQueryPrefill(search: string): ConfiguratorQueryPrefill {
  const params = new URLSearchParams(search)
  const connectionId = params.get('connection')?.trim() || null
  const schemaName = params.get('schema')?.trim() || null
  const tableName = params.get('table')?.trim() || null

  return {
    connectionId,
    schemaName,
    tableName,
  }
}

interface RailInputs {
  selectedConnection: ConnectionSummary | null
  selectedTable: TableReference | null
  currentStep: ConfiguratorStep
  traceItems: TraceItem[]
  profileComplete: boolean
  profileDurationMs: number | undefined
  clarifyPairs: ReturnType<typeof pairClarificationMessages>
  summary: DatasetRecord | null
}

function stepState(currentStep: ConfiguratorStep, stepNumber: number): RailSegmentState {
  if (currentStep > stepNumber) return 'done'
  if (currentStep === stepNumber) return 'active'
  return 'pending'
}

function buildRailSegments(inputs: RailInputs): RailSegment[] {
  const {
    selectedConnection,
    selectedTable,
    currentStep,
    traceItems,
    profileComplete,
    profileDurationMs,
    clarifyPairs,
    summary,
  } = inputs

  const profileState: RailSegmentState = profileComplete || currentStep > 3
    ? 'done'
    : currentStep >= 3
      ? 'active'
      : 'pending'
  const clarifyState: RailSegmentState =
    summary !== null ? 'done' : profileComplete || currentStep >= 4 ? 'active' : 'pending'

  const queryCount = traceItems.filter((item) => item.kind === 'step').length
  const queryLabel = `${queryCount} ${queryCount === 1 ? 'query' : 'queries'}`
  const inspectColumnsStep = traceItems.find(
    (item): item is ProfileStep =>
      item.kind === 'step' && item.purpose === 'inspect_columns' && item.rowCount !== undefined,
  )
  const seconds =
    profileDurationMs !== undefined ? (profileDurationMs / 1000).toFixed(1) : undefined

  let profileValue = ''
  if (profileState === 'done') {
    if (queryCount === 0) {
      profileValue = 'Done'
    } else {
      const countLabel = inspectColumnsStep
        ? `${inspectColumnsStep.rowCount} ${inspectColumnsStep.rowCount === 1 ? 'column' : 'columns'}`
        : queryLabel
      profileValue = seconds !== undefined ? `${countLabel} · ${seconds}s` : countLabel
    }
  } else if (currentStep >= 3) {
    profileValue = seconds !== undefined ? `${queryLabel} · ${seconds}s` : queryLabel
  }

  const answeredCount = clarifyPairs.filter((pair) => pair.answer !== null).length
  let clarifyValue = ''
  if (summary !== null) {
    clarifyValue = 'Complete'
  } else if (clarifyState === 'active') {
    clarifyValue = `${answeredCount} answered`
  }

  return [
    {
      key: 'connection',
      eyebrow: 'Connection',
      value: selectedConnection ? selectedConnection.name : 'Choose one',
      state: stepState(currentStep, 1),
      stepNumber: 1,
    },
    {
      key: 'table',
      eyebrow: 'Table',
      value: selectedTable ? selectedTable.table_name : currentStep === 2 ? 'Choose one' : '',
      state: stepState(currentStep, 2),
      stepNumber: 2,
    },
    {
      key: 'profile',
      eyebrow: 'Profile',
      value: profileValue,
      state: profileState,
      stepNumber: 3,
      spinner: profileState === 'active',
    },
    {
      key: 'clarify',
      eyebrow: 'Clarify',
      value: clarifyValue,
      state: clarifyState,
      stepNumber: 4,
    },
  ]
}

export function ConfiguratorPage() {
  const { search } = useLocation()
  const { datasetId } = useParams<{ datasetId: string }>()
  const fileRoute = importRouteSelection(search)

  if (!datasetId && fileRoute) {
    return <FileImportPage key={fileRoute.replaceId} replaceId={fileRoute.replaceId} />
  }

  return <DatabaseConfiguratorPage key={datasetId} />
}

function DatabaseConfiguratorPage() {
  const location = useLocation()
  const navigate = useNavigate()
  const { datasetId: resumeDatasetId } = useParams<{ datasetId: string }>()
  const isResumeRoute = typeof resumeDatasetId === 'string' && resumeDatasetId.length > 0
  const [connections, setConnections] = useState<ConnectionSummary[]>([])
  const [isLoadingConnections, setIsLoadingConnections] = useState(true)
  const [selectedConnectionId, setSelectedConnectionId] = useState<string | null>(null)
  const [currentStep, setCurrentStep] = useState<ConfiguratorStep>(isResumeRoute ? 4 : 1)
  const [modelSetup, setModelSetup] = useState<ModelSetup>()
  const [isResuming, setIsResuming] = useState(isResumeRoute)
  const [tableSearch, setTableSearch] = useState('')
  const [tables, setTables] = useState<TableReference[]>([])
  const [selectedTable, setSelectedTable] = useState<TableReference | null>(null)
  const [isLoadingTables, setIsLoadingTables] = useState(false)
  const [preview, setPreview] = useState<RelationPreview | null>(null)
  const [isLoadingPreview, setIsLoadingPreview] = useState(false)
  const [previewError, setPreviewError] = useState<string | null>(null)
  const previewDebounceRef = useRef<number | undefined>(undefined)
  const previewRequestIdRef = useRef(0)
  const tableRequest = useRef<AbortController | null>(null)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [datasetId, setDatasetId] = useState<string | null>(null)
  const [traceItems, setTraceItems] = useState<TraceItem[]>([])
  const [profileComplete, setProfileComplete] = useState(false)
  const [profileDurationMs, setProfileDurationMs] = useState<number | undefined>(undefined)
  const profilingStartMsRef = useRef<number | undefined>(undefined)
  const profileCompleteRef = useRef(false)
  const [clarificationMessages, setClarificationMessages] = useState<ClarificationQuestion[]>([])
  const clarificationMessagesRef = useRef<ClarificationQuestion[]>([])
  clarificationMessagesRef.current = clarificationMessages
  const [clarificationIdle, setClarificationIdle] = useState(false)
  const [streamConnected, setStreamConnected] = useState(false)
  const [streamHadConnected, setStreamHadConnected] = useState(false)
  const [draftAnswer, setDraftAnswer] = useState('')
  const [isSubmittingAnswer, setIsSubmittingAnswer] = useState(false)
  const [isFinalizing, setIsFinalizing] = useState(false)
  const [summary, setSummary] = useState<DatasetRecord | null>(null)
  const [existingDatasetId, setExistingDatasetId] = useState<string | null>(null)
  const [openQuestionsAtFinalize, setOpenQuestionsAtFinalize] = useState<string[]>([])
  const sseClientRef = useRef<SSEClient | null>(null)
  const streamReconnectAttemptsRef = useRef(0)
  const appliedQueryHandoffRef = useRef<string | null>(null)
  const queryPrefill = useMemo(
    () => readConfiguratorQueryPrefill(location.search),
    [location.search],
  )

  useEffect(() => {
    let cancelled = false
    async function loadConnections() {
      setIsLoadingConnections(true)
      try {
        const loaded = await listConnections()
        if (cancelled) return
        setConnections(isResumeRoute ? loaded : directConnections(loaded))
      } catch (error) {
        if (cancelled) return
        setErrorMessage(
          error instanceof Error ? error.message : 'Unable to load workspace connections.',
        )
      } finally {
        if (!cancelled) setIsLoadingConnections(false)
      }
    }
    const timeoutId = window.setTimeout(() => void loadConnections(), 0)
    return () => {
      cancelled = true
      tableRequest.current?.abort()
      previewRequestIdRef.current += 1
      window.clearTimeout(timeoutId)
      sseClientRef.current?.close()
      sseClientRef.current = null
      if (previewDebounceRef.current !== undefined) {
        window.clearTimeout(previewDebounceRef.current)
      }
    }
  }, [isResumeRoute])

  /**
   * Fetches a relation preview for the highlighted table, debounced so rapid
   * arrow-key movement across the browser doesn't fire one query per
   * keystroke, and stale-response-guarded (via a monotonic request id) so a
   * slow response for a relation the user has since moved past can never
   * paint into the currently highlighted one's panel.
   */
  const schedulePreviewFetch = useCallback((connectionId: string, table: TableReference | null) => {
    if (previewDebounceRef.current !== undefined) {
      window.clearTimeout(previewDebounceRef.current)
      previewDebounceRef.current = undefined
    }

    const requestId = ++previewRequestIdRef.current
    setPreview(null)
    setPreviewError(null)
    setIsLoadingPreview(table !== null)
    if (table === null) return

    previewDebounceRef.current = window.setTimeout(() => {
      void (async () => {
        try {
          const result = await previewRelation(connectionId, table.schema_name, table.table_name)
          if (previewRequestIdRef.current !== requestId) return
          setPreview(result)
          setIsLoadingPreview(false)
        } catch (error) {
          if (previewRequestIdRef.current !== requestId) return
          setPreview(null)
          setIsLoadingPreview(false)
          setPreviewError(error instanceof Error ? error.message : 'Unable to preview this table.')
        }
      })()
    }, PREVIEW_DEBOUNCE_MS)
  }, [])

  const loadTablesForConnection = useCallback(async (
    connectionId: string,
    prefill?: ConfiguratorQueryPrefill,
  ) => {
    tableRequest.current?.abort()
    const request = new AbortController()
    tableRequest.current = request
    setSelectedConnectionId(connectionId)
    setIsLoadingTables(true)
    setCurrentStep(2)
    setSelectedTable(null)
    setTableSearch('')
    setTables([])
    setErrorMessage(null)
    schedulePreviewFetch(connectionId, null)

    try {
      const loadedTables = await listTables(connectionId, request.signal)
      if (request.signal.aborted) return
      setTables(loadedTables)

      if (prefill?.schemaName && prefill.tableName) {
        const matchedTable = loadedTables.find(
          (table) =>
            table.schema_name === prefill.schemaName && table.table_name === prefill.tableName,
        )

        if (matchedTable) {
          setSelectedTable(matchedTable)
          schedulePreviewFetch(connectionId, matchedTable)
        }
      }
    } catch (error) {
      if (request.signal.aborted) return
      setErrorMessage(
        error instanceof Error ? error.message : 'Unable to load the available tables.',
      )
    } finally {
      if (!request.signal.aborted) setIsLoadingTables(false)
    }
  }, [schedulePreviewFetch])

  function handleSelectTable(table: TableReference) {
    setExistingDatasetId(null)
    setErrorMessage(null)
    setSelectedTable(table)
    if (selectedConnectionId !== null) {
      schedulePreviewFetch(selectedConnectionId, table)
    }
  }

  function handleBackToConnections() {
    tableRequest.current?.abort()
    setIsLoadingTables(false)
    setSelectedTable(null)
    setErrorMessage(null)
    setExistingDatasetId(null)
    schedulePreviewFetch('', null)
    setCurrentStep(1)
  }

  useEffect(() => {
    if (isResumeRoute) return
    if (isLoadingConnections || queryPrefill.connectionId === null) return

    const matchedConnection = connections.find(
      (connection) => connection.id === queryPrefill.connectionId,
    )
    if (!matchedConnection || !isConnectionUsable(matchedConnection)) return

    const handoffKey = [
      matchedConnection.id,
      queryPrefill.schemaName ?? '',
      queryPrefill.tableName ?? '',
    ].join('|')

    if (appliedQueryHandoffRef.current === handoffKey) return
    appliedQueryHandoffRef.current = handoffKey

    void loadTablesForConnection(matchedConnection.id, queryPrefill)
  }, [connections, isLoadingConnections, isResumeRoute, queryPrefill, loadTablesForConnection])

  function resetProfilingState() {
    setTraceItems([])
    setProfileComplete(false)
    setProfileDurationMs(undefined)
    profilingStartMsRef.current = undefined
    profileCompleteRef.current = false
    setClarificationMessages([])
    setClarificationIdle(false)
    setDraftAnswer('')
    setSummary(null)
    setOpenQuestionsAtFinalize([])
    setCurrentStep(3)
  }

  async function startAndConnectConfigurator(createdDatasetId: string) {
    try {
      await startConfigurator(createdDatasetId)
    } catch (error) {
      if (error instanceof ModelSetupRequiredError) setModelSetup(error.setup)
      if (!(error instanceof ConfiguratorAlreadyRunningError)) throw error
    }
    connectConfiguratorStream(createdDatasetId)
  }

  function applySessionSnapshot(snapshot: Awaited<ReturnType<typeof getConfiguratorSession>>) {
    if (snapshot.session.status === 'finalized') {
      return 'finalized' as const
    }
    if (snapshot.session.status === 'error') {
      setClarificationIdle(false)
      setErrorMessage(snapshot.session.last_error ?? 'The configurator session failed.')
      return 'error' as const
    }

    const messages = clarificationMessagesFromSession(snapshot)
    setClarificationMessages(messages)
    const last = messages.at(-1)
    setClarificationIdle(last === undefined || last.role !== 'ai')
    if (messages.length > 0) setCurrentStep(4)
    return 'hydrated' as const
  }

  async function resumeConfigurator(dataset: DatasetRecord) {
    setDatasetId(dataset.id)
    setSelectedConnectionId(dataset.connection_id)
    setSelectedTable({
      schema_name: dataset.schema_name,
      table_name: dataset.table_name,
      kind: dataset.kind,
      row_estimate: null,
      existing_dataset_id: dataset.id,
      existing_configurator_state: dataset.configurator_state,
    })
    if (dataset.model_setup) {
      setModelSetup(dataset.model_setup)
      return
    }
    profileCompleteRef.current = true
    setProfileComplete(true)
    setCurrentStep(4)
    setTraceItems([])
    setDraftAnswer('')
    setSummary(null)
    setOpenQuestionsAtFinalize([])
    setClarificationIdle(false)

    try {
      const snapshot = await getConfiguratorSession(dataset.id)
      const outcome = applySessionSnapshot(snapshot)
      if (outcome === 'finalized') {
        await loadDatasetSummary(dataset.id)
        return
      }
    } catch {
      setClarificationMessages([])
    }

    await startAndConnectConfigurator(dataset.id)
  }

  useEffect(() => {
    if (!isResumeRoute || resumeDatasetId === undefined) return

    const datasetIdToResume = resumeDatasetId
    let cancelled = false

    void (async () => {
      try {
        const dataset = await getDataset(datasetIdToResume)
        if (cancelled) return
        if (dataset.configurator_state === 'ready') {
          setDatasetId(datasetIdToResume)
          setSelectedConnectionId(dataset.connection_id)
          setSelectedTable({
            schema_name: dataset.schema_name,
            table_name: dataset.table_name,
            kind: dataset.kind,
            row_estimate: null,
            existing_dataset_id: dataset.id,
            existing_configurator_state: dataset.configurator_state,
          })
          await loadDatasetSummary(datasetIdToResume)
          if (!cancelled) {
            setIsResuming(false)
            setErrorMessage(null)
          }
          return
        }
        await resumeConfigurator(dataset)
        if (!cancelled) {
          setIsResuming(false)
          setErrorMessage(null)
        }
      } catch (error) {
        if (cancelled) return
        setIsResuming(false)
        setErrorMessage(
          error instanceof Error ? error.message : 'Unable to continue this dataset configurator.',
        )
      }
    })()

    return () => {
      cancelled = true
    }
  }, [isResumeRoute, navigate, resumeDatasetId])

  async function handleContinueToProfile() {
    if (selectedConnectionId === null || selectedTable === null || selectedConnection?.model_setup) return

    setErrorMessage(null)
    setExistingDatasetId(null)

    try {
      const createdDataset = await createDataset({
        connection_id: selectedConnectionId,
        schema_name: selectedTable.schema_name,
        table_name: selectedTable.table_name,
        kind: selectedTable.kind,
      })
      setDatasetId(createdDataset.id)
      if (createdDataset.model_setup) {
        setModelSetup(createdDataset.model_setup)
        return
      }
      resetProfilingState()
      await startAndConnectConfigurator(createdDataset.id)
      setErrorMessage(null)
    } catch (error) {
      if (error instanceof ModelSetupRequiredError) {
        setConnections((current) => current.map((item) => ({ ...item, model_setup: error.setup })))
      } else if (error instanceof DatasetExistsError) {
        if (error.existingDatasetId !== null) {
          try {
            const existingDataset = await getDataset(error.existingDatasetId)
            if (existingDataset.configurator_state !== 'ready') {
              await resumeConfigurator(existingDataset)
              setErrorMessage(null)
              return
            }
          } catch (resumeError) {
            setErrorMessage(
              resumeError instanceof Error
                ? resumeError.message
                : 'Unable to resume the existing dataset configurator.',
            )
            return
          }
        }

        setExistingDatasetId(error.existingDatasetId)
        setErrorMessage('A dataset for this table already exists.')
      } else {
        setErrorMessage(error instanceof Error ? error.message : 'Unable to create the dataset.')
      }
    }
  }

  async function handleSendAnswer() {
    if (datasetId === null || draftAnswer.trim().length === 0) return

    const answer = draftAnswer.trim()
    const activeQuestion = clarificationMessages.at(-1)
    if (activeQuestion?.role !== 'ai') return
    setClarificationMessages((prev) => [
      ...prev,
      { id: crypto.randomUUID(), role: 'user', text: answer, options: [] },
    ])
    setDraftAnswer('')
    setIsSubmittingAnswer(true)

    try {
      await postAnswer(datasetId, answer, activeQuestion.id)
      setClarificationIdle(true)
      setErrorMessage(null)
      if (sseClientRef.current === null) {
        connectConfiguratorStream(datasetId)
      }
    } catch (error) {
      if (error instanceof Error && /no active configurator session/i.test(error.message)) {
        try {
          await startAndConnectConfigurator(datasetId)
          await postAnswer(datasetId, answer, activeQuestion.id)
          setClarificationIdle(true)
          setErrorMessage(null)
        } catch (retryError) {
          setErrorMessage(
            retryError instanceof Error ? retryError.message : 'Unable to send the answer.',
          )
        }
        return
      }
      if (error instanceof Error && /does not match the pending question/i.test(error.message)) {
        try {
          applySessionSnapshot(await getConfiguratorSession(datasetId))
          setErrorMessage(null)
        } catch {
          setErrorMessage(error.message)
        }
        return
      }
      setErrorMessage(error instanceof Error ? error.message : 'Unable to send the answer.')
    } finally {
      setIsSubmittingAnswer(false)
    }
  }

  async function handleFinalize() {
    if (datasetId === null) return

    const activeQuestion = activeClarificationQuestion(clarificationMessages)
    if (activeQuestion !== null) {
      setOpenQuestionsAtFinalize((prev) => [...prev, activeQuestion])
    }

    setIsFinalizing(true)
    setErrorMessage(null)

    try {
      try {
        await finalizeConfigurator(datasetId)
      } catch (error) {
        if (!(error instanceof Error) || !/no active configurator session/i.test(error.message)) {
          throw error
        }
        if (await showReadyIfDatasetFinished(datasetId)) return
        await startAndConnectConfigurator(datasetId)
        await finalizeConfigurator(datasetId)
      }
      if (await showReadyIfDatasetFinished(datasetId)) return
      setClarificationIdle(true)
      setErrorMessage(null)
      // Finish now may have restarted a crashed in-memory run. The previous
      // SSE stream already ended on the error event; reconnect so `done`
      // can land.
      connectConfiguratorStream(datasetId)
    } catch (error) {
      if (await showReadyIfDatasetFinished(datasetId)) return
      setErrorMessage(
        error instanceof Error ? error.message : 'Unable to finalize the configurator.',
      )
      setIsFinalizing(false)
    }
  }

  function markProfileComplete() {
    if (profileCompleteRef.current) return
    profileCompleteRef.current = true

    const start = profilingStartMsRef.current
    if (start !== undefined) {
      setProfileDurationMs(Date.now() - start)
    }
    setProfileComplete(true)
  }

  function applyFinalizedDataset(dataset: DatasetRecord) {
    markProfileComplete()
    setClarificationIdle(false)
    setSummary(dataset.configurator_state === 'ready' ? dataset : null)
    setCurrentStep(4)
    setErrorMessage(null)
    setIsFinalizing(false)
  }

  function applyAskClarification(questionId: string, question: string, options: string[]) {
    markProfileComplete()
    setClarificationIdle(false)
    setClarificationMessages((prev) => {
      if (prev.some((message) => message.role === 'ai' && message.id === questionId)) {
        return prev
      }
      const next = [...prev]
      while (next.at(-1)?.role === 'ai') {
        next.pop()
      }
      next.push({
        id: questionId,
        role: 'ai',
        text: question,
        options,
      })
      return next
    })
    setCurrentStep(4)
  }

  async function handleConfiguratorTransportError(createdDatasetId: string) {
    try {
      const dataset = await getDataset(createdDatasetId)

      if (dataset.configurator_state === 'ready') {
        applyFinalizedDataset(dataset)
        return
      }
      setSummary(null)
    } catch {
      // Fall through to the transport error message below.
    }

    const waitingOnUser = clarificationMessagesRef.current.at(-1)?.role === 'ai'
    if (waitingOnUser) {
      sseClientRef.current?.close()
      sseClientRef.current = null
      setStreamConnected(false)
      setErrorMessage((current) => (current === STREAM_RECONNECTING_MESSAGE ? null : current))
      return
    }

    if (streamReconnectAttemptsRef.current < MAX_STREAM_RECONNECT_ATTEMPTS) {
      streamReconnectAttemptsRef.current += 1
      setErrorMessage(STREAM_RECONNECTING_MESSAGE)
      connectConfiguratorStream(createdDatasetId, { resetReconnectAttempts: false })
      return
    }

    sseClientRef.current?.close()
    sseClientRef.current = null
    setStreamConnected(false)

    markLatestRunningTraceStepFailed('Stream disconnected while this step was running.')
    setClarificationIdle(false)
    setIsFinalizing(false)
    setErrorMessage('The configurator stream disconnected unexpectedly.')
  }

  function markLatestRunningTraceStepFailed(message: string) {
    setTraceItems((prev) => {
      const idx = [...prev]
        .reverse()
        .findIndex((item) => item.kind === 'step' && item.state === 'running')
      if (idx === -1) return prev

      const realIdx = prev.length - 1 - idx
      const updated = [...prev]
      updated[realIdx] = {
        ...(updated[realIdx] as ProfileStep),
        state: 'failed',
        errorMessage: message,
      }
      return updated
    })
  }

  function connectConfiguratorStream(
    createdDatasetId: string,
    options: { resetReconnectAttempts?: boolean } = {},
  ) {
    if (options.resetReconnectAttempts ?? true) {
      streamReconnectAttemptsRef.current = 0
    }
    sseClientRef.current?.close()
    sseClientRef.current = createSSEClient(
      configuratorMessagesPath(createdDatasetId),
      (event) => {
        void handleConfiguratorEvent(createdDatasetId, event)
      },
      {
        fetcher: authFetch,
        onTransportError: () => {
          void handleConfiguratorTransportError(createdDatasetId)
        },
      },
    )
    setStreamConnected(true)
    setStreamHadConnected(true)
  }

  async function handleConfiguratorEvent(createdDatasetId: string, event: SSEEvent) {
    streamReconnectAttemptsRef.current = 0
    setErrorMessage((current) => (current === STREAM_RECONNECTING_MESSAGE ? null : current))

    if (event.event === 'thinking_trace_entry') {
      if (profilingStartMsRef.current === undefined) {
        profilingStartMsRef.current = Date.now()
      }
      setTraceItems((prev) => [
        ...prev,
        { kind: 'step', stepId: crypto.randomUUID(), label: event.text, state: 'running' },
      ])
      return
    }

    if (event.event === 'query_started') {
      setTraceItems((prev) => {
        const idx = [...prev]
          .reverse()
          .findIndex(
            (s) => s.kind === 'step' && s.state === 'running' && !(s as ProfileStep).queryId,
          )
        if (idx === -1) return prev
        const realIdx = prev.length - 1 - idx
        const updated = [...prev]
        const step = updated[realIdx] as ProfileStep
        updated[realIdx] = {
          ...step,
          queryId: event.query_id,
          purpose: event.purpose,
          sql: event.sql,
          label: PURPOSE_LABELS[event.purpose] ?? step.label,
        }
        return updated
      })
      return
    }

    if (event.event === 'query_completed') {
      setTraceItems((prev) => {
        const idx = prev.findIndex(
          (s) => s.kind === 'step' && (s as ProfileStep).queryId === event.query_id,
        )
        if (idx === -1) return prev
        const updated = [...prev]
        updated[idx] = {
          ...(updated[idx] as ProfileStep),
          state: 'done',
          rowCount: event.row_count,
          durationMs: event.duration_ms,
          resultSample: event.result_sample,
        }
        return updated
      })
      return
    }

    if (event.event === 'query_failed') {
      setTraceItems((prev) => {
        const idx = prev.findIndex(
          (s) => s.kind === 'step' && (s as ProfileStep).queryId === event.query_id,
        )
        if (idx === -1) return prev
        const updated = [...prev]
        updated[idx] = {
          ...(updated[idx] as ProfileStep),
          state: 'failed',
          durationMs: event.duration_ms,
          errorMessage: event.message,
        }
        return updated
      })
      return
    }

    if (event.event === 'prose_chunk') {
      // Commentary-only prose between profile queries; questions use ask_clarification_started.
      setTraceItems((prev) => [
        ...prev,
        { kind: 'commentary', id: crypto.randomUUID(), text: event.markdown },
      ])
      return
    }

    if (event.event === 'done') {
      await loadDatasetSummary(createdDatasetId)
      return
    }

    if (event.event === 'ask_clarification_started') {
      applyAskClarification(event.question_id ?? crypto.randomUUID(), event.question, event.options)
      return
    }

    if (event.event === 'error') {
      sseClientRef.current?.close()
      sseClientRef.current = null
      setStreamConnected(false)
      setStreamHadConnected(false)
      markLatestRunningTraceStepFailed(
        'This profiling step ended when the configurator session failed.',
      )
      setClarificationIdle(false)
      setErrorMessage(event.message)
      setIsFinalizing(false)
    }
  }

  async function showReadyIfDatasetFinished(createdDatasetId: string): Promise<boolean> {
    try {
      const dataset = await getDataset(createdDatasetId)
      if (dataset.configurator_state === 'ready') {
        applyFinalizedDataset(dataset)
        return true
      }
    } catch {
      return false
    }
    return false
  }

  async function loadDatasetSummary(createdDatasetId: string) {
    try {
      const dataset = await getDataset(createdDatasetId)
      applyFinalizedDataset(dataset)
    } catch (error) {
      setErrorMessage(
        error instanceof Error ? error.message : 'Unable to load the finalized dataset.',
      )
    } finally {
      setIsFinalizing(false)
    }
  }

  /**
   * The agent can ask the next question (or finalize) after a long model turn
   * while the SSE client still looks connected. Progress is derived from
   * in-memory messages, so a missed `ask_clarification_started` leaves the
   * card on "Thinking…". Poll the durable session while idle, and also after
   * the stream drops while waiting, so a later pending question replaces a
   * stale one.
   */
  useEffect(() => {
    const streamDroppedWhileWaiting = streamHadConnected && !streamConnected && !clarificationIdle
    if (
      (!clarificationIdle && !streamDroppedWhileWaiting) ||
      datasetId === null ||
      summary !== null
    ) {
      return
    }

    const idleDatasetId = datasetId
    let cancelled = false

    async function recoverFromSession() {
      try {
        const snapshot = await getConfiguratorSession(idleDatasetId)
        if (cancelled) return

        if (snapshot.session.status === 'finalized') {
          await loadDatasetSummary(idleDatasetId)
          return
        }

        if (snapshot.session.status === 'error') {
          setClarificationIdle(false)
          setErrorMessage(snapshot.session.last_error ?? 'The configurator session failed.')
          return
        }

        const nextId = snapshot.session.resumable_state?.next_question_id
        const displayedPending = clarificationMessagesRef.current.at(-1)
        if (
          typeof nextId === 'string' &&
          displayedPending?.role === 'ai' &&
          displayedPending.id !== nextId
        ) {
          applySessionSnapshot(snapshot)
          return
        }

        const knownIds = clarificationMessagesRef.current
          .filter((message) => message.role === 'ai')
          .map((message) => message.id)
        const pending = pendingClarificationFromSession(snapshot, knownIds)
        if (pending === null) return

        applyAskClarification(pending.questionId, pending.question, pending.options)
      } catch {
        // SSE remains the primary path; polling is recovery only.
      }
    }

    void recoverFromSession()
    const intervalId = window.setInterval(() => {
      void recoverFromSession()
    }, IDLE_SESSION_POLL_MS)

    return () => {
      cancelled = true
      window.clearInterval(intervalId)
    }
  }, [clarificationIdle, datasetId, streamConnected, streamHadConnected, summary])

  const clarifyPairs = pairClarificationMessages(clarificationMessages)
  const selectedConnection =
    connections.find((connection) => connection.id === selectedConnectionId) ?? null
  const readySummary = summary?.configurator_state === 'ready' ? summary : null
  const railSegments = buildRailSegments({
    selectedConnection,
    selectedTable,
    currentStep,
    traceItems,
    profileComplete,
    profileDurationMs,
    clarifyPairs,
    summary: readySummary,
  })

  if (modelSetup && readySummary === null) {
    return (
      <div className="cf-page" role="main" aria-label="Configurator page">
        <section className="cf-page__stack">
          <div>
            <h1 className="cf-extracted-5">Continue configuration</h1>
            <p className="cf-extracted-6">
              The Configurator needs a model. <ModelSetupHint setup={modelSetup} />
            </p>
            <p className="cf-extracted-6">
              Once setup is complete, reopen {selectedTable?.table_name ?? 'this Dataset'} from Datasets to continue.
            </p>
          </div>
          <Link className="font-medium underline" to={routePath('datasets')}>Back to Datasets</Link>
        </section>
      </div>
    )
  }

  const profileStopped = currentStep === 3 && !profileComplete &&
    errorMessage !== null && errorMessage !== STREAM_RECONNECTING_MESSAGE

  return (
    <div
      aria-label={readySummary === null ? 'Configurator page' : undefined}
      className="cf-page"
      role={readySummary === null ? 'main' : undefined}
    >
      <section
        className="cf-page__stack"
        data-fill={
          currentStep === 2 || (clarifyPairs.length > 0 && readySummary === null && !isResuming)
            ? '1'
            : '0'
        }
      >
        {readySummary === null ? (
          <>
            <div className="cf-extracted-1">
              <div>
                <div className="cf-extracted-2">
                  <span>Datasets</span>
                  <span className="cf-extracted-3">/</span>
                  <span className="cf-extracted-4">
                    {isResumeRoute ? 'Configure' : 'New dataset'}
                  </span>
                </div>
                <h1 className="cf-extracted-5">
                  {summary
                    ? `${summary.schema_name}.${summary.table_name}`
                    : isResumeRoute
                      ? 'Continue configuration'
                      : 'Create a new dataset'}
                </h1>
                {summary === null && !profileStopped ? (
                  <p className="cf-extracted-6">
                    {isResumeRoute
                      ? 'Answer the remaining questions to finish the semantic layer.'
                      : currentStep === 1
                        ? 'Choose where to get the data for this dataset.'
                        : 'Choose a table. EtchBI profiles the data and asks a few questions to learn what the columns mean.'}
                  </p>
                ) : null}
              </div>
              {selectedTable && summary === null ? (
                <span className="cf-extracted-7">
                  {selectedTable.schema_name}.{selectedTable.table_name}
                </span>
              ) : null}
            </div>
            {profileStopped && datasetId ? (
              <Link
                className="font-medium underline"
                to={routePath('datasetConfigure', { datasetId })}
              >
                Retry configuration
              </Link>
            ) : <ProgressRail segments={railSegments} />}
          </>
        ) : null}

        {errorMessage && currentStep >= 3 ? (
          <div className="cf-error-banner cf-extracted-8">{errorMessage}</div>
        ) : null}

        {isResuming ? (
          <div className="cf-loading-state rounded-none border-x-0 border-t-0 px-4 py-6 text-sm text-ink-soft">
            Loading the unfinished configuration…
          </div>
        ) : null}

        {currentStep === 1 && !isResumeRoute ? (
          <Step1Connection
            connections={connections}
            errorMessage={errorMessage}
            isLoading={isLoadingConnections}
            onSelect={(connectionId) => void loadTablesForConnection(connectionId)}
            selectedConnectionId={selectedConnectionId}
          />
        ) : null}

        {currentStep === 2 && !isResumeRoute ? (
          <Step2Table
            errorMessage={errorMessage}
            existingDatasetId={existingDatasetId}
            isLoading={isLoadingTables}
            isLoadingPreview={isLoadingPreview}
            modelSetup={selectedConnection?.model_setup}
            onBack={handleBackToConnections}
            onContinue={() => void handleContinueToProfile()}
            onSearchChange={setTableSearch}
            onSelect={handleSelectTable}
            preview={preview}
            previewError={previewError}
            searchValue={tableSearch}
            selectedTable={selectedTable}
            tables={tables}
          />
        ) : null}

        {currentStep >= 3 &&
        readySummary === null &&
        !isResuming &&
        !(isResumeRoute && traceItems.length === 0) ? (
          <ProfileTrace
            isFinalizing={isFinalizing}
            items={traceItems}
            onFinalize={() => void handleFinalize()}
            stopped={profileStopped}
            profileComplete={profileComplete}
            profileDurationMs={profileDurationMs}
            showFinalize={profileComplete && clarifyPairs.length === 0}
          />
        ) : null}

        {clarifyPairs.length > 0 && readySummary === null && !isResuming ? (
          <ClarifyCard
            canSend={datasetId !== null && draftAnswer.trim().length > 0}
            clarificationIdle={clarificationIdle}
            draftAnswer={draftAnswer}
            isFinalizing={isFinalizing}
            isSubmitting={isSubmittingAnswer}
            onChangeDraft={setDraftAnswer}
            onFinalize={() => void handleFinalize()}
            onSend={() => void handleSendAnswer()}
            pairs={clarifyPairs}
          />
        ) : null}

        {readySummary !== null && datasetId !== null ? (
          <DatasetReadyCard
            connectionName={selectedConnection?.name}
            datasetId={datasetId}
            openQuestionsAtFinalize={openQuestionsAtFinalize}
            summary={readySummary}
          />
        ) : null}
      </section>
    </div>
  )
}
