import type {
  ModelCheckArm,
  ModelCheckDetail,
  ModelCheckEstimate,
  ModelCheckState,
  ModelCheckSummary,
} from '@/features/workspace-settings/api'

/** The eight ladder cases, in the order the check runs them. */
export const MODEL_CHECK_CASE_IDS = [
  's2d-by-squad-aug-overall',
  'weekly-revenue-aug-total',
  'top10-sites-aug-revenue',
  'c2d-by-region-ex-brazil',
  'squad-share-of-signups-aug',
  'report-comparison-filtered-squads',
  'report-edit-weekly-and-drop',
  'add-to-report-then-july',
] as const

export const MODEL_CHECK_CASE_COUNT = MODEL_CHECK_CASE_IDS.length

const CASE_TITLES: Record<string, string> = {
  's2d-by-squad-aug-overall': 'August S2D by squad',
  'weekly-revenue-aug-total': 'Weekly revenue, August total',
  'top10-sites-aug-revenue': 'Top 10 sites, August revenue',
  'c2d-by-region-ex-brazil': 'C2D by region, excluding Brazil',
  'squad-share-of-signups-aug': 'August squad share of signups',
  'report-comparison-filtered-squads': 'Report comparison, filtered squads',
  'report-edit-weekly-and-drop': 'Report edit, weekly and drop',
  'add-to-report-then-july': 'Add to report, then July',
}

const CHECK_TYPE_LABELS: Record<string, string> = {
  result_matches_reference: 'Numbers match',
  prose_values_present: 'Key values in the text',
  prose_numbers_in_result: 'Numbers come from the result',
  answered_without_question: 'Answered without asking back',
  views_within_period: 'Right period',
  headline_has_context: 'Headline has context',
}

export const MODEL_CHECK_POLL_INTERVAL_MS = 3000

export const MODEL_CHECK_CAVEAT =
  "Automatic checks don't recompute ratios or counts and can miss wrong interpretations. Read the answers before relying on this model."

export type CheckTone = 'positive' | 'negative' | 'warning' | 'muted'

export function caseTitle(caseId: string): string {
  return CASE_TITLES[caseId] ?? caseId
}

export function checkTypeLabel(checkId: string): string {
  return CHECK_TYPE_LABELS[checkId] ?? checkId
}

/** "3 of 8". */
export function caseProgress(completedCases: number): string {
  return `${completedCases} of ${MODEL_CHECK_CASE_COUNT}`
}

/** Queued and running checks are polled; every other state is final. */
export function shouldPollCheck(state: ModelCheckState | null | undefined): boolean {
  return state === 'queued' || state === 'running'
}

/** Replaces ladder case ids and check type ids in server text with their titles and labels. */
export function humanizeText(text: string): string {
  let result = text
  for (const caseId of MODEL_CHECK_CASE_IDS) {
    result = result.split(caseId).join(caseTitle(caseId))
  }
  for (const checkId of Object.keys(CHECK_TYPE_LABELS)) {
    result = result.split(checkId).join(checkTypeLabel(checkId))
  }
  return result
}

/** "$0.42", "under $0.01", or an em dash when the cost is unknown. */
export function formatCost(costUsd: number | null): string {
  if (costUsd === null) return '—'
  if (costUsd === 0) return '$0.00'
  if (costUsd < 0.01) return 'under $0.01'
  return `$${costUsd.toFixed(2)}`
}

/** "12.3 s", or "2 min 5 s" from a minute up; an em dash when unknown. */
export function formatSeconds(seconds: number | null): string {
  if (seconds === null) return '—'
  if (seconds < 60) return `${seconds.toFixed(1)} s`
  const minutes = Math.floor(seconds / 60)
  const rest = Math.round(seconds % 60)
  return `${minutes} min ${rest} s`
}

/**
 * "Today, 9:05 AM" for a check made on the same local day as `now`, otherwise
 * "Oct 3, 2026, 9:05 AM".
 */
