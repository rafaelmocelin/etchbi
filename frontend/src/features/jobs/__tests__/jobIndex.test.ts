import { describe, expect, it } from 'vitest'

import type { JobRecord, JobSubjectType, QueueSnapshot } from '@/features/jobs/api'
import {
  attentionSummary,
  subjectDestination,
  buildJobIndex,
  detectIncidents,
  durationSeconds,
  filterCounts,
  formatAbsolute,
  formatCountdown,
  formatDuration,
  formatRelative,
  groupJobs,
  headlineSummary,
  highlightSegments,
  isJobGrouping,
  isJobSortKey,
  isSweep,
  jobAction,
  jobKindLabel,
  matchesSearch,
  medianDurationForKind,
  needsAttention,
  normalizeQuery,
  passesFilter,
  sortJobs,
  statusPresentation,
  workerHealth,
} from '@/features/jobs/jobIndex'

const NOW = Date.parse('2026-07-30T14:20:00.000Z')

function minutesAgo(minutes: number): string {
  return new Date(NOW - minutes * 60_000).toISOString()
}

function minutesFromNow(minutes: number): string {
  return new Date(NOW + minutes * 60_000).toISOString()
}

function job(overrides: Partial<JobRecord> = {}): JobRecord {
  return {
    id: 'job-1',
    job_type: 'refresh_pin',
    status: 'complete',
    created_at: minutesAgo(10),
    started_at: minutesAgo(10),
    completed_at: minutesAgo(9),
    run_after: null,
    attempt: 1,
    max_attempts: 3,
    manual_retries: 0,
    error: null,
    error_code: null,
    error_fingerprint: null,
    subject: { type: 'pin', id: 'pin-1', label: 'Weekly revenue by region' },
    is_sweep: false,
    ...overrides,
  }
}

function queue(overrides: Partial<QueueSnapshot> = {}): QueueSnapshot {
  return {
    depth: 0,
    running: 0,
    oldest_pending_age_s: null,
    workers: [],
    worker_online: true,
    last_heartbeat_at: minutesAgo(0),
    checked_at: minutesAgo(0),
    ...overrides,
  }
}

describe('jobIndex — identity', () => {
  it('humanises known job kinds, including irregular compounds', () => {
    expect(jobKindLabel('refresh_pin')).toBe('Refresh pin')
    expect(jobKindLabel('refresh_published_report')).toBe('Refresh published Report')
    expect(jobKindLabel('schedule_report_refreshes')).toBe('Schedule Report refreshes')
    expect(jobKindLabel('schedule_latest_data_refreshes')).toBe(
      'Schedule latest-data refreshes',
    )
  })

  it('falls back to a generic humaniser for an unknown kind', () => {
    expect(jobKindLabel('rebuild_widget_cache')).toBe('Rebuild widget cache')
  })

  it('treats only failed and retrying as needing attention', () => {
    expect(needsAttention(job({ status: 'failed' }))).toBe(true)
    expect(needsAttention(job({ status: 'retrying' }))).toBe(true)
    expect(needsAttention(job({ status: 'in_progress' }))).toBe(false)
    expect(needsAttention(job({ status: 'pending' }))).toBe(false)
    expect(needsAttention(job({ status: 'complete' }))).toBe(false)
    expect(needsAttention(job({ status: 'cancelled' }))).toBe(false)
  })

  it('reads is_sweep directly', () => {
    expect(isSweep(job({ is_sweep: true }))).toBe(true)
    expect(isSweep(job({ is_sweep: false }))).toBe(false)
  })

  it('validates persisted grouping and sort values', () => {
    expect(isJobGrouping('incident')).toBe(true)
    expect(isJobGrouping('kind')).toBe(true)
    expect(isJobGrouping('bogus')).toBe(false)
    expect(isJobGrouping(null)).toBe(false)

    expect(isJobSortKey('queued')).toBe(true)
    expect(isJobSortKey('attempts')).toBe(true)
    expect(isJobSortKey('bogus')).toBe(false)
  })
})

describe('job actions', () => {
  it.each([
    ['pending', 'cancel'],
    ['retrying', 'cancel'],
    ['cancelled', 'retry'],
    ['failed', 'retry'],
    ['complete', null],
    ['in_progress', null],
  ] as const)('offers only the supported action for %s', (status, action) => {
    expect(jobAction(job({ status }))).toBe(action)
    expect(jobAction(job({ status, is_sweep: true }))).toBeNull()
  })
})

