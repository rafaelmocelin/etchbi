import { useCallback, useEffect, useRef, useState } from 'react'

import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { SectionLabel } from '@/components/ui/section-label'
import { StatusDot } from '@/components/ui/status-dot'
import {
  cancelModelCheck,
  getModelCheck,
  getModelCheckEstimate,
  listModelChecks,
  startModelCheck,
  type ModelCheckDetail,
  type ModelCheckEstimate,
  type ModelCheckSummary,
} from '@/features/workspace-settings/api'
import {
  type ArmView,
  type CaseRow,
  type CheckStateView,
  caseProgress,
  caseRows,
  checkStateView,
  confirmCopy,
  earlierChecks,
  historyRows,
  MODEL_CHECK_CAVEAT,
  MODEL_CHECK_POLL_INTERVAL_MS,
  shouldPollCheck,
  totalCostText,
} from '@/features/workspace-settings/modelCheckView'

type EstimateState =
  | { status: 'loading' }
  | { status: 'ready'; value: ModelCheckEstimate }
  | { status: 'error'; message: string }

function errorText(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback
}

function ArmLine({ arm }: { arm: ArmView }) {
  return (
    <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-ink-soft">
      <span className="inline-flex items-center gap-2">
        <StatusDot status={arm.tone} />
        <span className="font-medium text-ink">
          {arm.label}: {arm.result}
        </span>
      </span>
      <span>· {arm.seconds}</span>
      <span>· {arm.cost}</span>
      {arm.failedChecks.length > 0 ? (
        <span className="basis-full">Failed: {arm.failedChecks.join(', ')}</span>
      ) : null}
      {arm.error ? <span className="basis-full">{arm.error}</span> : null}
    </p>
  )
}

function AnswerText({ label, text }: { label: string; text: string | null }) {
  return (
    <div>
      <SectionLabel>{label}</SectionLabel>
      <p className="mt-2 whitespace-pre-wrap text-sm text-ink">{text ?? 'No answer text.'}</p>
    </div>
  )
}

function CaseItem({ row }: { row: CaseRow }) {
  const answersAvailable = row.etchbi !== null || row.control !== null
  return (
    <li className="grid gap-2 border-t border-rule py-4">
      <p className="flex items-center gap-2 text-sm font-medium text-ink">
        <StatusDot status={row.tone} />
        {row.title}
        <span className="font-normal text-muted">{row.statusLabel}</span>
      </p>
      {row.failure ? <p className="text-sm text-ink-soft">{row.failure}</p> : null}
      {row.etchbi ? <ArmLine arm={row.etchbi} /> : null}
      {row.control ? <ArmLine arm={row.control} /> : null}
      {answersAvailable ? (
        <details className="text-sm">
          <summary className="cursor-pointer text-ink-soft hover:text-ink">Read the answers</summary>
          <div className="mt-3 grid gap-4">
            <AnswerText label="EtchBI answer" text={row.etchbi?.answer ?? null} />
            <AnswerText label="Control answer" text={row.control?.answer ?? null} />
          </div>
        </details>
      ) : null}
    </li>
  )
}

