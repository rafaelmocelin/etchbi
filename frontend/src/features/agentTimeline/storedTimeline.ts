import type { AgentTimelineQuery, AgentTimelineStep } from './agentTimeline'

type StoredRecord = Record<string, unknown>

export interface StoredQueryView {
  query_id: string
  sql: string
  purpose: string
  rowCount: number
  durationMs: number
  rows: StoredRecord[]
  errorCode?: string
  errorMessage?: string
  /** The query the Answer stands behind; only stored turns carry the mark. */
  designated?: boolean
}

export function storedQueryViews(
  idPrefix: string,
  runs: readonly unknown[],
): StoredQueryView[] {
  return runs.map((value, index) => {
    const run = isStoredRecord(value) ? value : {}
    const sample = Array.isArray(run.result_sample) ? run.result_sample : []
    return {
      query_id: stringValue(run.query_id) || `${idPrefix}-query-${index}`,
      sql: stringValue(run.sql),
      purpose: stringValue(run.purpose),
      rowCount: numberValue(run.row_count) ?? 0,
      durationMs: numberValue(run.duration_ms) ?? 0,
      rows: sample.filter(isStoredRecord),
      errorCode: optionalString(run.error_code),
      errorMessage:
        optionalString(run.error) ??
        optionalString(run.error_message) ??
        optionalString(run.message),
      designated: run.designated === true ? true : undefined,
    }
  })
}

export function storedPublicTimeline(
  idPrefix: string,
  traces: readonly unknown[],
  runs: readonly unknown[],
): AgentTimelineStep[] {
  const queryViews = storedQueryViews(idPrefix, runs)
  const sequenced = [
    ...traces.flatMap((value, index) => {
      const trace = isStoredRecord(value) ? value : {}
      const text = optionalString(trace.text)
      const sequence = numberValue(trace.timeline_seq)
      return text && sequence !== undefined
        ? [{ kind: 'trace' as const, sequence, index, text }]
        : []
    }),
    ...runs.flatMap((value, index) => {
      const run = isStoredRecord(value) ? value : {}
      const sequence = numberValue(run.timeline_seq)
      return sequence !== undefined
        ? [{ kind: 'query' as const, sequence, index, run }]
        : []
    }),
  ].sort((left, right) => left.sequence - right.sequence)

  const steps: AgentTimelineStep[] = []
  const traceStepIndexBySequence = new Map<number, number>()

  for (const record of sequenced) {
    if (record.kind === 'trace') {
      traceStepIndexBySequence.set(record.sequence, steps.length)
      steps.push({
        id: `${idPrefix}-narration-${record.sequence}`,
        label: record.text,
        state: 'done',
      })
      continue
    }

    const query = timelineQuery(queryViews[record.index], record.run)
    const traceSequence = nullableNumberValue(record.run.trace_timeline_seq)
    const traceStepIndex =
      traceSequence !== undefined && traceSequence !== null && traceSequence < record.sequence
        ? traceStepIndexBySequence.get(traceSequence)
        : undefined
    const traceStep = traceStepIndex !== undefined ? steps[traceStepIndex] : undefined

    if (traceStep && traceStep.query === undefined && traceStepIndex !== undefined) {
      steps[traceStepIndex] = { ...traceStep, state: query.state, query }
    } else {
      steps.push({
        id: `${idPrefix}-query-work-${record.sequence}`,
        label: query.purpose || 'Ran a query',
        state: query.state,
        query,
      })
    }
  }

  // Records without sequence metadata have no trustworthy cross-array order.
  // Keep them standalone rather than inventing a trace/query association.
  traces.forEach((value, index) => {
    const trace = isStoredRecord(value) ? value : {}
    if (numberValue(trace.timeline_seq) !== undefined) return
    const text = optionalString(trace.text)
    if (!text) return
    steps.push({
      id: `${idPrefix}-legacy-narration-${index}`,
      label: text,
      state: 'done',
    })
  })
  runs.forEach((value, index) => {
    const run = isStoredRecord(value) ? value : {}
    if (numberValue(run.timeline_seq) !== undefined) return
    const query = timelineQuery(queryViews[index])
    steps.push({
      id: `${idPrefix}-legacy-query-work-${index}`,
      label: query.purpose || 'Ran a query',
      state: query.state,
      query,
    })
  })

  return steps
}

function timelineQuery(
  view: StoredQueryView,
  rawRun?: StoredRecord,
): AgentTimelineQuery {
  const failed = Boolean(view.errorMessage || view.errorCode)
  const isRunningOrUnfinished = rawRun !== undefined && rawRun.row_count === undefined
  return {
    queryId: view.query_id,
    sql: view.sql,
    purpose: view.purpose,
    state: failed ? 'failed' : 'done',
    rowCount: isRunningOrUnfinished ? undefined : view.rowCount,
    durationMs: view.durationMs,
    rows: view.rows,
    errorCode: view.errorCode,
    errorMessage: view.errorMessage,
  }
}

function isStoredRecord(value: unknown): value is StoredRecord {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function stringValue(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function optionalString(value: unknown): string | undefined {
  return typeof value === 'string' && value.length > 0 ? value : undefined
}

function numberValue(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) ? value : undefined
}

function nullableNumberValue(value: unknown): number | null | undefined {
  return value === null ? null : numberValue(value)
}