export function formatCheckDate(iso: string, now: Date): string {
  const date = new Date(iso)
  const time = new Intl.DateTimeFormat('en-US', { hour: 'numeric', minute: '2-digit' }).format(date)
  const sameDay =
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate()
  if (sameDay) return `Today, ${time}`
  const day = new Intl.DateTimeFormat('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  }).format(date)
  return `${day}, ${time}`
}

/** Dialog copy for the estimate, shown before the check starts. */
export function confirmCopy(estimate: Pick<ModelCheckEstimate, 'cost_usd' | 'minutes'>): string {
  const minutes = Math.max(1, Math.round(estimate.minutes))
  const unit = minutes === 1 ? 'minute' : 'minutes'
  const costSentence =
    estimate.cost_usd === null
      ? 'Cost unknown for this model.'
      : `Estimated cost ${formatCost(estimate.cost_usd)}, charged by your provider.`
  return `About ${minutes} ${unit}. ${costSentence}`
}

/** The total cost line on a finished check. */
export function totalCostText(totalCost: number | null): string {
  return totalCost === null ? 'Total cost unknown for this model.' : `Total cost ${formatCost(totalCost)}.`
}

export type CheckStateSource = Pick<ModelCheckSummary, 'state' | 'verdict' | 'reason'>

export interface CheckStateView {
  state: ModelCheckState | 'idle'
  headline: string
  tone: CheckTone
  detail: string | null
}

function sentenceCase(text: string): string {
  return text.length === 0 ? text : text[0].toUpperCase() + text.slice(1)
}

/**
 * The headline for the latest check. `null` means no check has been run. While a
 * check is running, `completedCases` says how far it has got.
 */
export function checkStateView(
  check: CheckStateSource | null,
  completedCases = 0,
): CheckStateView {
  if (check === null) {
    return {
      state: 'idle',
      headline: 'Not tested yet',
      tone: 'muted',
      detail: 'Run the check to see whether this model answers the benchmark questions correctly.',
    }
  }
  switch (check.state) {
    case 'queued':
      return {
        state: 'queued',
        headline: 'Queued',
        tone: 'muted',
        detail: 'The check starts when a worker is free.',
      }
    case 'running':
      return {
        state: 'running',
        headline: 'Running',
        tone: 'muted',
        detail: runningDetail(completedCases),
      }
    case 'passed':
      return { state: 'passed', headline: 'Passed model check', tone: 'positive', detail: null }
    case 'failed':
      return {
        state: 'failed',
        headline: check.verdict ? sentenceCase(humanizeText(check.verdict)) : 'Failed model check',
        tone: 'negative',
        detail: check.reason,
      }
    case 'error':
      return {
        state: 'error',
        headline: 'Model check error',
        tone: 'negative',
        detail: check.reason ?? 'The check stopped with an error.',
      }
    case 'cancelled':
      return {
        state: 'cancelled',
        headline: 'Model check cancelled',
        tone: 'muted',
        detail: check.reason,
      }
  }
}

function runningDetail(completedCases: number): string {
  if (completedCases >= MODEL_CHECK_CASE_COUNT) return 'Finishing up.'
  const current = MODEL_CHECK_CASE_IDS[completedCases]
  return `Case ${completedCases + 1} of ${MODEL_CHECK_CASE_COUNT}: ${caseTitle(current)}.`
}

export interface ArmView {
  label: 'EtchBI' | 'Control'
  result: 'Passed' | 'Failed' | 'Error' | 'Not run'
  tone: CheckTone
  failedChecks: string[]
  seconds: string
  cost: string
  answer: string | null
  error: string | null
}

export function armView(arm: ModelCheckArm): ArmView {
  const label: ArmView['label'] = arm.arm === 'etchbi' ? 'EtchBI' : 'Control'
  const base = {
    label,
    failedChecks: arm.failed_checks.map(checkTypeLabel),
    seconds: formatSeconds(arm.seconds),
    cost: formatCost(arm.cost_usd),
    answer: arm.answer_text,
    error: arm.error,
  }
  if (arm.error !== null) return { ...base, result: 'Error', tone: 'negative' }
  if (!arm.completed) return { ...base, result: 'Not run', tone: 'muted' }
  if (arm.failed_checks.length > 0) return { ...base, result: 'Failed', tone: 'negative' }
  return { ...base, result: 'Passed', tone: 'positive' }
}

export type CaseRowStatus = 'passed' | 'flagged' | 'failed' | 'running' | 'pending'

export interface CaseRow {
  id: string
  title: string
  status: CaseRowStatus
  statusLabel: string
  tone: CheckTone
  failure: string | null
  etchbi: ArmView | null
  control: ArmView | null
}

const CASE_STATUS_LABELS: Record<CaseRowStatus, string> = {
  passed: 'Passed',
  // The EtchBI run failed a check but the run went on: the first such run is allowed.
  flagged: 'A check failed',
  failed: 'Failed',
  running: 'Running',
  pending: 'Not run',
}

/**
 * One row per ladder case, in order. Cases the check has not reported yet are
 * `running` for the case in progress while the check runs, otherwise `pending`.
 */
export function caseRows(
  detail: Pick<ModelCheckDetail, 'cases' | 'state'> | null,
): CaseRow[] {
  const reported = detail?.cases ?? []
  return MODEL_CHECK_CASE_IDS.map((caseId, index) => {
    const reportedCase = reported.find((entry) => entry.case === caseId)
    if (reportedCase !== undefined) {
      const failed = reportedCase.failure !== null
      const flagged = !failed && reportedCase.arms.etchbi.failed_checks.length > 0
      const status: CaseRowStatus = failed ? 'failed' : flagged ? 'flagged' : 'passed'
      return {
        id: caseId,
        title: caseTitle(caseId),
        status,
        statusLabel: CASE_STATUS_LABELS[status],
        tone: failed ? 'negative' : flagged ? 'warning' : 'positive',
        failure: reportedCase.failure ? humanizeText(reportedCase.failure) : null,
        etchbi: armView(reportedCase.arms.etchbi),
        control: armView(reportedCase.arms.control),
      }
    }
    const status: CaseRowStatus =
      detail?.state === 'running' && index === reported.length ? 'running' : 'pending'
    return {
      id: caseId,
      title: caseTitle(caseId),
      status,
      statusLabel: CASE_STATUS_LABELS[status],
      tone: 'muted',
      failure: null,
      etchbi: null,
      control: null,
    }
  })
}

/** Earlier checks: the list is newest first, so the latest one is excluded. */
export function earlierChecks<T>(checks: readonly T[]): T[] {
  return checks.slice(1)
}

export interface HistoryRow {
  id: string
  date: string
  model: string
  verdict: string
  cost: string
  earlierModel: boolean
}

export function historyRows(checks: readonly ModelCheckSummary[], now: Date): HistoryRow[] {
  return checks.map((check) => ({
    id: check.id,
    date: formatCheckDate(check.created_at, now),
    model: check.model_id,
    verdict: checkStateView(check).headline,
    cost: formatCost(check.total_cost),
    earlierModel: !check.is_current_config,
  }))
}