describe('jobIndex — search', () => {
  it('matches the raw kind, humanised kind, subject label, and error text', () => {
    const j = job({
      job_type: 'detect_drift',
      subject: { type: 'dataset', id: 'ds-1', label: 'orders' },
      error: 'asyncpg.exceptions.ConnectionDoesNotExistError: connection was closed',
    })
    expect(matchesSearch(j, 'detect_drift')).toBe(true)
    expect(matchesSearch(j, 'Detect drift')).toBe(true)
    expect(matchesSearch(j, 'orders')).toBe(true)
    expect(matchesSearch(j, 'CONNECTIONDOESNOTEXIST')).toBe(true)
    expect(matchesSearch(j, 'nothing_here')).toBe(false)
  })

  it('matches everything for a blank query', () => {
    expect(matchesSearch(job(), '   ')).toBe(true)
  })

  it('normalizes by trimming and lowercasing', () => {
    expect(normalizeQuery('  Warehouse  ')).toBe('warehouse')
  })

  it('highlights every case-insensitive occurrence, not just the first', () => {
    expect(highlightSegments('order_orders', 'ORDER')).toEqual([
      { text: 'order', match: true },
      { text: '_', match: false },
      { text: 'order', match: true },
      { text: 's', match: false },
    ])
  })

  it('returns one plain segment when there is no query', () => {
    expect(highlightSegments('refresh_pin', '')).toEqual([
      { text: 'refresh_pin', match: false },
    ])
  })
})

describe('jobIndex — filters', () => {
  it('scopes attention to failed/retrying, excluding sweeps even if one were somehow failed', () => {
    expect(passesFilter(job({ status: 'failed' }), 'attention')).toBe(true)
    expect(passesFilter(job({ status: 'retrying' }), 'attention')).toBe(true)
    expect(passesFilter(job({ status: 'complete' }), 'attention')).toBe(false)
    expect(passesFilter(job({ status: 'failed', is_sweep: true }), 'attention')).toBe(false)
  })

  it('scopes running to in_progress jobs', () => {
    expect(passesFilter(job({ status: 'in_progress' }), 'running')).toBe(true)
    expect(passesFilter(job({ status: 'pending' }), 'running')).toBe(false)
  })

  it('scopes sweeps to is_sweep jobs', () => {
    expect(passesFilter(job({ is_sweep: true }), 'sweeps')).toBe(true)
    expect(passesFilter(job({ is_sweep: false }), 'sweeps')).toBe(false)
  })

  it('counts every segment', () => {
    const counts = filterCounts([
      job({ id: 'a', status: 'complete' }),
      job({ id: 'b', status: 'failed' }),
      job({ id: 'c', status: 'in_progress' }),
      job({ id: 'd', is_sweep: true, status: 'complete' }),
    ])
    expect(counts).toEqual({ all: 4, attention: 1, running: 1, sweeps: 1 })
  })
})

describe('jobIndex — duration & time formatting', () => {
  it('computes duration from started_at to completed_at', () => {
    const j = job({ started_at: minutesAgo(1), completed_at: minutesAgo(0.5) })
    expect(durationSeconds(j, NOW)).toBe(30)
  })

  it('computes duration from started_at to now for a running job', () => {
    const j = job({ status: 'in_progress', started_at: minutesAgo(0.3), completed_at: null })
    expect(durationSeconds(j, NOW)).toBe(18)
  })

  it('returns null for a job that has never started', () => {
    const j = job({ status: 'pending', started_at: null, completed_at: null })
    expect(durationSeconds(j, NOW)).toBeNull()
  })

  it('returns null for a job that is waiting to retry', () => {
    const j = job({ status: 'retrying', started_at: null, completed_at: null })
    expect(durationSeconds(j, NOW)).toBeNull()
  })

  it('formats duration under and over a minute, and null as an em dash', () => {
    expect(formatDuration(32)).toBe('32 s')
    expect(formatDuration(214)).toBe('3 m 34 s')
    expect(formatDuration(null)).toBe('—')
  })

  it('formats relative time across every bucket', () => {
    expect(formatRelative(minutesAgo(0), NOW)).toBe('just now')
    expect(formatRelative(minutesAgo(4), NOW)).toBe('4 min ago')
    expect(formatRelative(minutesAgo(120), NOW)).toBe('2 hr ago')
    expect(formatRelative(minutesAgo(4320), NOW)).toBe('3 d ago')
    expect(formatRelative(null, NOW)).toBe('—')
  })

  it('formats a future countdown in minutes or seconds', () => {
    expect(formatCountdown(minutesFromNow(2), NOW)).toBe('in 2 m')
    expect(formatCountdown(new Date(NOW + 40_000).toISOString(), NOW)).toBe('in 40 s')
  })

  it('formats a missing or past countdown as "any moment now"', () => {
    expect(formatCountdown(null, NOW)).toBe('any moment now')
    expect(formatCountdown(minutesAgo(1), NOW)).toBe('any moment now')
  })

  it('formats an absolute local timestamp, or an em dash for null', () => {
    expect(formatAbsolute(null)).toBe('—')
    expect(formatAbsolute(minutesAgo(0))).toBe(new Date(NOW).toLocaleString())
  })
})

