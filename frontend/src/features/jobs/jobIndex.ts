/**
 * Jobs index — the pure derivation layer behind the redesigned Jobs page.
 *
 * Search matching, filter predicates, sort comparators, the incident
 * detector (same-`error_fingerprint` failures collapsed into one cause),
 * group assembly (incident / kind / status / none, with scheduler sweeps
 * always folded into one closed group), the status vocabulary (label /
 * pill-vs-dot presentation / slow escalation), and the header summaries all
 * live here as I/O-free functions so they can be unit-tested directly.
 * `JobsPage` owns only view state + wiring.
 *
 * Ported from the behaviour prototyped in the Jobs redesign comp (`jobs-
 * redesign.html` §02) — the DOM strings there are throwaway, the logic
 * (`matches`, `passFilter`, `sortFn`, `groupsOf`, `statusCell`, `ago`,
 * `dur`) is what this module re-implements against the real `JobRecord`
 * contract, with `now` threaded through explicitly instead of read from the
 * clock, so every derivation is deterministic and testable.
 */

import type { CapabilityString } from '@/lib/capabilities'
import { isRoutePatternAllowed, routePath } from '@/lib/routePolicy'
import type { JobRecord, JobStatus, JobSubject, JobSubjectType, QueueSnapshot } from './api'

// ── vocabulary ──────────────────────────────────────────────────────────────

export type JobGrouping = 'incident' | 'kind' | 'status' | 'none'
export type JobFilterKey = 'all' | 'attention' | 'running' | 'sweeps'
export type JobSortKey = 'name' | 'attempts' | 'duration' | 'queued' | 'status'

/** Cycle order for the grouping select. `incident` is the default. */
export const JOB_GROUPINGS: readonly JobGrouping[] = [
  'incident',
  'kind',
  'status',
  'none',
] as const

export const JOB_FILTERS: readonly JobFilterKey[] = [
  'all',
  'attention',
  'running',
  'sweeps',
] as const

export function isJobGrouping(value: unknown): value is JobGrouping {
  return (
    value === 'incident' || value === 'kind' || value === 'status' || value === 'none'
  )
}

export function isJobSortKey(value: unknown): value is JobSortKey {
  return (
    value === 'name' ||
    value === 'attempts' ||
    value === 'duration' ||
    value === 'queued' ||
    value === 'status'
  )
}

// ── small shared helpers ────────────────────────────────────────────────────

function plural(count: number, singular: string, pluralForm?: string): string {
  return `${count} ${count === 1 ? singular : (pluralForm ?? `${singular}s`)}`
}

function capitalize(word: string): string {
  return word.length === 0 ? word : `${word[0].toUpperCase()}${word.slice(1)}`
}

function parseMs(iso: string | null): number | null {
  if (!iso) return null
  const parsed = Date.parse(iso)
  return Number.isNaN(parsed) ? null : parsed
}

// ── identity ────────────────────────────────────────────────────────────────

const KNOWN_KIND_LABELS: Record<string, string> = {
  refresh_pin: 'Refresh pin',
  refresh_published_report: 'Refresh published Report',
  detect_drift: 'Detect drift',
  refresh_latest_data_date: 'Refresh latest data date',
  build_dashboard_tile: 'Build dashboard tile',
  profile_dataset: 'Profile dataset',
  purge_soft_deletes: 'Purge soft deletes',
  schedule_pin_refreshes: 'Schedule pin refreshes',
  schedule_report_refreshes: 'Schedule Report refreshes',
  schedule_drift_detection: 'Schedule drift detection',
  schedule_latest_data_refreshes: 'Schedule latest-data refreshes',
}

/**
 * `'refresh_pin' -> 'Refresh pin'`. Known kinds get house copy (the queue's
 * `-refreshes`/`-data`-style compounds don't humanise mechanically); any
 * kind not in the table falls back to a generic "first word capitalised,
 * underscores to spaces" split so a new job kind never renders as a raw
 * `snake_case` string.
 */
export function jobKindLabel(kind: string): string {
  const known = KNOWN_KIND_LABELS[kind]
  if (known) return known

  const words = kind.split('_').filter(Boolean)
  if (words.length === 0) return kind
  return words.map((word, index) => (index === 0 ? capitalize(word) : word)).join(' ')
}