export function ModelCheckPanel({ onCheckFinished }: { onCheckFinished: () => void }) {
  const [checks, setChecks] = useState<ModelCheckSummary[] | null>(null)
  const [listError, setListError] = useState<string | null>(null)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detailState, setDetailState] = useState<{ id: string; detail: ModelCheckDetail } | null>(
    null,
  )
  const [detailError, setDetailError] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [estimate, setEstimate] = useState<EstimateState>({ status: 'loading' })
  const [isStarting, setIsStarting] = useState(false)
  const [isCancelling, setIsCancelling] = useState(false)
  const [now] = useState(() => new Date())
  const isMountedRef = useRef(false)
  const onCheckFinishedRef = useRef(onCheckFinished)
  const wasPollingRef = useRef(false)

  useEffect(() => {
    onCheckFinishedRef.current = onCheckFinished
  })

  const refreshList = useCallback(() => {
    listModelChecks()
      .then((list) => {
        if (!isMountedRef.current) return
        setChecks(list)
        setListError(null)
      })
      .catch((error: unknown) => {
        if (!isMountedRef.current) return
        setListError(errorText(error, 'Unable to load model checks.'))
      })
  }, [])

  useEffect(() => {
    isMountedRef.current = true
    refreshList()
    return () => {
      isMountedRef.current = false
    }
  }, [refreshList])

  const activeId = selectedId ?? checks?.[0]?.id ?? null
  const shown = detailState && detailState.id === activeId ? detailState.detail : null
  const polling = shouldPollCheck(shown?.state)

  // The Accuracy label depends on the latest finished check, so a check that
  // stops being polled has just finished: refetch the model and the list.
  useEffect(() => {
    const wasPolling = wasPollingRef.current
    wasPollingRef.current = polling
    if (wasPolling && !polling) {
      onCheckFinishedRef.current()
      refreshList()
    }
  }, [polling, refreshList])

  useEffect(() => {
    if (activeId === null) return
    let cancelled = false
    getModelCheck(activeId)
      .then((detail) => {
        if (cancelled) return
        setDetailState({ id: activeId, detail })
        setDetailError(null)
      })
      .catch((error: unknown) => {
        if (cancelled) return
        setDetailError(errorText(error, 'Unable to load this check.'))
      })
    return () => {
      cancelled = true
    }
  }, [activeId])

  useEffect(() => {
    if (activeId === null || !polling) return
    let cancelled = false
    let timer = 0
    const tick = () => {
      getModelCheck(activeId)
        .then((detail) => {
          if (cancelled) return
          setDetailState({ id: activeId, detail })
          setDetailError(null)
          if (shouldPollCheck(detail.state)) {
            timer = window.setTimeout(tick, MODEL_CHECK_POLL_INTERVAL_MS)
          }
        })
        .catch((error: unknown) => {
          if (cancelled) return
          setDetailError(errorText(error, 'Unable to load this check.'))
          timer = window.setTimeout(tick, MODEL_CHECK_POLL_INTERVAL_MS)
        })
    }
    timer = window.setTimeout(tick, MODEL_CHECK_POLL_INTERVAL_MS)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [activeId, polling])

  async function openConfirm() {
    setConfirmOpen(true)
    setEstimate({ status: 'loading' })
    try {
      const value = await getModelCheckEstimate()
      if (!isMountedRef.current) return
      setEstimate({ status: 'ready', value })
    } catch (error) {
      if (!isMountedRef.current) return
      setEstimate({ status: 'error', message: errorText(error, 'Unable to estimate the cost.') })
    }
  }

  async function handleStart() {
    setIsStarting(true)
    setActionError(null)
    try {
      const summary = await startModelCheck()
      if (!isMountedRef.current) return
      setConfirmOpen(false)
      setSelectedId(null)
      setChecks((current) => [summary, ...(current ?? []).filter((c) => c.id !== summary.id)])
      setDetailState({ id: summary.id, detail: { ...summary, cases: [] } })
      setDetailError(null)
    } catch (error) {
      if (!isMountedRef.current) return
      setConfirmOpen(false)
      setActionError(errorText(error, 'Unable to start the check.'))
    } finally {
      if (isMountedRef.current) setIsStarting(false)
    }
  }

  async function handleCancel() {
    if (shown === null) return
    const checkId = shown.id
    const reportedCases = shown.cases
    setIsCancelling(true)
    setActionError(null)
    try {
      const summary = await cancelModelCheck(checkId)
      if (!isMountedRef.current) return
      setDetailState({ id: checkId, detail: { ...summary, cases: reportedCases } })
      setChecks((current) => current?.map((c) => (c.id === summary.id ? summary : c)) ?? current)
    } catch (error) {
      if (!isMountedRef.current) return
      setActionError(errorText(error, 'Unable to cancel the check.'))
    } finally {
      if (isMountedRef.current) setIsCancelling(false)
    }
  }

  let view: CheckStateView
  if (checks === null) {
    view = listError
      ? { state: 'idle', headline: 'Model checks unavailable', tone: 'muted', detail: null }
      : { state: 'idle', headline: 'Loading model checks...', tone: 'muted', detail: null }
  } else if (shown !== null) {
    view = checkStateView(shown, shown.cases.length)
  } else if (activeId === null) {
    view = checkStateView(null)
  } else {
    view = { state: 'idle', headline: 'Loading the check...', tone: 'muted', detail: null }
  }

  const earlier = checks === null ? [] : earlierChecks(checks)
  const rows = shown !== null && shown.state !== 'queued' ? caseRows(shown) : []

  return (
    <div className="grid gap-4 border-t border-rule pt-6">
      <div className="flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
        <div>
          <SectionLabel>Model check</SectionLabel>
          <p className="mt-2 flex items-center gap-2 text-sm font-medium text-ink">
            <StatusDot status={view.tone} />
            {view.headline}
          </p>
          {view.detail ? <p className="mt-1 text-sm text-ink-soft">{view.detail}</p> : null}
        </div>
        <div className="flex flex-wrap gap-2">
          {polling ? (
            <Button
              type="button"
              variant="outline"
              disabled={isCancelling}
              onClick={() => void handleCancel()}
            >
              {isCancelling ? 'Cancelling...' : 'Cancel check'}
            </Button>
          ) : null}
          <Button
            type="button"
            variant="outline"
            disabled={polling}
            onClick={() => void openConfirm()}
          >
            Test this model
          </Button>
        </div>
      </div>

      {actionError ? <Banner variant="negative">{actionError}</Banner> : null}
      {listError ? <Banner variant="negative">{listError}</Banner> : null}
      {detailError ? <Banner variant="negative">{detailError}</Banner> : null}

      {shown !== null && polling ? (
        <p className="text-sm text-ink-soft">{caseProgress(shown.cases.length)} cases done.</p>
      ) : null}

      {rows.length > 0 ? <ol className="grid">{rows.map((row) => <CaseItem key={row.id} row={row} />)}</ol> : null}

      {shown !== null && !polling ? (
        <div className="grid gap-3 border-t border-rule pt-4">
          <p className="text-sm text-ink-soft">{totalCostText(shown.total_cost)}</p>
          {!shown.is_current_config ? (
            <p className="text-sm text-muted">
              This check ran on an earlier model configuration, so it does not label the current model.
            </p>
          ) : null}
          <p className="text-sm text-ink-soft">{MODEL_CHECK_CAVEAT}</p>
        </div>
      ) : null}

      {earlier.length > 0 ? (
        <div className="grid gap-3 border-t border-rule pt-6">
          <div className="flex items-center justify-between gap-4">
            <SectionLabel>Earlier checks</SectionLabel>
            {selectedId !== null ? (
              <Button type="button" variant="ghost" onClick={() => setSelectedId(null)}>
                Back to latest
              </Button>
            ) : null}
          </div>
          <ul className="grid">
            {historyRows(earlier, now).map((row) => (
              <li key={row.id} className="border-t border-rule first:border-t-0">
                <button
                  type="button"
                  aria-current={row.id === activeId ? 'true' : undefined}
                  onClick={() => setSelectedId(row.id)}
                  className="grid w-full gap-x-6 gap-y-1 py-3 text-left text-sm text-ink-soft hover:bg-highlight hover:text-ink md:grid-cols-[10rem_minmax(0,1fr)_minmax(0,2fr)_6rem] md:items-baseline"
                >
                  <span className="text-muted">{row.date}</span>
                  <span className="grid gap-1">
                    <span className="admin-code">{row.model}</span>
                    {row.earlierModel ? <span className="text-muted">Earlier model</span> : null}
                  </span>
                  <span>{row.verdict}</span>
                  <span>{row.cost}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <Dialog
        open={confirmOpen}
        onOpenChange={(open) => {
          if (!open) setConfirmOpen(false)
        }}
      >
        <DialogContent className="workspace-settings-dialog border-rule bg-raised text-ink sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Test this model</DialogTitle>
            <DialogDescription>
              EtchBI asks eight benchmark questions of this model and of the direct-model control, then
              checks the numbers in each answer. The check keeps running if you leave this page.
            </DialogDescription>
          </DialogHeader>
          {estimate.status === 'loading' ? (
            <p className="text-sm text-ink-soft">Estimating the cost...</p>
          ) : estimate.status === 'error' ? (
            <Banner variant="negative">{estimate.message}</Banner>
          ) : (
            <div className="grid gap-2 text-sm text-ink-soft">
              <p>{confirmCopy(estimate.value)}</p>
              <p>
                Model: <span className="admin-code text-ink">{estimate.value.model_id}</span>
              </p>
            </div>
          )}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setConfirmOpen(false)}>
              Cancel
            </Button>
            <Button
              type="button"
              disabled={estimate.status !== 'ready' || isStarting}
              onClick={() => void handleStart()}
            >
              {isStarting ? 'Starting...' : 'Start check'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