describe('jobIndex — status presentation', () => {
  it('identifies an unsuccessful refresh without claiming it exhausted retries', () => {
    const state = job({ status: 'failed', attempt: 1, max_attempts: 3 })
    expect(statusPresentation(state, NOW)).toEqual({ tone: 'failed', pill: true, label: 'Failed' })
    expect(needsAttention(state)).toBe(true)
  })

  it('shows a failed job as "Gave up" — attempts exhausted, a pill', () => {
    const presentation = statusPresentation(job({ status: 'failed', attempt: 3, max_attempts: 3 }), NOW)
    expect(presentation).toEqual({ tone: 'failed', pill: true, label: 'Gave up · 3/3' })
  })

  it('shows a retrying job counting down to run_after', () => {
    const presentation = statusPresentation(
      job({ status: 'retrying', run_after: minutesFromNow(2), attempt: 1, max_attempts: 3 }),
      NOW,
    )
    expect(presentation).toEqual({ tone: 'retrying', pill: true, label: 'Retrying · in 2 m' })
  })

  it('falls back to the attempt count when run_after is null', () => {
    const presentation = statusPresentation(
      job({ status: 'retrying', run_after: null, attempt: 2, max_attempts: 3 }),
      NOW,
    )
    expect(presentation).toEqual({ tone: 'retrying', pill: true, label: 'Retrying · 2/3' })
  })

  it('falls back to the attempt count when run_after has already passed', () => {
    const presentation = statusPresentation(
      job({ status: 'retrying', run_after: minutesAgo(1), attempt: 2, max_attempts: 3 }),
      NOW,
    )
    expect(presentation).toEqual({ tone: 'retrying', pill: true, label: 'Retrying · 2/3' })
  })

  it('shows a running job as a quiet dot with elapsed time', () => {
    const presentation = statusPresentation(
      job({ status: 'in_progress', started_at: minutesAgo(0.3), completed_at: null }),
      NOW,
    )
    expect(presentation).toEqual({ tone: 'running', pill: false, label: 'Running 18 s' })
  })

  it('escalates a running job to "Slow" past 3x the median duration for its kind', () => {
    const j = job({ status: 'in_progress', started_at: minutesAgo(10), completed_at: null })
    // Median is 30s, so anything past 90s escalates. 600s elapsed clears that.
    const presentation = statusPresentation(j, NOW, 30)
    expect(presentation).toEqual({ tone: 'slow', pill: true, label: 'Slow · 10 m 0 s' })
  })

  it('does not escalate a running job that is merely slower, not 3x over', () => {
    const j = job({ status: 'in_progress', started_at: minutesAgo(1), completed_at: null })
    const presentation = statusPresentation(j, NOW, 30)
    expect(presentation.tone).toBe('running')
    expect(presentation.pill).toBe(false)
  })

  it('never escalates without a baseline, no matter how long the job has run', () => {
    const j = job({ status: 'in_progress', started_at: minutesAgo(60), completed_at: null })
    expect(statusPresentation(j, NOW).tone).toBe('running')
    expect(statusPresentation(j, NOW, null).tone).toBe('running')
  })

  it('shows a queued job as a quiet dot', () => {
    expect(statusPresentation(job({ status: 'pending' }), NOW)).toEqual({
      tone: 'queued',
      pill: false,
      label: 'Queued',
    })
  })

  it('shows a completed job as "Done" with no pill — the common case stays silent', () => {
    expect(statusPresentation(job({ status: 'complete' }), NOW)).toEqual({
      tone: 'done',
      pill: false,
      label: 'Done',
    })
  })

  it('shows a cancelled job as a muted pill', () => {
    expect(statusPresentation(job({ status: 'cancelled' }), NOW)).toEqual({
      tone: 'cancelled',
      pill: true,
      label: 'Cancelled',
    })
  })
})

