import { Button } from '@/components/ui/button'
import { Bookmark, Check, Copy as CopyIcon, LayoutDashboard } from 'lucide-react'
import { useState } from 'react'
import { Link, useInRouterContext, useParams } from 'react-router-dom'

import { FeedbackRow } from '@/features/feedback/FeedbackRow'
import { TraceModal } from '@/features/trace/TraceModal'
import { WhyThisAnswer } from '@/features/conversations/WhyThisAnswer'
import { keepTurn } from '@/features/conversations/api'
import { completeAnswerEligibility, stripPlacements, type AnswerVisual } from '@/lib/answerParts'
import type { AddToReportRef } from '@/features/chat/api'
import { routePath } from '@/lib/routePolicy'
import { AnswerCard } from './AnswerCard'
import { ChatWorkingHeader } from './ChatWorkingHeader'
import { FollowUpRail } from './FollowUpRail'
import { ThinkingTrace } from './ThinkingTrace'
import { VisualActions } from './VisualActions'
import { PublicWorkTimeline } from '@/features/agentTimeline/PublicWorkTimeline'
import type { AgentTimelineStep } from '@/features/agentTimeline/agentTimeline'

interface QueryRecord {
  query_id: string
  sql: string
  purpose: string
  rowCount: number
  durationMs: number
  rows: Record<string, unknown>[]
  errorCode?: string
  errorMessage?: string
  designated?: boolean
}

interface ThinkingEntry {
  text: string
}

interface FollowUp {
  label: string
  prefill: string
}

interface UserMessageProps {
  who: 'user'
  text: string
}

interface AssistantMessageProps {
  who: 'assistant'
  prose?: string
  state?: 'complete' | 'incomplete' | 'streaming'
  thinkingEntries?: ThinkingEntry[]
  timeline?: AgentTimelineStep[]
  thinkingStreaming?: boolean
  /** Live elapsed time (ms) since the question was sent — only meaningful
   * while `thinkingStreaming` is true. */
  elapsedMs?: number
  /** Closes the SSE stream early. Only rendered while streaming. */
  onStop?: () => void
  stopLabel?: string
  queries?: QueryRecord[]
  widgets?: Record<string, unknown>[]
  /** The visuals the prose places with `[[visual:<id>]]`. */
  visuals?: AnswerVisual[]
  followUps?: FollowUp[]
  canViewTrace?: boolean
  conversationId?: string
  turnId?: string
  canGiveFeedback?: boolean
  canPin?: boolean
  keepEligible?: boolean
  keepIneligibleReason?: string | null
  keptAnswerId?: string | null
  keptVisualIds?: string[]
  semanticLayerVersion?: string | null
  /** Ask the model to add this turn's Answer to the report. Absent where
   *  there is no report to add to (nothing renders). */
  onAddToReport?: (ref: AddToReportRef) => void
  /** True while a turn streams: a new message cannot start until it ends. */
  addToReportDisabled?: boolean
  /** Client-side timestamp captured when this turn's `done` SSE event
   * arrived — never fabricated, absent for streaming/persisted turns whose
   * completion this session didn't observe. */
  completedAt?: number
  /** The canvas operation represented by this assistant receipt was reverted. */
  undone?: boolean
  onSelectFollowUp?: (followUp: FollowUp) => void
}

type MessageRendererProps = UserMessageProps | AssistantMessageProps

