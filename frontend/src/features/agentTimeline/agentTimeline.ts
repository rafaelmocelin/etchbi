import type { SSEEvent } from '@/lib/sseClient'

export interface AgentTimelineQuery {
  queryId: string
  sql: string
  purpose: string
  state: 'running' | 'done' | 'failed'
  rowCount?: number
  durationMs?: number
  rows?: Record<string, unknown>[]
  errorCode?: string
  errorMessage?: string
}

export interface AgentTimelineStep {
  id: string
  label: string
  state: 'running' | 'done' | 'failed'
  query?: AgentTimelineQuery
  /** This step is being assembled from provider token deltas and is still open,
   *  so the next delta extends its label instead of starting a new step. Mirrors
   *  the backend's open-block tracking, which closes the block on any complete
   *  entry — keep the two in step. */
  streaming?: boolean
}

export type AgentTimelineEvent = Extract<
  SSEEvent,
  { event: 'thinking_trace_entry' | 'query_started' | 'query_completed' | 'query_failed' }
>

export function reduceAgentTimeline(
  steps: AgentTimelineStep[],
  event: AgentTimelineEvent,
): AgentTimelineStep[] {
  if (event.event === 'thinking_trace_entry') {
    // A delta continues the narration block already streaming. Without this the
    // model's own sentence arrives as one step per token and renders as dozens
    // of mid-word fragments ("Pull" / "ing revenue by region"), with the step
    // count reporting tokens instead of work.
    const lastIndex = steps.length - 1
    const last = lastIndex >= 0 ? steps[lastIndex] : undefined
    if (event.delta && last?.streaming && last.state === 'running') {
      const extended = steps.slice()
      extended[lastIndex] = { ...last, label: `${last.label}${event.text}` }
      return extended
    }

    const settledSteps = steps.map((step) =>
      step.state === 'running' && step.query === undefined
        ? { ...step, state: 'done' as const, streaming: false }
        : step,
    )
    return [
      ...settledSteps,
      {
        id: `work-${settledSteps.length + 1}`,
        label: event.text,
        state: 'running',
        ...(event.delta ? { streaming: true } : {}),
      },
    ]
  }

  if (event.event === 'query_started') {
    const targetIndex = findLastIndex(
      steps,
      (step) => step.state === 'running' && step.query === undefined,
    )
    const query: AgentTimelineQuery = {
      queryId: event.query_id,
      sql: event.sql,
      purpose: event.purpose,
      state: 'running',
    }

    if (targetIndex === -1) {
      return [
        ...steps,
        {
          id: `query-${event.query_id}`,
          label: event.purpose || 'Running a query',
          state: 'running',
          query,
        },
      ]
    }

    // A query closes the narration block it belongs to: text the model streams
    // afterwards is a new thought, not a continuation of the sentence that
    // introduced the query.
    return replaceAt(steps, targetIndex, {
      ...steps[targetIndex],
      query,
      streaming: false,
    })
  }

  const targetIndex = steps.findIndex(
    (step) => step.query?.queryId === event.query_id,
  )
  if (targetIndex === -1) return steps

  const target = steps[targetIndex]
  if (!target.query) return steps

  if (event.event === 'query_completed') {
    return replaceAt(steps, targetIndex, {
      ...target,
      state: 'done',
      query: {
        ...target.query,
        state: 'done',
        rowCount: event.row_count,
        durationMs: event.duration_ms,
        rows: event.result_sample ?? [],
      },
    })
  }

  return replaceAt(steps, targetIndex, {
    ...target,
    state: 'failed',
    query: {
      ...target.query,
      state: 'failed',
      durationMs: event.duration_ms,
      errorCode: event.error_code,
      errorMessage: event.message,
    },
  })
}

export function finishAgentTimeline(steps: AgentTimelineStep[]): AgentTimelineStep[] {
  return steps.map((step) =>
    step.state === 'running'
      ? {
          ...step,
          state: 'done',
          query: step.query ? { ...step.query, state: 'done' } : undefined,
        }
      : step,
  )
}

export function failRunningAgentTimeline(
  steps: AgentTimelineStep[],
  message: string,
): AgentTimelineStep[] {
  const targetIndex = findLastIndex(steps, (step) => step.state === 'running')
  if (targetIndex === -1) return steps

  const target = steps[targetIndex]
  return replaceAt(steps, targetIndex, {
    ...target,
    state: 'failed',
    query: target.query
      ? {
          ...target.query,
          state: 'failed',
          errorMessage: target.query.errorMessage ?? message,
        }
      : undefined,
  })
}

function replaceAt(
  steps: AgentTimelineStep[],
  index: number,
  step: AgentTimelineStep,
): AgentTimelineStep[] {
  const next = [...steps]
  next[index] = step
  return next
}

function findLastIndex<T>(items: T[], predicate: (item: T) => boolean): number {
  for (let index = items.length - 1; index >= 0; index -= 1) {
    if (predicate(items[index])) return index
  }
  return -1
}