describe('jobIndex — medianDurationForKind', () => {
  it('computes the median duration among completed jobs of a kind', () => {
    const jobs = [
      job({ id: 'a', job_type: 'profile_dataset', status: 'complete', started_at: minutesAgo(1), completed_at: minutesAgo(0.5) }),
      job({ id: 'b', job_type: 'profile_dataset', status: 'complete', started_at: minutesAgo(2), completed_at: minutesAgo(1.5) }),
      job({ id: 'c', job_type: 'profile_dataset', status: 'complete', started_at: minutesAgo(3), completed_at: minutesAgo(1) }),
    ]
    // Durations: 30s, 30s, 120s -> median 30
    expect(medianDurationForKind(jobs, 'profile_dataset', NOW)).toBe(30)
  })

  it('returns null when there is no completed history for that kind', () => {
    const jobs = [job({ job_type: 'profile_dataset', status: 'in_progress', started_at: minutesAgo(1) })]
    expect(medianDurationForKind(jobs, 'profile_dataset', NOW)).toBeNull()
    expect(medianDurationForKind([], 'profile_dataset', NOW)).toBeNull()
  })
})

describe('jobIndex — sorting', () => {
  it('sorts newest-created first by default (queued)', () => {
    const sorted = sortJobs(
      [
        job({ id: 'old', created_at: minutesAgo(50) }),
        job({ id: 'new', created_at: minutesAgo(1) }),
        job({ id: 'mid', created_at: minutesAgo(20) }),
      ],
      'queued',
      NOW,
    )
    expect(sorted.map((j) => j.id)).toEqual(['new', 'mid', 'old'])
  })

  it('does not mutate the input array', () => {
    const input = [job({ id: 'b', created_at: minutesAgo(1) }), job({ id: 'a', created_at: minutesAgo(2) })]
    const originalOrder = input.map((j) => j.id)
    sortJobs(input, 'queued', NOW)
    expect(input.map((j) => j.id)).toEqual(originalOrder)
  })

  it('sorts by attempt/max ratio descending', () => {
    const sorted = sortJobs(
      [
        job({ id: 'low', attempt: 1, max_attempts: 3 }),
        job({ id: 'high', attempt: 3, max_attempts: 3 }),
        job({ id: 'mid', attempt: 1, max_attempts: 2 }),
      ],
      'attempts',
      NOW,
    )
    expect(sorted.map((j) => j.id)).toEqual(['high', 'mid', 'low'])
  })

  it('sorts by elapsed duration descending', () => {
    const sorted = sortJobs(
      [
        job({ id: 'short', started_at: minutesAgo(1), completed_at: minutesAgo(0.9) }),
        job({ id: 'long', started_at: minutesAgo(10), completed_at: minutesAgo(1) }),
        job({ id: 'never-ran', status: 'pending', started_at: null, completed_at: null }),
      ],
      'duration',
      NOW,
    )
    expect(sorted.map((j) => j.id)).toEqual(['long', 'short', 'never-ran'])
  })

  it('sorts by status severity: failed, retrying, running, queued, done, cancelled', () => {
    const sorted = sortJobs(
      [
        job({ id: 'done', status: 'complete' }),
        job({ id: 'cancelled', status: 'cancelled' }),
        job({ id: 'failed', status: 'failed' }),
        job({ id: 'queued', status: 'pending' }),
        job({ id: 'running', status: 'in_progress' }),
        job({ id: 'retrying', status: 'retrying' }),
      ],
      'status',
      NOW,
    )
    expect(sorted.map((j) => j.id)).toEqual([
      'failed',
      'retrying',
      'running',
      'queued',
      'done',
      'cancelled',
    ])
  })

  it('sorts by name — humanised kind + subject, alphabetically', () => {
    const sorted = sortJobs(
      [
        job({ id: 'b', job_type: 'refresh_pin', subject: { type: 'pin', id: 'p', label: 'Zeta' } }),
        job({ id: 'a', job_type: 'detect_drift', subject: { type: 'dataset', id: 'd', label: 'orders' } }),
      ],
      'name',
      NOW,
    )
    expect(sorted.map((j) => j.id)).toEqual(['a', 'b'])
  })
})