export function MessageRenderer(props: MessageRendererProps) {
  const [showFailurePopover, setShowFailurePopover] = useState(false)
  const [keptThisSession, setKeptThisSession] = useState(false)
  const [savedDestination, setSavedDestination] = useState<{ kind: 'answer' | 'visual'; id: string } | null>(null)
  const [keepBusy, setKeepBusy] = useState(false)
  const [keepError, setKeepError] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)

  if (props.who === 'user') {
    return (
      <div className="cx-question-row">
        <div data-testid="user-bubble" className="cx-userbub">
          {props.text}
        </div>
      </div>
    )
  }

  const {
    prose,
    state = 'complete',
    thinkingEntries = [],
    timeline,
    thinkingStreaming = false,
    elapsedMs = 0,
    onStop,
    stopLabel,
    queries = [],
    widgets = [],
    visuals = [],
    followUps = [],
    canViewTrace = false,
    conversationId,
    turnId,
    canGiveFeedback = false,
    canPin = false,
    keepEligible,
    keepIneligibleReason = null,
    keptAnswerId = null,
    keptVisualIds = [],
    semanticLayerVersion = null,
    onAddToReport,
    addToReportDisabled = false,
    completedAt,
    undone = false,
    onSelectFollowUp,
  } = props as AssistantMessageProps
  const canTrace = Boolean(canViewTrace && conversationId && turnId)
  const showKeep = Boolean(canPin && state === 'complete' && conversationId && turnId)
  const showAddToReport = Boolean(
    onAddToReport &&
      state === 'complete' &&
      conversationId &&
      turnId &&
      keepEligible === true,
  )
  const hasAnswerSurface = Boolean(prose || widgets.length > 0 || visuals.length > 0)
  const showActions = hasAnswerSurface && (state === 'complete' || state === 'incomplete')
  const completeEligibility = completeAnswerEligibility(prose ?? '', visuals)
  const answerVisualCount = completeEligibility.visuals.length
  const multiVisual = state === 'complete' && completeEligibility.isMultiVisual
  const answerKeepEnabled = multiVisual
    ? completeEligibility.eligible
    : keepEligible === true
  const answerKeepReason = multiVisual
    ? completeEligibility.reason
    : keepIneligibleReason
  const savedAnswerId = savedDestination?.kind === 'answer' ? savedDestination.id : keptAnswerId
  const footerVisualId = answerVisualCount === 1 ? completeEligibility.visuals[0]?.id : 'answer'
  const footerAlreadyKept = Boolean(savedAnswerId) || keptThisSession || Boolean(!multiVisual && footerVisualId && keptVisualIds.includes(footerVisualId))
  // The query the model stood behind when the turn says which (a stored turn);
  // while a turn is still streaming, the last query it ran.
  const selectedSql = (
    queries.find((query) => query.designated && query.sql) ??
    [...queries].reverse().find((query) => query.sql)
  )?.sql

  async function handleCopy() {
    if (!prose) return
    await navigator.clipboard?.writeText?.(stripPlacements(prose))
    setCopied(true)
    window.setTimeout(() => setCopied(false), 1_200)
  }

  return (
    <div style={{ marginBottom: 28, display: 'flex', flexDirection: 'column', gap: 16 }}>
      {thinkingStreaming && timeline ? (
        <ChatWorkingHeader
          elapsedMs={elapsedMs}
          onStop={onStop}
          {...(stopLabel ? { stopLabel, stopAriaLabel: stopLabel } : {})}
        />
      ) : null}

      {timeline && timeline.length > 0 ? (
        <PublicWorkTimeline steps={timeline} streaming={thinkingStreaming} />
      ) : !timeline && (thinkingEntries.length > 0 || thinkingStreaming) ? (
        <ThinkingTrace entries={thinkingEntries} streaming={thinkingStreaming} />
      ) : null}

      {hasAnswerSurface && (
        <AnswerCard
          prose={prose}
          widgets={widgets}
          visuals={visuals}
          renderVisualActions={
            conversationId && turnId && state === 'complete'
              ? (visual) => (
                  <VisualActions
                    conversationId={conversationId}
                    turnId={turnId}
                    visual={visual}
                    canKeep={canPin}
                    initiallyKept={keptVisualIds.includes(visual.id)}
                    onAddToReport={onAddToReport}
                    addToReportDisabled={addToReportDisabled}
                  />
                )
              : undefined
          }
          queries={queries}
          showQueryDetails={!timeline}
          completedAt={completedAt}
          undone={undone}
        >
          {showActions ? (
            <div className="cx-actions cx-actions--answer">
              {prose ? (
                <Button variant="ghost" type="button" className="cx-act" onClick={() => void handleCopy()}>
                  {copied ? <Check size={14} /> : <CopyIcon size={14} />}
                  {copied ? 'Copied' : 'Copy'}
                </Button>
              ) : null}

              {showKeep ? (
                <Button variant="ghost"
                  type="button"
                  aria-label={footerAlreadyKept
                    ? 'Kept'
                    : multiVisual
                      ? `Keep answer · ${answerVisualCount} visuals`
                      : 'Keep this answer'}
                  className="cx-act"
                  data-on={footerAlreadyKept ? '1' : '0'}
                  disabled={keepBusy || footerAlreadyKept || !answerKeepEnabled}
                  title={answerKeepEnabled ? undefined : (answerKeepReason ?? undefined)}
                  onClick={() => {
                    if (!conversationId || !turnId) return
                    setKeepBusy(true)
                    setKeepError(null)
                    const options = multiVisual ? { scope: 'answer' as const } : undefined
                    void (options
                      ? keepTurn(conversationId, turnId, options)
                      : keepTurn(conversationId, turnId))
                      .then((result) => {
                        if (multiVisual) {
                          if (result.kind !== 'answer') {
                            setKeepError('The server did not confirm that the complete answer was saved.')
                            return
                          }
                          setSavedDestination({ kind: 'answer', id: result.kept_answer_id })
                          return
                        }
                        setKeptThisSession(true)
                        if ('pin_id' in result && result.pin_id) {
                          setSavedDestination({ kind: 'visual', id: result.pin_id })
                        }
                      })
                      .catch((err: unknown) => {
                        setKeepError(
                          err instanceof Error ? err.message : 'This answer cannot be kept yet.',
                        )
                      })
                      .finally(() => setKeepBusy(false))
                  }}
                >
                  <Bookmark size={14} />
                  {footerAlreadyKept ? 'Kept' : multiVisual ? `Keep answer · ${answerVisualCount} visuals` : 'Keep'}
                </Button>
              ) : null}

              {showAddToReport ? (
                <Button variant="ghost"
                  type="button"
                  aria-label={multiVisual ? 'Add all answer visuals to the report' : 'Add this answer to the report'}
                  className="cx-act"
                  disabled={addToReportDisabled || (multiVisual && !completeEligibility.eligible)}
                  onClick={() => {
                    if (turnId) onAddToReport?.(multiVisual
                      ? { turn_id: turnId, scope: 'answer' }
                      : { turn_id: turnId })
                  }}
                >
                  <LayoutDashboard size={14} />
                  {multiVisual ? answerVisualCount === 2 ? 'Add both to report' : `Add all ${answerVisualCount} visuals to report` : 'Add to report'}
                </Button>
              ) : null}

              {canGiveFeedback && turnId ? <FeedbackRow turnId={turnId} /> : null}

              {canTrace && state === 'complete' ? (
                <TraceModal
                  conversationId={conversationId!}
                  turnId={turnId!}
                  triggerClassName="cx-act cx-act--trace"
                />
              ) : null}
            </div>
          ) : null}
          {multiVisual && !completeEligibility.eligible && answerKeepReason ? (
            <p className="cv-why" role="status">{answerKeepReason}</p>
          ) : null}
          {savedAnswerId ? <KeptNotice kind="answer" id={savedAnswerId} visualCount={answerVisualCount} /> : null}
          {savedDestination?.kind === 'visual' ? <KeptNotice kind="visual" id={savedDestination.id} /> : null}
          {keptThisSession && !savedDestination && !keptAnswerId ? <KeptNotice kind="visual" /> : null}
          {keepError ? (
            <p className="cv-why" role="alert">
              {keepError}
            </p>
          ) : null}
          {conversationId && state === 'complete' ? (
            <WhyThisAnswer
              conversationId={conversationId}
              keepIneligibleReason={keepEligible ? null : keepIneligibleReason}
              sql={selectedSql}
              semanticLayerVersion={semanticLayerVersion}
            />
          ) : null}
        </AnswerCard>
      )}

      {followUps.length > 0 && onSelectFollowUp ? (
        <FollowUpRail items={followUps} onPick={onSelectFollowUp} />
      ) : null}

      {state === 'incomplete' && (
        <div style={{ display: 'grid', gap: 10 }}>
          <Button variant="ghost"
            data-testid="incomplete-pill"
            type="button"
            onClick={() => setShowFailurePopover((value) => !value)}
            className="cx-incomplete chat-incomplete-marker"
          >
            Incomplete
          </Button>

          {showFailurePopover && (
            <div
              className="cx-failure-popover"
            >
              <div
                className="cx-failure-popover__title"
              >
                Why did this fail?
              </div>
              <p
                className="cx-failure-popover__body"
              >
                The assistant stopped before it could finish a grounded answer.
                Open the trace to jump straight to the failure section.
              </p>
              {canTrace ? (
                <TraceModal
                  conversationId={conversationId!}
                  turnId={turnId!}
                  triggerLabel="View trace"
                  initialSection="error"
                />
              ) : null}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

/** Keep saves the Answer on its own, so the only follow-up is where to find
 *  it. The link needs a router and a Dataset in the route; without either the
 *  notice is plain text. */
function KeptNotice({ kind, id, visualCount }: { kind: 'answer' | 'visual'; id?: string; visualCount?: number }) {
  return useInRouterContext()
    ? <RoutedKeptNotice kind={kind} id={id} visualCount={visualCount} />
    : <p className="cv-why" role="status">{kind === 'answer' ? `Answer kept · ${visualCount ?? 0} visuals.` : 'Kept. Find it in Kept Answers.'}</p>
}

function RoutedKeptNotice({ kind, id, visualCount }: { kind: 'answer' | 'visual'; id?: string; visualCount?: number }) {
  const { datasetId } = useParams<{ datasetId: string }>()
  return (
    <p className="cv-why" role="status">
      {kind === 'answer' ? `Answer kept · ${visualCount ?? 0} visuals. Find it in ` : 'Kept. Find it in '}
      {datasetId ? (
        <Link to={`${routePath('datasetPins', { datasetId })}${id ? `?${kind === 'answer' ? 'answer' : 'pin'}=${encodeURIComponent(id)}` : ''}`}>Kept Answers</Link>
      ) : (
        'Kept Answers'
      )}
      .
    </p>
  )
}
