import { useCallback, useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'

import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog'
import { getTrace, type TraceFeedback, type TraceRecord } from '@/features/trace/api'
import { traceNarration, traceToolErrors } from '@/features/trace/traceEntries'

interface TraceModalProps {
  conversationId: string
  turnId: string
  triggerLabel?: string
  triggerClassName?: string
  initialSection?: 'default' | 'error'
  /** Controlled visibility, for a caller whose own affordance opens the trace —
   * a dashboard tile reaches it from a menu item, which cannot nest this
   * component's button-styled trigger. Passing `open` suppresses that trigger
   * and hands visibility to the caller. */
  open?: boolean
  onOpenChange?: (open: boolean) => void
}

type FetchState =
  | { status: 'idle' }
  | { status: 'loading'; traceKey: string }
  | { status: 'loaded'; traceKey: string; trace: TraceRecord }
  | { status: 'error'; traceKey: string; message: string }

export function TraceModal({
  conversationId,
  turnId,
  triggerLabel = 'View trace',
  triggerClassName,
  initialSection = 'default',
  open: controlledOpen,
  onOpenChange,
}: TraceModalProps) {
  const [uncontrolledOpen, setUncontrolledOpen] = useState(false)
  const isControlled = controlledOpen !== undefined
  const open = isControlled ? controlledOpen : uncontrolledOpen
  const [fetchState, setFetchState] = useState<FetchState>({ status: 'idle' })
  const traceKey = `${conversationId}:${turnId}`

  const loadTrace = useCallback(() => {
    setFetchState({ status: 'loading', traceKey })
    void getTrace(conversationId, turnId)
      .then((payload) => {
        setFetchState((prev) =>
          prev.status === 'loading' && prev.traceKey === traceKey
            ? { status: 'loaded', traceKey, trace: payload }
            : prev,
        )
      })
      .catch((error: unknown) => {
        setFetchState((prev) =>
          prev.status === 'loading' && prev.traceKey === traceKey
            ? {
                status: 'error',
                traceKey,
                message: error instanceof Error ? error.message : 'Unable to load the trace.',
              }
            : prev,
        )
      })
  }, [conversationId, traceKey, turnId])

  const handleOpenChange = useCallback(
    (nextOpen: boolean) => {
      if (isControlled) {
        onOpenChange?.(nextOpen)
      } else {
        setUncontrolledOpen(nextOpen)
      }
      if (!nextOpen) {
        return
      }
      if (
        fetchState.status === 'idle' ||
        fetchState.traceKey !== traceKey ||
        fetchState.status === 'error'
      ) {
        loadTrace()
      }
    },
    [fetchState, isControlled, loadTrace, onOpenChange, traceKey],
  )

  // A controlled open never routes through the trigger, so the fetch the
  // trigger would have started has to start here instead. A failed load is
  // deliberately not retried: this effect re-runs on every fetch-state change,
  // and retrying an error would spin.
  useEffect(() => {
    if (!open) return
    const settledOnThisTurn = fetchState.status !== 'idle' && fetchState.traceKey === traceKey
    if (settledOnThisTurn) return
    loadTrace()
  }, [fetchState, loadTrace, open, traceKey])

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      {isControlled ? null : (
        <DialogTrigger asChild>
          <Button size="sm" type="button" variant="ghost" className={triggerClassName}>
            {triggerLabel}
          </Button>
        </DialogTrigger>
      )}

      <DialogContent
        className="trace-inspection-dialog sm:max-w-4xl"
        style={{
          maxHeight: '80vh',
          overflowY: 'auto',
        }}
      >
        <DialogHeader>
          <DialogTitle>Trace debugger</DialogTitle>
          <DialogDescription>
            Inspect the reasoning, SQL, LLM calls, widget payload, and feedback details for this
            assistant turn.
          </DialogDescription>
        </DialogHeader>

        {fetchState.status === 'loading' && (
          <p className="trace-inspection-muted" style={{ margin: 0 }}>
            Loading trace…
          </p>
        )}

        {fetchState.status === 'error' && (
          <p className="trace-inspection-error" role="alert" style={{ margin: 0 }}>
            {fetchState.message}
          </p>
        )}

        {fetchState.status === 'loaded' && (
          <TraceSections trace={fetchState.trace} initialSection={initialSection} />
        )}
      </DialogContent>
    </Dialog>
  )
}