describe('jobIndex — incident detection', () => {
  it('collapses N same-fingerprint failures into one incident', () => {
    const jobs = [
      job({ id: 'j1', status: 'failed', error_fingerprint: 'fp-warehouse', error_code: 'ConnectionDoesNotExistError', error: 'asyncpg.exceptions.ConnectionDoesNotExistError: connection was closed', subject: { type: 'pin', id: 'p1', label: 'Weekly revenue by region' } }),
      job({ id: 'j2', status: 'failed', error_fingerprint: 'fp-warehouse', error_code: 'ConnectionDoesNotExistError', error: 'asyncpg.exceptions.ConnectionDoesNotExistError: connection was closed', subject: { type: 'pin', id: 'p2', label: 'Checkout funnel drop-off' } }),
      job({ id: 'j3', status: 'retrying', error_fingerprint: 'fp-warehouse', error_code: 'ConnectionDoesNotExistError', error: 'asyncpg.exceptions.ConnectionDoesNotExistError: connection was closed', subject: { type: 'dataset', id: 'ds1', label: 'orders' } }),
    ]
    const incidents = detectIncidents(jobs)
    expect(incidents).toHaveLength(1)
    expect(incidents[0].jobs).toHaveLength(3)
    expect(incidents[0].key).toBe('fp-warehouse')
    expect(incidents[0].title).toBe('A database connection is unreachable')
    expect(incidents[0].subjectSummary).toBe('2 pins and 1 dataset are stale')
  })

  it('does not collapse a lone failure into an incident', () => {
    const jobs = [
      job({ id: 'solo', status: 'failed', error_fingerprint: 'fp-solo', error: 'boom' }),
      job({ id: 'other', status: 'complete', error_fingerprint: null }),
    ]
    expect(detectIncidents(jobs)).toHaveLength(0)
  })

  it('never treats sweeps as incidents, even sharing a fingerprint', () => {
    const jobs = [
      job({ id: 's1', status: 'failed', is_sweep: true, error_fingerprint: 'fp-sweep' }),
      job({ id: 's2', status: 'failed', is_sweep: true, error_fingerprint: 'fp-sweep' }),
    ]
    expect(detectIncidents(jobs)).toHaveLength(0)
  })

  it('ignores jobs with no error fingerprint even if they need attention', () => {
    const jobs = [
      job({ id: 'a', status: 'failed', error_fingerprint: null }),
      job({ id: 'b', status: 'failed', error_fingerprint: null }),
    ]
    expect(detectIncidents(jobs)).toHaveLength(0)
  })

  it('orders incidents by size, largest first', () => {
    const jobs = [
      job({ id: 'a1', status: 'failed', error_fingerprint: 'fp-a', created_at: minutesAgo(5) }),
      job({ id: 'a2', status: 'failed', error_fingerprint: 'fp-a', created_at: minutesAgo(5) }),
      job({ id: 'b1', status: 'failed', error_fingerprint: 'fp-b', created_at: minutesAgo(1) }),
      job({ id: 'b2', status: 'failed', error_fingerprint: 'fp-b', created_at: minutesAgo(1) }),
      job({ id: 'b3', status: 'failed', error_fingerprint: 'fp-b', created_at: minutesAgo(1) }),
    ]
    const incidents = detectIncidents(jobs)
    expect(incidents.map((incident) => incident.key)).toEqual(['fp-b', 'fp-a'])
  })

  it('breaks a size tie by recency, most recent first', () => {
    const jobs = [
      job({ id: 'a1', status: 'failed', error_fingerprint: 'fp-old', created_at: minutesAgo(120) }),
      job({ id: 'a2', status: 'failed', error_fingerprint: 'fp-old', created_at: minutesAgo(115) }),
      job({ id: 'b1', status: 'failed', error_fingerprint: 'fp-new', created_at: minutesAgo(5) }),
      job({ id: 'b2', status: 'failed', error_fingerprint: 'fp-new', created_at: minutesAgo(4) }),
    ]
    const incidents = detectIncidents(jobs)
    expect(incidents.map((incident) => incident.key)).toEqual(['fp-new', 'fp-old'])
  })

  it('maps known error-code families to human titles', () => {
    const families: Array<[string, string]> = [
      ['ConnectionRefusedError', 'A database connection is unreachable'],
      ['QueryCanceledError', 'A query timed out'],
      ['InvalidPasswordError', 'A database credential is being rejected'],
      ['InsufficientPrivilegeError', 'The database role is missing a required permission'],
      ['WidgetSpecInvalid', "A tile's widget definition is invalid"],
      ['SyntaxErrorInPostgres', 'The generated SQL failed to run'],
    ]
    for (const [code, expectedTitle] of families) {
      const jobs = [
        job({ id: 'x1', status: 'failed', error_fingerprint: code, error_code: code, error: 'some detail' }),
        job({ id: 'x2', status: 'failed', error_fingerprint: code, error_code: code, error: 'some detail' }),
      ]
      expect(detectIncidents(jobs)[0].title).toBe(expectedTitle)
    }
  })

  it('falls back to a cleaned first line of the error for an unrecognised code', () => {
    const jobs = [
      job({
        id: 'x1',
        status: 'failed',
        error_fingerprint: 'fp-weird',
        error_code: 'SomethingElse',
        error: 'weird.package.FooError: the widget could not be reconciled\nmore stack trace here',
      }),
      job({
        id: 'x2',
        status: 'failed',
        error_fingerprint: 'fp-weird',
        error_code: 'SomethingElse',
        error: 'weird.package.FooError: the widget could not be reconciled\nmore stack trace here',
      }),
    ]
    expect(detectIncidents(jobs)[0].title).toBe('the widget could not be reconciled')
  })
})