/**
 * A job needs a human only in the two states where the queue itself cannot
 * finish the work: the failure needs intervention (`failed`), or it crashed
 * and is backing off (`retrying`). `in_progress`/`pending` are the queue
 * working as designed, and `complete`/`cancelled` are terminal-but-fine.
 */
export function needsAttention(job: JobRecord): boolean {
  return job.status === 'failed' || job.status === 'retrying'
}

/** Scheduler bookkeeping (`schedule_*`, `purge_soft_deletes`) — always folds into one closed group, never an incident. */
export function isSweep(job: JobRecord): boolean {
  return job.is_sweep
}

/** The queue accepts changes only for workspace jobs in these states. */
export function jobAction(job: JobRecord): 'retry' | 'cancel' | null {
  if (isSweep(job)) return null
  if (job.status === 'pending' || job.status === 'retrying') return 'cancel'
  if (job.status === 'failed' || job.status === 'cancelled') return 'retry'
  return null
}

// ── search ──────────────────────────────────────────────────────────────────

export function normalizeQuery(query: string): string {
  return query.trim().toLowerCase()
}

/** Matches the raw + humanised job kind, the resolved subject label, and the full error text. */
export function matchesSearch(job: JobRecord, query: string): boolean {
  const needle = normalizeQuery(query)
  if (!needle) return true

  const haystack = [
    job.job_type,
    jobKindLabel(job.job_type),
    job.subject?.label ?? '',
    job.error ?? '',
  ]
    .join(' ')
    .toLowerCase()
  return haystack.includes(needle)
}

export interface HighlightSegment {
  text: string
  match: boolean
}

/** Splits `text` into alternating plain / matched segments for `.mark` shading — every occurrence, not just the first. */
export function highlightSegments(text: string, query: string): HighlightSegment[] {
  const needle = normalizeQuery(query)
  if (!needle) return [{ text, match: false }]

  const haystack = text.toLowerCase()
  const segments: HighlightSegment[] = []
  let cursor = 0

  for (;;) {
    const at = haystack.indexOf(needle, cursor)
    if (at < 0) break
    if (at > cursor) segments.push({ text: text.slice(cursor, at), match: false })
    segments.push({ text: text.slice(at, at + needle.length), match: true })
    cursor = at + needle.length
  }

  if (cursor < text.length) {
    segments.push({ text: text.slice(cursor), match: false })
  }
  return segments.length > 0 ? segments : [{ text, match: false }]
}

// ── filters ─────────────────────────────────────────────────────────────────

/**
 * `attention` and `sweeps` are mutually exclusive by construction: a sweep
 * must never count toward "needs a human" even in the pathological case
 * where one is somehow left `failed` — the scheduler group is where sweeps
 * live, always.
 */
export function passesFilter(job: JobRecord, filter: JobFilterKey): boolean {
  switch (filter) {
    case 'attention':
      return needsAttention(job) && !isSweep(job)
    case 'running':
      return job.status === 'in_progress'
    case 'sweeps':
      return isSweep(job)
    default:
      return true
  }
}

export type JobFilterCounts = Record<JobFilterKey, number>

/** Segment counts are computed against the *search-matched* set, mirroring `filterCounts` in `connectionIndex`. */
export function filterCounts(jobs: readonly JobRecord[]): JobFilterCounts {
  const counts: JobFilterCounts = { all: 0, attention: 0, running: 0, sweeps: 0 }
  for (const filter of JOB_FILTERS) {
    counts[filter] = jobs.filter((job) => passesFilter(job, filter)).length
  }
  return counts
}

// ── time & duration ─────────────────────────────────────────────────────────

/**
 * Elapsed seconds for a job: `completed_at - started_at` once it has
 * finished (falling back to `created_at` if it was never explicitly
 * started), `now - started_at` while it is still `in_progress`, and `null`
 * for anything that has never run — a duration of zero would claim work
 * happened when none has.
 */
export function durationSeconds(job: JobRecord, now: number): number | null {
  const startMs = parseMs(job.started_at) ?? parseMs(job.created_at)
  if (startMs === null) return null

  if (job.completed_at) {
    const endMs = parseMs(job.completed_at)
    if (endMs === null) return null
    return Math.max(0, Math.round((endMs - startMs) / 1000))
  }

  if (job.status === 'in_progress') {
    return Math.max(0, Math.round((now - startMs) / 1000))
  }

  return null
}