function TraceSections({
  trace,
  initialSection,
}: {
  trace: TraceRecord
  initialSection: 'default' | 'error'
}) {
  const errorSectionRef = useRef<HTMLElement | null>(null)

  useEffect(() => {
    if (initialSection === 'error' && trace.state === 'incomplete') {
      errorSectionRef.current?.scrollIntoView()
    }
  }, [initialSection, trace.state])

  const narration = traceNarration(trace.thinking_trace)
  const toolErrors = traceToolErrors(trace.thinking_trace)

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      {trace.state === 'incomplete' && (
        <TraceSection title="Why did this fail?" sectionRef={errorSectionRef}>
          <p className="trace-inspection-empty" style={emptyLayoutStyle}>
            This turn ended early before the agent produced a complete grounded answer. Review the
            reasoning and SQL below to see where it stalled.
          </p>
        </TraceSection>
      )}

      <TraceSection title="Context">
        <div className="trace-inspection-details" style={detailGridStyle}>
          <span>Semantic version: {trace.semantic_layer_version ?? 'Unknown'}</span>
          <span>Context policy: {trace.context_policy_version ?? 'Unknown'}</span>
        </div>
      </TraceSection>

      <TraceSection title="Progress">
        {narration.length > 0 ? (
          <ul className="trace-inspection-list" style={listLayoutStyle}>
            {narration.map((text, index) => (
              <li key={`${text}-${index}`}>{text}</li>
            ))}
          </ul>
        ) : (
          <p className="trace-inspection-empty" style={emptyLayoutStyle}>
            No progress trace captured.
          </p>
        )}
      </TraceSection>

      {toolErrors.length > 0 ? (
        <TraceSection title="Errors returned to the model">
          <div className="trace-inspection-stack">
            {toolErrors.map((toolError, index) => (
              <article key={`${toolError.tool}-${index}`} className="trace-inspection-entry">
                <div className="trace-inspection-meta" style={metaRowStyle}>
                  <span>{toolError.tool}</span>
                </div>
                <p className="trace-inspection-error-text">{toolError.error}</p>
                <details>
                  <summary className="trace-inspection-summary">View the arguments sent</summary>
                  <pre className="trace-inspection-code" style={codeLayoutStyle}>
                    {toolError.input}
                  </pre>
                </details>
              </article>
            ))}
          </div>
        </TraceSection>
      ) : null}

      <TraceSection title="Queries">
        {trace.sql_runs.length > 0 ? (
          <div className="trace-inspection-stack">
            {trace.sql_runs.map((run, index) => (
              <article key={`${run.purpose}-${index}`} className="trace-inspection-entry">
                <div className="trace-inspection-meta" style={metaRowStyle}>
                  <span>
                    {run.purpose}
                    {run.designated ? ' · The query behind the answer' : ''}
                  </span>
                  <span>
                    {run.row_count} rows · {run.duration_ms} ms
                  </span>
                </div>
                <pre className="trace-inspection-code" style={codeLayoutStyle}>
                  {run.sql}
                </pre>
                <details>
                  <summary className="trace-inspection-summary">View result sample</summary>
                  <pre className="trace-inspection-code" style={codeLayoutStyle}>
                    {JSON.stringify(run.result_sample, null, 2)}
                  </pre>
                </details>
              </article>
            ))}
          </div>
        ) : (
          <p className="trace-inspection-empty" style={emptyLayoutStyle}>
            No SQL runs captured.
          </p>
        )}
      </TraceSection>

      <TraceSection title="LLM calls">
        {trace.time_accounting ? (
          <div className="trace-inspection-meta" style={metaRowStyle}>
            <span>
              Turn time: model {trace.time_accounting.model_ms} ms · SQL{' '}
              {trace.time_accounting.sql_ms} ms · unexplained {trace.time_accounting.unexplained_ms}{' '}
              ms
            </span>
          </div>
        ) : null}
        {trace.llm_calls.length > 0 ? (
          <div className="trace-inspection-stack">
            {trace.llm_calls.map((call, index) => (
              <article key={`${call.purpose}-${index}`} className="trace-inspection-entry">
                <div className="trace-inspection-meta" style={metaRowStyle}>
                  <span>{call.model_id}</span>
                  <span>{formatSkill(call.skill_role, call.skill_version)}</span>
                </div>
                <div className="trace-inspection-details" style={detailGridStyle}>
                  <span>Purpose: {call.purpose}</span>
                  <span>Input tokens: {call.usage_unknown ? 'Unknown' : call.tokens.input}</span>
                  <span>Output tokens: {call.usage_unknown ? 'Unknown' : call.tokens.output}</span>
                  <span>Cache read: {call.usage_unknown ? 'Unknown' : call.tokens.cache_read}</span>
                  <span>
                    Cache write: {call.usage_unknown ? 'Unknown' : call.tokens.cache_write}
                  </span>
                  <span>
                    Cost: {call.usage_unknown ? 'Unknown' : `$${call.cost_usd_estimated}`}
                  </span>
                  <span>Started: {call.started_at ?? 'Unknown'}</span>
                  <span>Completed: {call.completed_at ?? 'In progress'}</span>
                  <span>
                    Context: {call.context_manifest.estimated_tokens ?? 0} estimated tokens
                  </span>
                  <span>
                    Policy:{' '}
                    {call.context_policy_version ??
                      call.context_manifest.policy_version ??
                      'Unknown'}
                  </span>
                  <span>
                    First token {formatMs(call.first_content_ms)} · first byte{' '}
                    {formatMs(call.first_byte_ms)} · reasoning tokens{' '}
                    {call.reasoning_tokens !== null && call.reasoning_tokens !== undefined
                      ? call.reasoning_tokens
                      : 'Not recorded'}{' '}
                    · effort {call.reasoning_effort ?? 'Not recorded'}
                  </span>
                  {getSentBackIssues(call.tool_metadata).map((msg, issueIndex) => (
                    <span key={issueIndex}>{msg}</span>
                  ))}
                </div>
                <details>
                  <summary className="trace-inspection-summary">View context manifest</summary>
                  {call.context_manifest.sections?.length ? (
                    <div className="trace-inspection-manifest">
                      {call.context_manifest.sections.map((section) => (
                        <div
                          key={section.name}
                          className="trace-inspection-manifest-row"
                          style={manifestRowStyle}
                        >
                          <span>{section.name}</span>
                          <span>
                            {section.status} · {section.estimated_tokens} tokens
                            {section.cacheable ? ' · cacheable' : ''}
                          </span>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="trace-inspection-empty" style={emptyLayoutStyle}>
                      No context sections recorded for this legacy call.
                    </p>
                  )}
                </details>
              </article>
            ))}
          </div>
        ) : (
          <p className="trace-inspection-empty" style={emptyLayoutStyle}>
            No LLM calls recorded.
          </p>
        )}
      </TraceSection>

      <TraceSection title="Widget spec">
        <pre className="trace-inspection-code" style={codeLayoutStyle}>
          {trace.widget_spec === null
            ? 'No widget emitted for this turn.'
            : JSON.stringify(trace.widget_spec, null, 2)}
        </pre>
      </TraceSection>

      <TraceSection title="Feedback">
        <TraceFeedbackPanel feedback={trace.feedback} />
      </TraceSection>
    </div>
  )
}

function TraceFeedbackPanel({ feedback }: { feedback: TraceFeedback }) {
  return (
    <div className="trace-inspection-stack">
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        <FeedbackPill value={feedback.aggregate.positive} label="positive" />
        <FeedbackPill value={feedback.aggregate.negative} label="negative" />
      </div>

      {feedback.entries === null ? (
        <p className="trace-inspection-empty" style={emptyLayoutStyle}>
          Detailed feedback is restricted to workspace admins.
        </p>
      ) : feedback.entries.length === 0 ? (
        <p className="trace-inspection-empty" style={emptyLayoutStyle}>
          No feedback submitted yet.
        </p>
      ) : (
        <div className="trace-inspection-stack">
          {feedback.entries.map((entry, index) => (
            <article key={`${entry.submitted_by}-${index}`} className="trace-inspection-entry">
              <div className="trace-inspection-meta" style={metaRowStyle}>
                <span>{entry.rating === 1 ? 'Thumbs up' : 'Thumbs down'}</span>
                <span>{entry.submitted_at}</span>
              </div>
              <div className="trace-inspection-details" style={detailGridStyle}>
                <span>User: {entry.submitted_by}</span>
                <span>Reason: {formatReasonCode(entry.reason_code)}</span>
                <span>Comment: {entry.comment ?? 'No comment provided.'}</span>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  )
}

function TraceSection({
  children,
  sectionRef,
  title,
}: {
  children: ReactNode
  sectionRef?: React.Ref<HTMLElement | null>
  title: string
}) {
  return (
    <section
      ref={sectionRef as React.LegacyRef<HTMLElement> | undefined}
      className="trace-inspection-section"
    >
      <h3 className="trace-inspection-heading">{title}</h3>
      {children}
    </section>
  )
}

function formatSkill(skillRole: string | null, skillVersion: string | null): string {
  if (skillRole === null && skillVersion === null) {
    return 'No skill tag'
  }
  return `${skillRole ?? 'unknown-skill'}@${skillVersion ?? 'unknown'}`
}

function FeedbackPill({ label, value }: { label: string; value: number }) {
  return (
    <span className={`trace-inspection-feedback trace-inspection-feedback-${label}`}>
      {value} {label}
    </span>
  )
}

function formatReasonCode(reasonCode: string | null): string {
  if (reasonCode === null) {
    return 'No reason provided.'
  }
  return reasonCode.replaceAll('_', ' ')
}

function formatMs(value: number | null | undefined): string {
  return value !== null && value !== undefined ? `${value} ms` : 'Not recorded'
}

function getSentBackIssues(toolMetadata?: Array<Record<string, unknown>>): string[] {
  if (!toolMetadata || !Array.isArray(toolMetadata)) return []
  const result: string[] = []
  for (const item of toolMetadata) {
    if (typeof item !== 'object' || item === null) continue
    const outcome = item.outcome as { status?: unknown; issues?: unknown } | undefined
    if (
      outcome &&
      typeof outcome === 'object' &&
      outcome.status === 'repair_required' &&
      Array.isArray(outcome.issues)
    ) {
      for (const issue of outcome.issues) {
        if (issue && typeof issue === 'object') {
          const code = typeof issue.code === 'string' ? issue.code : null
          const path =
            typeof issue.path === 'string' && issue.path.trim().length > 0 ? issue.path : null
          const label = code
            ? code.replaceAll('_', ' ').replace(/^./, (first: string) => first.toUpperCase())
            : typeof issue.problem === 'string'
              ? issue.problem
              : null
          if (label) {
            result.push(path ? `Sent back: ${path}: ${label}` : `Sent back: ${label}`)
          }
        }
      }
    }
  }
  return result
}

const listLayoutStyle: CSSProperties = {
  margin: 0,
  paddingLeft: 20,
}

const emptyLayoutStyle: CSSProperties = {
  margin: 0,
}

const metaRowStyle: CSSProperties = {
  display: 'flex',
  justifyContent: 'space-between',
  gap: 12,
}

const detailGridStyle: CSSProperties = {
  display: 'grid',
  gap: 6,
}

const manifestRowStyle: CSSProperties = {
  display: 'flex',
  justifyContent: 'space-between',
  gap: 12,
}

const codeLayoutStyle: CSSProperties = {
  margin: 0,
  padding: 12,
  overflowX: 'auto',
}