describe('jobIndex — grouping', () => {
  const sweep1 = job({ id: 's1', is_sweep: true, job_type: 'schedule_pin_refreshes', status: 'complete', subject: null })
  const sweep2 = job({ id: 's2', is_sweep: true, job_type: 'schedule_drift_detection', status: 'complete', subject: null })

  it('always folds sweeps into one closed group, regardless of grouping mode', () => {
    for (const grouping of ['incident', 'kind', 'status'] as const) {
      const groups = groupJobs([sweep1, sweep2], grouping, [], NOW)
      expect(groups).toHaveLength(1)
      expect(groups[0]).toMatchObject({ key: 'sweeps', label: 'Scheduler sweeps', defaultClosed: true })
      expect(groups[0].jobs.map((j) => j.id)).toEqual(['s1', 's2'])
    }
  })

  it('reports sweep meta as run count, completion, and median duration', () => {
    const sweeps = [
      job({ id: 's1', is_sweep: true, status: 'complete', started_at: minutesAgo(1), completed_at: minutesAgo(0.98) }),
      job({ id: 's2', is_sweep: true, status: 'complete', started_at: minutesAgo(2), completed_at: minutesAgo(1.98) }),
    ]
    const groups = groupJobs(sweeps, 'incident', [], NOW)
    expect(groups[0].meta).toBe('2 runs · all complete · median 1 s')
  })

  it('never treats sweeps as attention, and mixes them into the single group under "none"', () => {
    const groups = groupJobs([sweep1, sweep2, job({ id: 'a', status: 'complete' })], 'none', [], NOW)
    expect(groups).toHaveLength(1)
    expect(groups[0].tone).toBe('default')
    expect(groups[0].jobs).toHaveLength(3)
  })

  it('groups by kind with an attention suffix only when a kind has failures', () => {
    const groups = groupJobs(
      [
        job({ id: 'a', job_type: 'refresh_pin', status: 'complete' }),
        job({ id: 'b', job_type: 'refresh_pin', status: 'failed' }),
        job({ id: 'c', job_type: 'detect_drift', status: 'complete' }),
      ],
      'kind',
      [],
      NOW,
    )
    const refreshGroup = groups.find((g) => g.key === 'kind:refresh_pin')
    const driftGroup = groups.find((g) => g.key === 'kind:detect_drift')
    expect(refreshGroup?.meta).toBe('2 jobs · 1 needs attention')
    expect(refreshGroup?.tone).toBe('attention')
    expect(driftGroup?.meta).toBe('1 job')
    expect(driftGroup?.tone).toBe('default')
  })

  it('groups by status into fixed severity-ordered tiers, dropping empty ones', () => {
    const groups = groupJobs(
      [job({ id: 'a', status: 'failed' }), job({ id: 'b', status: 'complete' })],
      'status',
      [],
      NOW,
    )
    expect(groups.map((g) => g.label)).toEqual(['Failed · needs attention', 'Completed'])
    expect(groups[0].tone).toBe('attention')
    expect(groups[1].tone).toBe('default')
  })

  it('groups incidents first, tagged, with a lone failure surfaced under "Needs attention" rather than dropped', () => {
    const incidentJobA = job({ id: 'a1', status: 'failed', error_fingerprint: 'fp-a' })
    const incidentJobB = job({ id: 'a2', status: 'failed', error_fingerprint: 'fp-a' })
    const lone = job({ id: 'lone', status: 'failed', error_fingerprint: 'fp-lone' })
    const running = job({ id: 'r1', status: 'in_progress' })
    const incidents = detectIncidents([incidentJobA, incidentJobB, lone])

    const groups = groupJobs([incidentJobA, incidentJobB, lone, running], 'incident', incidents, NOW)

    expect(groups[0]).toMatchObject({ tag: 'Incident', tone: 'attention' })
    expect(groups[0].jobs.map((j) => j.id)).toEqual(['a1', 'a2'])

    const attentionGroup = groups.find((g) => g.key === 'needs-attention')
    expect(attentionGroup?.jobs.map((j) => j.id)).toEqual(['lone'])
    expect(attentionGroup?.tone).toBe('attention')

    const runningGroup = groups.find((g) => g.key === 'running')
    expect(runningGroup?.jobs.map((j) => j.id)).toEqual(['r1'])
  })
})