/** `'32 s'` below a minute, `'3 m 34 s'` at or above it, `'—'` for no duration. */
export function formatDuration(seconds: number | null): string {
  if (seconds === null) return '—'
  if (seconds < 60) return `${seconds} s`
  const minutes = Math.floor(seconds / 60)
  const remainder = seconds % 60
  return `${minutes} m ${remainder} s`
}

/** `'just now'` · `'4 min ago'` · `'2 hr ago'` · `'3 d ago'`, `'—'` for no timestamp. */
export function formatRelative(iso: string | null, now: number): string {
  const parsed = parseMs(iso)
  if (parsed === null) return '—'

  const minutes = Math.floor((now - parsed) / 60_000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes} min ago`
  if (minutes < 1_440) return `${Math.round(minutes / 60)} hr ago`
  return `${Math.round(minutes / 1_440)} d ago`
}

/**
 * `'in 2 m'` for a future `run_after`, `'in 40 s'` under a minute out,
 * `'any moment now'` for a missing or already-past timestamp. Note that
 * `statusPresentation` only calls this when `run_after` is a genuine future
 * time — a null or elapsed `run_after` falls back to the attempt count
 * there instead of reading "any moment now" forever.
 */
export function formatCountdown(iso: string | null, now: number): string {
  const parsed = parseMs(iso)
  if (parsed === null) return 'any moment now'

  const ms = parsed - now
  if (ms <= 0) return 'any moment now'
  if (ms < 60_000) return `in ${Math.max(1, Math.round(ms / 1000))} s`
  return `in ${Math.round(ms / 60_000)} m`
}

/** Full local timestamp, for a `title=` attribute — never shown in the list itself. */
export function formatAbsolute(iso: string | null): string {
  const parsed = parseMs(iso)
  if (parsed === null) return '—'
  return new Date(parsed).toLocaleString()
}

// ── status vocabulary ───────────────────────────────────────────────────────

export type JobStatusTone =
  | 'failed'
  | 'retrying'
  | 'running'
  | 'slow'
  | 'queued'
  | 'done'
  | 'cancelled'

export interface JobStatusPresentation {
  tone: JobStatusTone
  /** true -> render as a bordered pill; false -> a quiet dot + text. */
  pill: boolean
  label: string
}

/** A running job escalates to the "Slow" pill past this multiple of its kind's median duration. */
const SLOW_MULTIPLIER = 3

function retryLabel(job: JobRecord, now: number): string {
  const runAfterMs = parseMs(job.run_after)
  if (runAfterMs !== null && runAfterMs > now) {
    return formatCountdown(job.run_after, now)
  }
  // `run_after` missing or already elapsed reads identically to `pending`
  // from a timestamp alone, so fall back to the one fact that still
  // distinguishes it: how many attempts are left.
  return `${job.attempt}/${job.max_attempts}`
}

/**
 * Answers "does this need me?" rather than printing the raw queue state.
 * `failed`/`retrying`/`cancelled` are pills (something happened that a
 * human should see); `in_progress`/`pending`/`complete` are a quiet dot —
 * the common cases don't shout.
 *
 * `medianDurationSeconds` is the optional baseline (seconds) for the "Slow"
 * escalation — the median duration of *completed* jobs of the same kind,
 * from `medianDurationForKind`. Omit it (or pass `null`) to skip the
 * escalation entirely, which is also the correct behaviour when there is no
 * completed history yet for that kind.
 */
export function statusPresentation(
  job: JobRecord,
  now: number,
  medianDurationSeconds?: number | null,
): JobStatusPresentation {
  switch (job.status) {
    case 'failed':
      return {
        tone: 'failed',
        pill: true,
        label:
          job.attempt < job.max_attempts
            ? 'Failed'
            : `Gave up · ${job.attempt}/${job.max_attempts}`,
      }
    case 'retrying':
      return { tone: 'retrying', pill: true, label: `Retrying · ${retryLabel(job, now)}` }
    case 'in_progress': {
      const elapsed = durationSeconds(job, now)
      const isSlow =
        elapsed !== null &&
        medianDurationSeconds != null &&
        medianDurationSeconds > 0 &&
        elapsed > medianDurationSeconds * SLOW_MULTIPLIER
      if (isSlow) {
        return { tone: 'slow', pill: true, label: `Slow · ${formatDuration(elapsed)}` }
      }
      return { tone: 'running', pill: false, label: `Running ${formatDuration(elapsed)}` }
    }
    case 'cancelled':
      return { tone: 'cancelled', pill: true, label: 'Cancelled' }
    case 'pending':
      return { tone: 'queued', pill: false, label: 'Queued' }
    default:
      // 'complete' — 168 successes must stay silent: no pill, no drama.
      return { tone: 'done', pill: false, label: 'Done' }
  }
}

function medianOf(values: number[]): number | null {
  if (values.length === 0) return null
  const sorted = [...values].sort((a, b) => a - b)
  const mid = Math.floor(sorted.length / 2)
  return sorted.length % 2 === 0 ? (sorted[mid - 1] + sorted[mid]) / 2 : sorted[mid]
}

/**
 * The baseline `statusPresentation` escalates a running job against — the
 * median duration (seconds) of `complete` jobs sharing `kind`. `null` when
 * there is no completed history yet, which is the explicit "no baseline"
 * case the slow escalation must skip rather than guess at.
 */
export function medianDurationForKind(
  jobs: readonly JobRecord[],
  kind: string,
  now: number,
): number | null {
  const durations = jobs
    .filter((job) => job.job_type === kind && job.status === 'complete')
    .map((job) => durationSeconds(job, now))
    .filter((value): value is number => value !== null)
  return medianOf(durations)
}

// ── sorting ─────────────────────────────────────────────────────────────────

const SEVERITY_RANK: Record<JobStatus, number> = {
  failed: 0,
  retrying: 1,
  in_progress: 2,
  pending: 3,
  complete: 4,
  cancelled: 5,
}

function nameKey(job: JobRecord): string {
  return `${jobKindLabel(job.job_type)} ${job.subject?.label ?? ''}`.trim()
}

function attemptRatio(job: JobRecord): number {
  return job.max_attempts > 0 ? job.attempt / job.max_attempts : 0
}

export function sortJobs(
  jobs: readonly JobRecord[],
  sort: JobSortKey,
  now: number,
): JobRecord[] {
  const byName = (a: JobRecord, b: JobRecord) => nameKey(a).localeCompare(nameKey(b))

  return [...jobs].sort((a, b) => {
    switch (sort) {
      case 'attempts':
        return attemptRatio(b) - attemptRatio(a) || byName(a, b)
      case 'duration':
        return (
          (durationSeconds(b, now) ?? -1) - (durationSeconds(a, now) ?? -1) || byName(a, b)
        )
      case 'status':
        return SEVERITY_RANK[a.status] - SEVERITY_RANK[b.status] || byName(a, b)
      case 'name':
        return byName(a, b)
      default: {
        // 'queued' (default) — newest created first.
        const left = parseMs(a.created_at) ?? Number.NEGATIVE_INFINITY
        const right = parseMs(b.created_at) ?? Number.NEGATIVE_INFINITY
        return right - left || byName(a, b)
      }
    }
  })
}

// ── incidents ────────────────────────────────────────────────────────────────

const ERROR_FAMILY_TITLES: ReadonlyArray<{ pattern: RegExp; title: string }> = [
  { pattern: /connection/i, title: 'A database connection is unreachable' },
  { pattern: /timeout|timed[ _]?out|querycancel/i, title: 'A query timed out' },
  { pattern: /password|auth/i, title: 'A database credential is being rejected' },
  {
    pattern: /privilege|permission|denied/i,
    title: 'The database role is missing a required permission',
  },
  { pattern: /widgetspec/i, title: "A tile's widget definition is invalid" },
  {
    pattern: /syntax|undefinedcolumn|undefinedtable|\bsql\b/i,
    title: 'The generated SQL failed to run',
  },
]

function cleanedFirstLine(error: string | null): string {
  if (!error) return 'An unknown error is affecting multiple jobs'
  const firstLine = error.split('\n')[0]?.trim() ?? ''
  if (!firstLine) return 'An unknown error is affecting multiple jobs'
  // Strip a leading `package.module.ExceptionName: ` prefix so the title
  // reads as prose, not a stack trace.
  return firstLine.replace(/^[\w.]+(?:Error|Exception):\s*/i, '') || firstLine
}

/** Known `error_code` families get human phrasing; anything else falls back to a cleaned first line of the error. */
function incidentTitle(representative: JobRecord): string {
  const haystack = `${representative.error_code ?? ''} ${representative.error ?? ''}`
  const family = ERROR_FAMILY_TITLES.find(({ pattern }) => pattern.test(haystack))
  return family ? family.title : cleanedFirstLine(representative.error)
}

const SUBJECT_TYPE_LABEL: Record<JobSubjectType, string> = {
  pin: 'pin',
  dataset: 'dataset',
  dashboard: 'dashboard',
}

/** `'5 pins and 3 datasets are stale'` — counts distinct subject types among the incident's jobs. */
function subjectSummary(jobs: readonly JobRecord[]): string {
  const counts = new Map<JobSubjectType, number>()
  for (const job of jobs) {
    if (!job.subject) continue
    counts.set(job.subject.type, (counts.get(job.subject.type) ?? 0) + 1)
  }

  const entries = [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
  if (entries.length === 0) {
    return `${plural(jobs.length, 'job')} ${jobs.length === 1 ? 'needs' : 'need'} attention`
  }

  const totalSubjects = entries.reduce((sum, [, count]) => sum + count, 0)
  const parts = entries.map(([type, count]) => plural(count, SUBJECT_TYPE_LABEL[type]))
  return `${parts.join(' and ')} ${totalSubjects === 1 ? 'is' : 'are'} stale`
}

function mostRecentCreatedAt(jobs: readonly JobRecord[]): number {
  return jobs.reduce((latest, job) => {
    const parsed = parseMs(job.created_at)
    return parsed === null ? latest : Math.max(latest, parsed)
  }, Number.NEGATIVE_INFINITY)
}

export interface JobIncident {
  /** The error fingerprint every job in the incident shares. */
  key: string
  /** Human phrasing, e.g. `'A database connection is unreachable'`. */
  title: string
  code: string | null
  /** The representative full error text (from the first job in the incident). */
  error: string
  jobs: JobRecord[]
  /** Earliest `created_at` among the incident's jobs. */
  since: string | null
  /** `'5 pins and 3 datasets are stale'`. */
  subjectSummary: string
}

/** Snapshot the eligible visible jobs when the user opens confirmation. */
export function retryBatch(incident: JobIncident | null | undefined): JobIncident | null {
  if (!incident) return null
  const jobs = incident.jobs.filter((job) => jobAction(job) === 'retry')
  if (jobs.length < 2) return null
  return { ...incident, jobs, subjectSummary: subjectSummary(jobs) }
}

/**
 * Groups jobs that need attention by cause (`error_fingerprint`), not by
 * kind. A fingerprint shared by 2+ jobs is an incident; a lone failure
 * stays out of this list entirely (it is still `needsAttention`, it just
 * isn't a *pattern* yet) — collapsing a single failure into its own
 * "incident of one" would just relabel the ordinary case. Sweeps are never
 * eligible. Ordered by size (the incident affecting the most jobs first),
 * then by how recently its jobs were created.
 */
export function detectIncidents(jobs: readonly JobRecord[]): JobIncident[] {
  const buckets = new Map<string, JobRecord[]>()
  for (const job of jobs) {
    if (isSweep(job) || !needsAttention(job) || !job.error_fingerprint) continue
    const bucket = buckets.get(job.error_fingerprint)
    if (bucket) bucket.push(job)
    else buckets.set(job.error_fingerprint, [job])
  }

  const incidents: JobIncident[] = []
  for (const [fingerprint, incidentJobs] of buckets) {
    if (incidentJobs.length < 2) continue
    const representative = incidentJobs[0]
    const sinceMs = incidentJobs.reduce<number | null>((earliest, job) => {
      const parsed = parseMs(job.created_at)
      if (parsed === null) return earliest
      return earliest === null ? parsed : Math.min(earliest, parsed)
    }, null)

    incidents.push({
      key: fingerprint,
      title: incidentTitle(representative),
      code: representative.error_code,
      error: representative.error ?? '',
      jobs: incidentJobs,
      since: sinceMs === null ? null : new Date(sinceMs).toISOString(),
      subjectSummary: subjectSummary(incidentJobs),
    })
  }

  return incidents.sort(
    (a, b) => b.jobs.length - a.jobs.length || mostRecentCreatedAt(b.jobs) - mostRecentCreatedAt(a.jobs),
  )
}

// ── grouping ────────────────────────────────────────────────────────────────

export interface JobGroup {
  key: string
  /** `null` for the single implicit group under `Group: none`. */
  label: string | null
  meta: string
  tone: 'default' | 'attention'
  tag: string | null
  jobs: JobRecord[]
  /** Set only for a group produced by `grouping: 'incident'` around an actual incident. */
  incident: JobIncident | null
  /** Sweeps start closed — 168 identical scheduler runs shouldn't push the jobs that matter off-screen. */
  defaultClosed: boolean
}

function sweepsGroup(sweeps: readonly JobRecord[], now: number): JobGroup | null {
  if (sweeps.length === 0) return null

  const completeCount = sweeps.filter((job) => job.status === 'complete').length
  const completeWord =
    completeCount === sweeps.length ? 'all complete' : `${completeCount} complete`
  const median = medianOf(
    sweeps
      .map((job) => durationSeconds(job, now))
      .filter((value): value is number => value !== null),
  )

  return {
    key: 'sweeps',
    label: 'Scheduler sweeps',
    meta: `${plural(sweeps.length, 'run')} · ${completeWord} · median ${formatDuration(median)}`,
    tone: 'default',
    tag: null,
    jobs: [...sweeps],
    incident: null,
    defaultClosed: true,
  }
}

function kindMeta(jobs: readonly JobRecord[]): string {
  const attentionCount = jobs.filter(needsAttention).length
  const base = plural(jobs.length, 'job')
  if (attentionCount === 0) return base
  return `${base} · ${attentionCount} ${attentionCount === 1 ? 'needs' : 'need'} attention`
}

const STATUS_TIERS: ReadonlyArray<{ status: JobStatus; label: string }> = [
  { status: 'failed', label: 'Failed · needs attention' },
  { status: 'retrying', label: 'Retrying by itself' },
  { status: 'in_progress', label: 'Running now' },
  { status: 'pending', label: 'Queued' },
  { status: 'complete', label: 'Completed' },
  { status: 'cancelled', label: 'Cancelled' },
]

function simpleGroup(
  key: string,
  label: string,
  jobs: JobRecord[],
  tone: JobGroup['tone'],
): JobGroup {
  return { key, label, meta: plural(jobs.length, 'job'), tone, tag: null, jobs, incident: null, defaultClosed: false }
}

/**
 * Assembles the grouped list for one grouping mode. Scheduler sweeps are
 * pulled out first and folded into one closed group regardless of mode
 * (except `'none'`, where nothing is grouped at all, sweeps included) — see
 * the design comp §02 note 05.
 */
export function groupJobs(
  jobs: readonly JobRecord[],
  grouping: JobGrouping,
  incidents: readonly JobIncident[],
  now: number,
): JobGroup[] {
  const sweeps = jobs.filter(isSweep)
  const rest = jobs.filter((job) => !isSweep(job))

  if (grouping === 'none') {
    const combined = [...rest, ...sweeps]
    return [
      {
        key: 'all',
        label: null,
        meta: plural(combined.length, 'job'),
        tone: rest.some(needsAttention) ? 'attention' : 'default',
        tag: null,
        jobs: combined,
        incident: null,
        defaultClosed: false,
      },
    ]
  }

  const sweepGroup = sweepsGroup(sweeps, now)

  if (grouping === 'kind') {
    const byKind = new Map<string, JobRecord[]>()
    for (const job of rest) {
      const bucket = byKind.get(job.job_type)
      if (bucket) bucket.push(job)
      else byKind.set(job.job_type, [job])
    }
    const groups: JobGroup[] = [...byKind.entries()].map(([kind, kindJobs]) => ({
      key: `kind:${kind}`,
      label: jobKindLabel(kind),
      meta: kindMeta(kindJobs),
      tone: kindJobs.some(needsAttention) ? 'attention' : 'default',
      tag: null,
      jobs: kindJobs,
      incident: null,
      defaultClosed: false,
    }))
    if (sweepGroup) groups.push(sweepGroup)
    return groups
  }

  if (grouping === 'status') {
    const groups: JobGroup[] = []
    for (const tier of STATUS_TIERS) {
      const tierJobs = rest.filter((job) => job.status === tier.status)
      if (tierJobs.length === 0) continue
      groups.push(
        simpleGroup(
          `status:${tier.status}`,
          tier.label,
          tierJobs,
          tier.status === 'failed' || tier.status === 'retrying' ? 'attention' : 'default',
        ),
      )
    }
    if (sweepGroup) groups.push(sweepGroup)
    return groups
  }

  // grouping === 'incident' (default)
  const inIncident = new Set(incidents.flatMap((incident) => incident.jobs.map((job) => job.id)))
  const groups: JobGroup[] = incidents.map((incident) => ({
    key: `incident:${incident.key}`,
    label: incident.title,
    meta: `${plural(incident.jobs.length, 'job')} · since ${formatRelative(incident.since, now)} · ${incident.subjectSummary}`,
    tone: 'attention',
    tag: 'Incident',
    jobs: incident.jobs,
    incident,
    defaultClosed: false,
  }))

  const remainder = rest.filter((job) => !inIncident.has(job.id))
  // A lone failure (unique fingerprint, so `detectIncidents` didn't collapse
  // it) still needs to render somewhere — it lands here, not silently
  // dropped, and still reads as attention rather than blending into "done".
  const remainderTiers: ReadonlyArray<{
    key: string
    label: string
    predicate: (job: JobRecord) => boolean
    tone: JobGroup['tone']
  }> = [
    { key: 'needs-attention', label: 'Needs attention', predicate: needsAttention, tone: 'attention' },
    {
      key: 'running',
      label: 'Running now',
      predicate: (job) => job.status === 'in_progress',
      tone: 'default',
    },
    { key: 'queued', label: 'Queued', predicate: (job) => job.status === 'pending', tone: 'default' },
    { key: 'done', label: 'Completed', predicate: (job) => job.status === 'complete', tone: 'default' },
    {
      key: 'cancelled',
      label: 'Cancelled',
      predicate: (job) => job.status === 'cancelled',
      tone: 'default',
    },
  ]
  for (const tier of remainderTiers) {
    const tierJobs = remainder.filter(tier.predicate)
    if (tierJobs.length > 0) groups.push(simpleGroup(tier.key, tier.label, tierJobs, tier.tone))
  }

  if (sweepGroup) groups.push(sweepGroup)
  return groups
}

// ── the whole derivation ────────────────────────────────────────────────────

export interface JobIndexState {
  query: string
  filter: JobFilterKey
  grouping: JobGrouping
  sort: JobSortKey
  now: number
}

export interface JobIndexResult {
  /** Everything that survived search + filter, in sort order. */
  visible: JobRecord[]
  groups: JobGroup[]
  incidents: JobIncident[]
  counts: JobFilterCounts
  total: number
}

export function buildJobIndex(
  jobs: readonly JobRecord[],
  state: JobIndexState,
): JobIndexResult {
  const matched = jobs.filter((job) => matchesSearch(job, state.query))
  const filtered = matched.filter((job) => passesFilter(job, state.filter))
  const visible = sortJobs(filtered, state.sort, state.now)
  const incidents = detectIncidents(visible)
  const groups = groupJobs(visible, state.grouping, incidents, state.now)

  return {
    visible,
    groups,
    incidents,
    counts: filterCounts(matched),
    total: jobs.length,
  }
}

// ── header summaries ─────────────────────────────────────────────────────────

const WORKER_LIVENESS_WINDOW_MS = 60_000

function silenceLabel(seconds: number): string {
  if (seconds < 60) return `${seconds} s`
  return `${Math.round(seconds / 60)} min`
}

function heartbeatAgeLabel(iso: string, now: number): string {
  const parsed = parseMs(iso)
  if (parsed === null) return 'unknown'
  const seconds = Math.max(0, Math.round((now - parsed) / 1000))
  if (seconds < 60) return `${seconds} s ago`
  return formatRelative(iso, now)
}

/**
 * Whether the worker is actually alive right now, derived independently of
 * the server-computed `worker_online` flag: a heartbeat older than the
 * liveness window reads as dead even if the snapshot itself said otherwise,
 * because `now` may have moved on since the snapshot was fetched.
 */
export function workerHealth(
  queue: QueueSnapshot | null,
  now: number,
): { online: boolean; label: string; tone: 'ok' | 'dead' } {
  if (!queue || !queue.last_heartbeat_at) {
    return { online: false, label: 'Worker has never checked in', tone: 'dead' }
  }

  const lastSeenMs = parseMs(queue.last_heartbeat_at)
  const silentForMs = lastSeenMs === null ? Number.POSITIVE_INFINITY : now - lastSeenMs
  const online = queue.worker_online && silentForMs <= WORKER_LIVENESS_WINDOW_MS

  if (!online) {
    return {
      online: false,
      label: `Worker silent ${silenceLabel(Math.max(0, Math.round(silentForMs / 1000)))}`,
      tone: 'dead',
    }
  }

  return { online: true, label: `Worker ${heartbeatAgeLabel(queue.last_heartbeat_at, now)}`, tone: 'ok' }
}

/** `'14 need attention in 3 incidents · 4 running'`, degrading to an all-clear when nothing is broken. */
export function headlineSummary(
  jobs: readonly JobRecord[],
  queue: QueueSnapshot | null,
  now: number,
): string {
  const attention = jobs.filter((job) => !isSweep(job) && needsAttention(job))
  const running = jobs.filter((job) => job.status === 'in_progress').length
  const incidentCount = detectIncidents(jobs).length

  const runningPart = `${running} running`
  const body =
    attention.length === 0
      ? `Nothing needs attention · ${runningPart}`
      : `${attention.length} ${attention.length === 1 ? 'needs' : 'need'} attention${
          incidentCount > 0 ? ` in ${plural(incidentCount, 'incident')}` : ''
        } · ${runningPart}`

  return queue && !workerHealth(queue, now).online ? `Worker offline · ${body}` : body
}

/**
 * Features the single biggest incident for the attention strip — `null`
 * when nothing has collapsed into a genuine pattern yet.
 */
export function attentionSummary(
  incidents: readonly JobIncident[],
): { title: string; body: string; incident: JobIncident } | null {
  if (incidents.length === 0) return null

  const primary = incidents[0]
  const title =
    incidents.length === 1
      ? `${plural(primary.jobs.length, 'job')} are one incident`
      : `${plural(primary.jobs.length, 'job')} are the largest of ${plural(incidents.length, 'incident')}`

  return { title, body: `${primary.title}. ${primary.subjectSummary}.`, incident: primary }
}

/**
 * UX-007 Slice B — where a job's subject actually goes.
 *
 * Round 13 REMOVED the Jobs page's "Open" links rather than ship broken ones:
 * the response carried no parent Dataset id, so a Pin or Dashboard href could
 * not form a canonical Dataset-scoped route and landed on an unmatched shell.
 * The subject now carries `dataset_id`, so a real destination can be built.
 *
 * Two rules, both deliberate:
 *
 * - **No destination unless one can genuinely be built.** A deleted target, or
 *   a Pin/Dashboard with no parent Dataset, returns null — the caller renders
 *   plain text. A link that lies is worse than no link, which is the whole
 *   reason these were withdrawn in the first place.
 * - **No destination the session cannot open.** The Jobs page is reachable on
 *   `view_operations` alone, which grants none of the destination capabilities,
 *   so an operator would otherwise be handed a link straight into a forbidden
 *   state.
 *
 * Pins resolve to the Dataset's Pins library rather than a Pin detail route,
 * which does not exist yet — exact Pin deep links are UX-026's subject.
 */
export function subjectDestination(
  subject: JobSubject,
  hasCapability: (capability: CapabilityString) => boolean,
): string | null {
  if (subject.id === null) return null
  // Captured after the null check: narrowing on a property does not survive
  // into the nested closure below.
  const subjectId: string = subject.id
  const datasetId = subject.dataset_id ?? null

  const build = (): { pattern: string; path: string } | null => {
    switch (subject.type) {
      case 'pin':
        return datasetId === null
          ? null
          : {
              pattern: '/datasets/:datasetId/kept-answers',
              path: routePath('datasetPins', { datasetId }),
            }
      case 'dashboard':
        return datasetId === null
          ? null
          : {
              pattern: '/datasets/:datasetId/reports/:dashboardId',
              path: routePath('dashboardDetail', {
                datasetId,
                dashboardId: subjectId,
              }),
            }
      case 'dataset':
        return {
          pattern: '/datasets/:datasetId',
          path: routePath('datasetIndex', { datasetId: subjectId }),
        }
      default:
        return null
    }
  }

  const target = build()
  if (target === null) return null
  return isRoutePatternAllowed(target.pattern, hasCapability) ? target.path : null
}