describe('jobIndex — buildJobIndex', () => {
  const all = [
    job({ id: 'a', job_type: 'refresh_pin', status: 'complete', created_at: minutesAgo(5) }),
    job({ id: 'b', job_type: 'refresh_pin', status: 'failed', created_at: minutesAgo(3) }),
    job({ id: 'c', is_sweep: true, job_type: 'schedule_pin_refreshes', status: 'complete', created_at: minutesAgo(1), subject: null }),
  ]

  it('reports the raw total and search+filter-narrowed visible set', () => {
    const index = buildJobIndex(all, { query: '', filter: 'all', grouping: 'none', sort: 'queued', now: NOW })
    expect(index.total).toBe(3)
    expect(index.visible).toHaveLength(3)

    const narrowed = buildJobIndex(all, {
      query: '',
      filter: 'attention',
      grouping: 'none',
      sort: 'queued',
      now: NOW,
    })
    expect(narrowed.visible.map((j) => j.id)).toEqual(['b'])
    expect(narrowed.total).toBe(3)
  })

  it('counts segments against the search-matched set, not the filtered set', () => {
    const index = buildJobIndex(all, {
      query: 'refresh',
      filter: 'attention',
      grouping: 'none',
      sort: 'queued',
      now: NOW,
    })
    // 'refresh' matches all three: both refresh_pin jobs and the
    // schedule_pin_refreshes sweep. The point of the assertion is that `all`
    // counts the search-matched set (3) even though the active `attention`
    // filter has narrowed the visible list to one.
    expect(index.counts).toEqual({ all: 3, attention: 1, running: 0, sweeps: 1 })
  })

  it('exposes the detected incidents for the currently visible set', () => {
    const jobs = [
      job({ id: 'x1', status: 'failed', error_fingerprint: 'fp-x' }),
      job({ id: 'x2', status: 'failed', error_fingerprint: 'fp-x' }),
    ]
    const index = buildJobIndex(jobs, {
      query: '',
      filter: 'all',
      grouping: 'incident',
      sort: 'queued',
      now: NOW,
    })
    expect(index.incidents).toHaveLength(1)
    expect(index.groups[0].incident?.key).toBe('fp-x')
  })
})

describe('jobIndex — worker health', () => {
  it('is online within the liveness window', () => {
    const health = workerHealth(queue({ worker_online: true, last_heartbeat_at: minutesAgo(0) }), NOW)
    expect(health.online).toBe(true)
    expect(health.tone).toBe('ok')
  })

  it('flips to dead once the heartbeat is older than the liveness window', () => {
    const stale = queue({ worker_online: true, last_heartbeat_at: new Date(NOW - 61_000).toISOString() })
    const health = workerHealth(stale, NOW)
    expect(health.online).toBe(false)
    expect(health.tone).toBe('dead')
    expect(health.label).toContain('silent')
  })

  it('is dead when the server itself reports the worker offline', () => {
    const health = workerHealth(queue({ worker_online: false, last_heartbeat_at: minutesAgo(20) }), NOW)
    expect(health.online).toBe(false)
    expect(health.tone).toBe('dead')
  })

  it('is dead when there is no queue snapshot at all', () => {
    expect(workerHealth(null, NOW).tone).toBe('dead')
  })
})

describe('jobIndex — summaries', () => {
  it('summarises attention, incidents, and running counts', () => {
    const jobs = [
      job({ id: 'a1', status: 'failed', error_fingerprint: 'fp-a' }),
      job({ id: 'a2', status: 'failed', error_fingerprint: 'fp-a' }),
      job({ id: 'a3', status: 'failed', error_fingerprint: 'fp-a' }),
      job({ id: 'lone', status: 'retrying', error_fingerprint: 'fp-lone' }),
      job({ id: 'r1', status: 'in_progress' }),
      job({ id: 'r2', status: 'in_progress' }),
    ]
    expect(headlineSummary(jobs, queue({ worker_online: true, last_heartbeat_at: minutesAgo(0) }), NOW)).toBe(
      '4 need attention in 1 incident · 2 running',
    )
  })

  it('degrades to an all-clear headline when nothing needs attention', () => {
    const jobs = [job({ id: 'a', status: 'complete' }), job({ id: 'b', status: 'in_progress' })]
    expect(headlineSummary(jobs, queue(), NOW)).toBe('Nothing needs attention · 1 running')
  })

  it('prefixes the headline when the worker is offline', () => {
    const jobs = [job({ id: 'a', status: 'complete' })]
    const dead = queue({ worker_online: false, last_heartbeat_at: minutesAgo(20) })
    expect(headlineSummary(jobs, dead, NOW)).toBe('Worker offline · Nothing needs attention · 0 running')
  })

  it('is null when there are no incidents', () => {
    expect(attentionSummary([])).toBeNull()
  })

  it('features the single incident when there is exactly one', () => {
    const jobs = [
      job({ id: 'a1', status: 'failed', error_fingerprint: 'fp-a', error_code: 'ConnectionRefusedError' }),
      job({ id: 'a2', status: 'failed', error_fingerprint: 'fp-a', error_code: 'ConnectionRefusedError' }),
    ]
    const incidents = detectIncidents(jobs)
    const summary = attentionSummary(incidents)
    expect(summary?.incident.key).toBe('fp-a')
    expect(summary?.title).toBe('2 jobs are one incident')
    expect(summary?.body).toContain('A database connection is unreachable')
  })

  it('features the largest incident when there are several', () => {
    const jobs = [
      job({ id: 'a1', status: 'failed', error_fingerprint: 'fp-a' }),
      job({ id: 'a2', status: 'failed', error_fingerprint: 'fp-a' }),
      job({ id: 'b1', status: 'failed', error_fingerprint: 'fp-b' }),
      job({ id: 'b2', status: 'failed', error_fingerprint: 'fp-b' }),
      job({ id: 'b3', status: 'failed', error_fingerprint: 'fp-b' }),
    ]
    const incidents = detectIncidents(jobs)
    const summary = attentionSummary(incidents)
    expect(summary?.incident.key).toBe('fp-b')
    expect(summary?.title).toBe('3 jobs are the largest of 2 incidents')
  })
})


describe('subjectDestination — UX-007 Slice B', () => {
  const allow = () => true

  it('sends a Pin to its Dataset-scoped Pins library', () => {
    expect(
      subjectDestination(
        { type: 'pin', id: 'pin-1', label: 'Revenue', dataset_id: 'ds-1' },
        allow,
      ),
    ).toBe('/datasets/ds-1/kept-answers')
  })

  it('sends a Dashboard to its Dataset-scoped detail route', () => {
    expect(
      subjectDestination(
        { type: 'dashboard', id: 'dash-1', label: 'Daily', dataset_id: 'ds-1' },
        allow,
      ),
    ).toBe('/datasets/ds-1/reports/dash-1')
  })

  it('sends a Dataset through the bare index, which resolves per actor', () => {
    expect(
      subjectDestination({ type: 'dataset', id: 'ds-1', label: 'orders', dataset_id: 'ds-1' }, allow),
    ).toBe('/datasets/ds-1')
  })

  // Round 13 removed the old links because they could not form a real route.
  // The rule now is: no destination unless one can actually be built.
  it('offers nothing when the target is deleted or has no parent Dataset', () => {
    expect(subjectDestination({ type: 'pin', id: null, label: 'Deleted pin' }, allow)).toBeNull()
    expect(
      subjectDestination({ type: 'pin', id: 'pin-1', label: 'Revenue' }, allow),
    ).toBeNull()
  })

  // `JobSubjectType` is exactly what the server's `_subject_ref` emits. The
  // 'connection' and 'workspace' cases that used to live here were removed with
  // the branches that served them: no job kind produces either subject, and no
  // job payload carries a connection id, so those tests were exercising code
  // the queue could never reach. This asserts the vocabulary itself instead, so
  // re-adding a type without a producer fails here first.
  it('resolves every subject type the server can actually emit', () => {
    const emitted: JobSubjectType[] = ['pin', 'dataset', 'dashboard']
    for (const type of emitted) {
      expect(
        subjectDestination(
          { type, id: 'id-1', label: 'x', dataset_id: 'ds-1' },
          allow,
        ),
      ).not.toBeNull()
    }
  })

  // The Jobs page is reachable on `view_operations` alone, which grants none of
  // the destination capabilities — so an operator could otherwise be handed a
  // link straight into a forbidden state.
  it('offers nothing the session lacks the capability to open', () => {
    const denyAll = () => false
    expect(
      subjectDestination(
        { type: 'dashboard', id: 'dash-1', label: 'Daily', dataset_id: 'ds-1' },
        denyAll,
      ),
    ).toBeNull()
  })
})
