import { Button } from '@/components/ui/button'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Select } from '@/components/ui/select'
import {
  JobsApiError,
  cancelJob,
  getQueueSnapshot,
  listJobs,
  retryJob,
  retryJobs,
  type JobRecord,
  type JobSubject,
  type QueueSnapshot,
} from '@/features/jobs/api'
import {
  JOB_FILTERS,
  JOB_GROUPINGS,
  attentionSummary,
  buildJobIndex,
  durationSeconds,
  formatAbsolute,
  formatDuration,
  formatRelative,
  headlineSummary,
  highlightSegments,
  isJobGrouping,
  isJobSortKey,
  jobAction,
  jobKindLabel,
  medianDurationForKind,
  needsAttention,
  retryBatch,
  statusPresentation,
  subjectDestination,
  workerHealth,
  type JobFilterKey,
  type JobGroup,
  type JobGrouping,
  type JobIncident,
  type JobSortKey,
} from '@/features/jobs/jobIndex'
import { getActiveWorkspaceId } from '@/lib/auth'
import { useCapabilities } from '@/lib/useCapabilities'

const POLL_INTERVAL_MS = 10_000
const TICK_INTERVAL_MS = 1_000

const FILTER_LABELS: Record<JobFilterKey, string> = {
  all: 'All',
  attention: 'Needs attention',
  running: 'Running',
  sweeps: 'Sweeps',
}

const GROUPING_LABELS: Record<JobGrouping, string> = {
  incident: 'Group: incident',
  kind: 'Group: job kind',
  status: 'Group: status',
  none: 'Group: none',
}

const GROUPING_OPTIONS = JOB_GROUPINGS.map((key) => ({ value: key, label: GROUPING_LABELS[key] }))

const SORT_COLUMNS: ReadonlyArray<{ key: JobSortKey; label: string }> = [
  { key: 'name', label: 'Job' },
  { key: 'attempts', label: 'Attempts' },
  { key: 'duration', label: 'Took' },
  { key: 'queued', label: 'Queued' },
  { key: 'status', label: 'Status' },
]

function prefKey(name: string): string {
  return `etchbi.jobs.${getActiveWorkspaceId()}.${name}`
}

function readStored(key: string): string | null {
  try {
    return window.localStorage.getItem(key)
  } catch {
    return null
  }
}

function writeStored(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value)
  } catch {
    // Preferences are a convenience; a blocked storage quota isn't an error.
  }
}

// ── icons ────────────────────────────────────────────────────────────────────

const iconProps = {
  viewBox: '0 0 24 24',
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 1.8,
  'aria-hidden': true,
} as const

function BookmarkIcon() {
  return (
    <svg {...iconProps}>
      <path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z" />
    </svg>
  )
}

function DatasetIcon() {
  return (
    <svg {...iconProps}>
      <ellipse cx="12" cy="5.5" rx="7" ry="2.6" />
      <path d="M5 5.5v13c0 1.5 3.1 2.6 7 2.6s7-1.1 7-2.6v-13" />
      <path d="M5 12c0 1.5 3.1 2.6 7 2.6s7-1.1 7-2.6" />
    </svg>
  )
}

function DashboardIcon() {
  return (
    <svg {...iconProps}>
      <rect x="3" y="3" width="7" height="9" rx="1.5" />
      <rect x="14" y="3" width="7" height="5" rx="1.5" />
      <rect x="14" y="12" width="7" height="9" rx="1.5" />
      <rect x="3" y="16" width="7" height="5" rx="1.5" />
    </svg>
  )
}

function ClockIcon() {
  return (
    <svg {...iconProps}>
      <path d="M12 7v5l3 2" />
      <circle cx="12" cy="12" r="9" />
    </svg>
  )
}

function WarnIcon() {
  return (
    <svg {...iconProps} strokeWidth={2}>
      <path d="M12 9v5M12 17.5v.5" />
      <path d="M10.3 3.9L2.6 17.4A1.9 1.9 0 004.3 20.3h15.4a1.9 1.9 0 001.7-2.9L13.7 3.9a1.9 1.9 0 00-3.4 0z" />
    </svg>
  )
}

function RetryIcon() {
  return (
    <svg {...iconProps} strokeWidth={2}>
      <path d="M20 12a8 8 0 11-2.3-5.7" />
      <path d="M20 4v4h-4" />
    </svg>
  )
}

function CopyIcon() {
  return (
    <svg {...iconProps} strokeWidth={1.9}>
      <rect x="9" y="9" width="11" height="11" rx="2" />
      <path d="M5 15V5a1 1 0 011-1h9" />
    </svg>
  )
}

function StopIcon() {
  return (
    <svg {...iconProps} strokeWidth={1.9}>
      <circle cx="12" cy="12" r="9" />
      <path d="M9.5 9.5h5v5h-5z" />
    </svg>
  )
}

function ChevronIcon() {
  return (
    <svg {...iconProps} strokeWidth={2.4} className="jx-grp-chev">
      <path d="M6 9l6 6 6-6" />
    </svg>
  )
}

function SearchIcon() {
  return (
    <svg {...iconProps} strokeWidth={2}>
      <circle cx="11" cy="11" r="7" />
      <path d="M20 20l-4-4" />
    </svg>
  )
}

function CheckIcon() {
  return (
    <svg {...iconProps} strokeWidth={2.4}>
      <path d="M20 6L9 17l-5-5" />
    </svg>
  )
}

function subjectIcon(subject: JobSubject | null) {
  switch (subject?.type) {
    case 'pin':
      return <BookmarkIcon />
    case 'dataset':
      return <DatasetIcon />
    case 'dashboard':
      return <DashboardIcon />
    default:
      return <ClockIcon />
  }
}

function Highlighted({ text, query }: { text: string; query: string }) {
  const segments = highlightSegments(text, query)
  return (
    <>
      {segments.map((segment, index) =>
        segment.match ? (
          <span className="jx-mark" key={index}>
            {segment.text}
          </span>
        ) : (
          <span key={index}>{segment.text}</span>
        ),
      )}
    </>
  )
}

// ── row ──────────────────────────────────────────────────────────────────────

interface JobRowProps {
  job: JobRecord
  canManage: boolean
  query: string
  now: number
  median: number | null
  isExpanded: boolean
  incident: JobIncident | null
  onToggleError: () => void
  onRetry: () => void
  onCancel: () => void
  onCopyError: () => void
  onShowDetail: () => void
}

function JobRow({
  job,
  canManage,
  query,
  now,
  median,
  isExpanded,
  incident,
  onToggleError,
  onRetry,
  onCancel,
  onCopyError,
  onShowDetail,
}: JobRowProps) {
  const status = statusPresentation(job, now, median)
  const attention = needsAttention(job)
  const action = canManage ? jobAction(job) : null
  const canExpand = job.error !== null
  const elapsed = durationSeconds(job, now)
  const { hasCapability } = useCapabilities()
  const subjectHref = job.subject
    ? subjectDestination(job.subject, hasCapability)
    : null

  const iconClass = attention
    ? 'jx-row-ico is-bad'
    : job.status === 'in_progress'
      ? 'jx-row-ico is-running'
      : 'jx-row-ico'

  return (
    <div className="jx-rowwrap">
      <div
        aria-expanded={canExpand ? isExpanded : undefined}
        className="jx-row"
        data-job-id={job.id}
        onClick={(event) => {
          if (event.target instanceof Element && event.target.closest('a')) return
          event.currentTarget.focus()
          if (canExpand) onToggleError()
        }}
        onKeyDown={(event) => {
          if (event.target !== event.currentTarget || event.nativeEvent.isComposing) return
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault()
            if (canExpand && !event.repeat) onToggleError()
          }
        }}
        role="button"
        tabIndex={0}
      >
        <span className={iconClass}>{subjectIcon(job.subject)}</span>
        <span className="jx-row-name">
          <span className="jx-row-title">
            <Highlighted query={query} text={jobKindLabel(job.job_type)} />
          </span>
          <span className="jx-row-subj">
            {job.subject ? (
              <>
                {subjectIcon(job.subject)}
                {subjectHref ? (
                  // UX-007 Slice B: linked only when a canonical, permitted
                  // destination genuinely exists. `subjectDestination` returns
                  // null for a deleted target, a Pin/Dashboard with no parent
                  // Dataset, or a route this session cannot open — and then the
                  // label stays plain text rather than becoming a link that lies.
                  <Link to={subjectHref} className="jx-row-subj-link">
                    <Highlighted query={query} text={job.subject.label} />
                  </Link>
                ) : (
                  <Highlighted query={query} text={job.subject.label} />
                )}
              </>
            ) : (
              <>
                <span className="jx-kind">
                  <Highlighted query={query} text={job.job_type} />
                </span>
                {' · workspace sweep'}
              </>
            )}
          </span>
        </span>
        <span
          className={`jx-att jx-cell-attempts${
            job.status === 'failed'
              ? ' is-spent'
              : job.status === 'retrying'
                ? ' is-retry'
                : ''
          }`}
          title={`Attempt ${job.attempt} of ${job.max_attempts}`}
        >
          {job.status === 'pending' ? '—' : `${job.attempt}/${job.max_attempts}`}
        </span>
        <span
          className={`jx-num jx-cell-duration${elapsed === null ? ' is-dim' : ''}`}
        >
          {formatDuration(elapsed)}
        </span>
        <span className="jx-num" title={formatAbsolute(job.created_at)}>
          {formatRelative(job.created_at, now)}
        </span>
        <span>
          {status.pill ? (
            <span className={`jx-pill jx-pill--${status.tone}`}>{status.label}</span>
          ) : (
            <span className="jx-health">
              <span className={`jx-dot is-${status.tone}`} />
              {status.label}
            </span>
          )}
        </span>
      </div>

      <span className="jx-row-acts">
        {action === 'cancel' ? (
          <Button variant="ghost"
            className="jx-ibtn"
            onClick={onCancel}
            title="Cancel job"
            type="button"
          >
            <StopIcon />
          </Button>
        ) : action === 'retry' ? (
          <Button variant="ghost"
            className="jx-ibtn"
            onClick={onRetry}
            title="Retry job"
            type="button"
          >
            <RetryIcon />
          </Button>
        ) : null}
        {job.error !== null ? (
          <Button variant="ghost"
            className="jx-ibtn"
            onClick={onCopyError}
            title="Copy error"
            type="button"
          >
            <CopyIcon />
          </Button>
        ) : null}
      </span>

      {isExpanded && job.error !== null ? (
        <div className="jx-row-why">
          <WarnIcon />
          <div className="jx-row-why-err">
            {/* Full driver text, never truncated — the reason you opened Jobs. */}
            <pre className="jx-err-block">{job.error}</pre>
            <div className="jx-row-why-acts">
              {incident ? (
                <span className="jx-row-why-detail">
                  One of {incident.jobs.length} jobs in this incident
                </span>
              ) : null}
              <button
                className="jx-row-why-fix"
                onClick={onShowDetail}
                type="button"
              >
                Full error
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  )
}

// ── page ─────────────────────────────────────────────────────────────────────

export function JobsPage() {
  const { hasCapability } = useCapabilities()
  const canManageWorkspace = hasCapability('manage_workspace')
  const [jobs, setJobs] = useState<JobRecord[]>([])
  const [queue, setQueue] = useState<QueueSnapshot | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [lastUpdatedAt, setLastUpdatedAt] = useState<number | null>(null)
  const [now, setNow] = useState(() => Date.now())

  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<JobFilterKey>('all')
  const [grouping, setGrouping] = useState<JobGrouping>(() => {
    const stored = readStored(prefKey('grouping'))
    return isJobGrouping(stored) ? stored : 'incident'
  })
  const [sort, setSort] = useState<JobSortKey>(() => {
    const stored = readStored(prefKey('sort'))
    return isJobSortKey(stored) ? stored : 'queued'
  })

  const [closedGroups, setClosedGroups] = useState<Set<string>>(new Set())
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const listRef = useRef<HTMLDivElement>(null)
  const [attentionDismissed, setAttentionDismissed] = useState(false)
  const [toast, setToast] = useState<string | null>(null)
  const [detailJob, setDetailJob] = useState<JobRecord | null>(null)
  const [pendingIncident, setPendingIncident] = useState<JobIncident | null>(null)

  const searchRef = useRef<HTMLInputElement>(null)
  const toastTimerRef = useRef<number | null>(null)
  const isMountedRef = useRef(true)

  useEffect(() => {
    isMountedRef.current = true
    return () => {
      isMountedRef.current = false
    }
  }, [])

  const showToast = useCallback((message: string) => {
    setToast(message)
    if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current)
    toastTimerRef.current = window.setTimeout(() => setToast(null), 2600)
  }, [])

  const load = useCallback(async () => {
    try {
      const [nextJobs, nextQueue] = await Promise.all([
        listJobs(),
        // The queue snapshot is a nicety; the list is the page. A failing
        // snapshot must not blank out the jobs.
        getQueueSnapshot().catch(() => null),
      ])
      if (!isMountedRef.current) return
      setJobs(nextJobs)
      setQueue(nextQueue)
      setErrorMessage(null)
      setLastUpdatedAt(Date.now())
    } catch (error) {
      if (!isMountedRef.current) return
      if (error instanceof JobsApiError && error.status === 403) {
        setErrorMessage('You do not have access to Jobs diagnostics.')
      } else {
        setErrorMessage(error instanceof Error ? error.message : 'Unable to load jobs.')
      }
    } finally {
      if (isMountedRef.current) setIsLoading(false)
    }
  }, [])

  useEffect(() => {
    // Deferred a tick so the first fetch doesn't setState synchronously
    // inside the effect body (same pattern the rest of the app uses).
    const timeoutId = window.setTimeout(() => void load(), 0)
    // Polls on a fixed interval, unconditionally. The old page only polled
    // while something was in_progress, so it froze silently at exactly the
    // moment a worker died — the one state you most need it to keep watching.
    const intervalId = window.setInterval(() => void load(), POLL_INTERVAL_MS)
    return () => {
      window.clearTimeout(timeoutId)
      window.clearInterval(intervalId)
    }
  }, [load])

  // Drives "updated N s ago", the heartbeat age and every relative timestamp.
  useEffect(() => {
    const tickId = window.setInterval(() => setNow(Date.now()), TICK_INTERVAL_MS)
    return () => window.clearInterval(tickId)
  }, [])

  useEffect(() => {
    return () => {
      if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current)
    }
  }, [])

  useEffect(() => writeStored(prefKey('grouping'), grouping), [grouping])
  useEffect(() => writeStored(prefKey('sort'), sort), [sort])

  const index = useMemo(
    () => buildJobIndex(jobs, { query, filter, grouping, sort, now }),
    [jobs, query, filter, grouping, sort, now],
  )

  // Groups start closed when the module says so (sweeps), unless the admin has
  // since toggled that group by hand.
  const [touchedGroups, setTouchedGroups] = useState<Set<string>>(new Set())
  const isGroupClosed = useCallback(
    (group: JobGroup) =>
      touchedGroups.has(group.key) ? closedGroups.has(group.key) : group.defaultClosed,
    [closedGroups, touchedGroups],
  )

  const health = workerHealth(queue, now)
  const attention = attentionSummary(index.incidents)
  const primaryBatch = retryBatch(attention?.incident)
  const incidentByFingerprint = useMemo(() => {
    const map = new Map<string, JobIncident>()
    for (const incident of index.incidents) map.set(incident.key, incident)
    return map
  }, [index.incidents])

  // One median per kind, computed once per render rather than per row — the
  // "Slow" escalation needs a baseline for every visible job's kind.
  const medians = useMemo(() => {
    const byKind = new Map<string, number | null>()
    for (const job of jobs) {
      if (byKind.has(job.job_type)) continue
      byKind.set(job.job_type, medianDurationForKind(jobs, job.job_type, now))
    }
    return byKind
  }, [jobs, now])

  function toggleGroup(key: string) {
    setTouchedGroups((current) => new Set(current).add(key))
    setClosedGroups((current) => {
      const next = new Set(current)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  function toggleExpanded(jobId: string) {
    setExpanded((current) => {
      const next = new Set(current)
      if (next.has(jobId)) next.delete(jobId)
      else next.add(jobId)
      return next
    })
  }

  async function handleRetry(job: JobRecord) {
    if (!canManageWorkspace || jobAction(job) !== 'retry') return
    const incident = job.error_fingerprint
      ? incidentByFingerprint.get(job.error_fingerprint)
      : undefined
    try {
      await retryJob(job.id)
      if (!isMountedRef.current) return
      showToast(
        incident
          ? `Re-queued — but ${incident.title.toLowerCase()}, so it will likely fail again`
          : `Re-running ${jobKindLabel(job.job_type)}`,
      )
      await load()
    } catch (error) {
      if (!isMountedRef.current) return
      showToast(error instanceof Error ? error.message : 'Unable to retry the job.')
    }
  }

  async function handleCancel(job: JobRecord) {
    if (!canManageWorkspace || jobAction(job) !== 'cancel') return
    try {
      await cancelJob(job.id)
      if (!isMountedRef.current) return
      showToast(`Cancelled ${jobKindLabel(job.job_type)}`)
      await load()
    } catch (error) {
      if (!isMountedRef.current) return
      showToast(error instanceof Error ? error.message : 'Unable to cancel the job.')
    }
  }

  async function handleBulkRetry(incident: JobIncident) {
    if (!canManageWorkspace) return
    setPendingIncident(null)
    try {
      const result = await retryJobs({ job_ids: incident.jobs.map((job) => job.id) })
      if (!isMountedRef.current) return
      const skipped = result.skipped.length
      showToast(
        `${result.retried.length} jobs re-queued${skipped ? `, ${skipped} skipped` : ''}`,
      )
      await load()
    } catch (error) {
      if (!isMountedRef.current) return
      showToast(error instanceof Error ? error.message : 'Unable to retry the incident.')
    }
  }

  async function handleCopyError(job: JobRecord) {
    if (job.error === null) return
    try {
      await navigator.clipboard.writeText(job.error)
      showToast('Full error copied to clipboard')
    } catch {
      showToast('Could not copy the error')
    }
  }

  function clearSearchAndFilters() {
    setQuery('')
    setFilter('all')
  }

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented || event.isComposing || event.metaKey || event.ctrlKey || event.altKey)
        return
      const focused = document.activeElement
      const inSearch = focused === searchRef.current

      if (event.key === '/' && !inSearch && !pendingIncident && !detailJob) {
        event.preventDefault()
        searchRef.current?.focus()
        return
      }
      if (event.key === 'Escape') {
        if (pendingIncident || detailJob) {
          setPendingIncident(null)
          setDetailJob(null)
          return
        }
        clearSearchAndFilters()
        searchRef.current?.blur()
        return
      }
      if (pendingIncident || detailJob) return
      const list = listRef.current
      if (!list || !(focused instanceof HTMLElement)) return
      // A poll or sort can put a different job at the old row index. Tie
      // every shortcut to the actual focused row, never its former position.
      const id = list.contains(focused) ? focused.dataset.jobId : undefined
      if (!id && !inSearch && focused !== document.body) return
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        const rows = Array.from(list.querySelectorAll<HTMLElement>('[data-job-id]'))
        if (!rows.length) return
        event.preventDefault()
        const next = rows.indexOf(focused) + (event.key === 'ArrowDown' ? 1 : -1)
        rows[Math.max(0, Math.min(rows.length - 1, next))].focus()
        return
      }
      if (!id || event.repeat) return
      const job = jobs.find((item) => item.id === id)
      if (!job) return

      if (event.key === 'r' && canManageWorkspace) void handleRetry(job)
      else if (event.key === 'R' && canManageWorkspace && jobAction(job) === 'retry') {
        const incident = job.error_fingerprint
          ? incidentByFingerprint.get(job.error_fingerprint)
          : undefined
        const batch = retryBatch(incident)
        if (batch) setPendingIncident(batch)
        else void handleRetry(job)
      } else if (event.key === 'c' || event.key === 'C') void handleCopyError(job)
      else if (event.key === 'g' || event.key === 'G') {
        const order = JOB_GROUPINGS
        setGrouping(order[(order.indexOf(grouping) + 1) % order.length])
      }
    }

    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  })

  const updatedLabel =
    lastUpdatedAt === null
      ? 'updating…'
      : `updated ${Math.max(0, Math.round((now - lastUpdatedAt) / 1000))} s ago`

  return (
    <main aria-label="Jobs page" className="jx-page">
      <header className="jx-head">
        <div className="jx-head-titles">
          <h1 className="jx-title">
            Jobs <span className="jx-title-count">{index.total}</span>
          </h1>
          <p className="jx-sub">
            {headlineSummary(jobs, queue, now)} · {updatedLabel}
          </p>
        </div>
        <div className="jx-head-acts">
          <span
            className={`jx-heart${health.tone === 'dead' ? ' jx-heart--dead' : ''}`}
            title={
              queue?.last_heartbeat_at
                ? `Last heartbeat ${formatAbsolute(queue.last_heartbeat_at)}`
                : undefined
            }
          >
            <span className="jx-heart-dot" />
            {health.label}
            {queue ? <> · depth <b>{queue.depth}</b></> : null}
          </span>
          {primaryBatch && canManageWorkspace ? (
            <Button variant="ghost"
              className="jx-btn jx-btn--brand"
              onClick={() => setPendingIncident(primaryBatch)}
              type="button"
            >
              <RetryIcon />
              Retry {primaryBatch.jobs.length} failed
            </Button>
          ) : null}
        </div>
      </header>

      {errorMessage ? (
        <div className="jx-error" role="alert">
          {errorMessage}
        </div>
      ) : null}

      <div className="jx-toolbar">
        <label className="jx-search">
          <SearchIcon />
          <input
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search job kind, pin, dataset, dashboard or error…"
            ref={searchRef}
            value={query}
          />
          <span className="jx-kbd">/</span>
        </label>

        <div className="jx-segs" role="group">
          {JOB_FILTERS.map((key) => (
            <button
              className={`jx-seg${filter === key ? ' is-active' : ''}`}
              key={key}
              onClick={() => setFilter(key)}
              type="button"
            >
              {key === 'attention' && index.counts.attention > 0 ? (
                <span className="jx-seg-dot" />
              ) : null}
              {FILTER_LABELS[key]} <span className="jx-seg-count">{index.counts[key]}</span>
            </button>
          ))}
        </div>

        <Select
          aria-label="Group jobs by"
          className="jx-group-select"
          size="compact"
          options={GROUPING_OPTIONS}
          onValueChange={(value) => {
            if (isJobGrouping(value)) setGrouping(value)
          }}
          value={grouping}
        />
      </div>

      {health.tone === 'dead' && jobs.length > 0 ? (
        <div className="jx-dead-banner" role="status">
          <span className="jx-attn-ico">
            <WarnIcon />
          </span>
          <div className="jx-attn-txt">
            <b>No worker has claimed a job recently</b>
            <p>
              {queue ? `${queue.depth} jobs are queued and ${queue.running} are still marked claimed. ` : ''}
              Nothing here will run until a worker comes back — retrying will not help.
            </p>
          </div>
        </div>
      ) : null}

      {attention && !attentionDismissed ? (
        <div className="jx-attn">
          <span className="jx-attn-ico">
            <WarnIcon />
          </span>
          <div className="jx-attn-txt">
            <b className="jx-attn-headline">{attention.title}</b>
            <p>
              {attention.body} Fixing the cause clears them all — retrying them now
              will just fail again.
            </p>
          </div>
          <Button variant="ghost"
            className="jx-btn"
            onClick={() => setDetailJob(attention.incident.jobs[0])}
            type="button"
          >
            See the error
          </Button>
          <Button variant="ghost"
            className="jx-ibtn"
            onClick={() => setAttentionDismissed(true)}
            title="Dismiss"
            type="button"
          >
            <svg {...iconProps} strokeWidth={2}>
              <path d="M18 6L6 18M6 6l12 12" />
            </svg>
          </Button>
        </div>
      ) : null}

      {/* Inside `.jx-list` on purpose: that's where `--jx-cols` is defined, so
          the header and every row share one column track definition. */}
      <div className="jx-list" ref={listRef}>
        <div className="jx-colhead">
          <span />
          {SORT_COLUMNS.map((column) => (
            <button
              className={`jx-ch${sort === column.key ? ' is-sorted' : ''}${
                column.key === 'attempts'
                  ? ' jx-cell-attempts'
                  : column.key === 'duration'
                    ? ' jx-cell-duration'
                    : ''
              }`}
              key={column.key}
              onClick={() => setSort(column.key)}
              type="button"
            >
              {column.label}
            </button>
          ))}
        </div>

        {isLoading ? (
          <div className="jx-loading">Loading jobs…</div>
        ) : index.visible.length === 0 ? (
          <EmptyState
            hasJobs={jobs.length > 0}
            filter={filter}
            onClear={clearSearchAndFilters}
            onShowAll={() => {
              setFilter('all')
              setQuery('')
            }}
            query={query}
          />
        ) : (
          index.groups.map((group) => {
            const closed = isGroupClosed(group)
            const batch = retryBatch(group.incident)
            return (
              <section
                className={`jx-grp${closed ? ' is-closed' : ''}`}
                key={group.key}
              >
                {group.label ? (
                  <div className="jx-grp-head">
                    <button
                      aria-expanded={!closed}
                      className="jx-grp-toggle"
                      onClick={() => toggleGroup(group.key)}
                      type="button"
                    >
                      <ChevronIcon />
                      <span
                        className={`jx-grp-ico${group.tone === 'attention' ? ' is-bad' : ''}`}
                      >
                        {group.incident ? <WarnIcon /> : <ClockIcon />}
                      </span>
                      <span className="jx-grp-name">{group.label}</span>
                      {group.tag ? (
                        <span
                          className={`jx-tag${group.tone === 'attention' ? ' is-bad' : ''}`}
                        >
                          {group.tag}
                        </span>
                      ) : null}
                      <span className="jx-grp-meta">{group.meta}</span>
                    </button>
                    {batch && canManageWorkspace ? (
                      <button
                        className="jx-grp-act"
                        onClick={() => setPendingIncident(batch)}
                        type="button"
                      >
                        Retry {batch.jobs.length === group.jobs.length ? 'all ' : ''}{batch.jobs.length}
                      </button>
                    ) : null}
                  </div>
                ) : null}

                {closed ? null : (
                  <div className="jx-grp-body">
                    {group.jobs.map((job) => (
                      <JobRow
                        canManage={canManageWorkspace}
                        incident={
                          job.error_fingerprint
                            ? (incidentByFingerprint.get(job.error_fingerprint) ?? null)
                            : null
                        }
                        isExpanded={expanded.has(job.id)}
                        job={job}
                        key={job.id}
                        median={medians.get(job.job_type) ?? null}
                        now={now}
                        onCancel={() => void handleCancel(job)}
                        onCopyError={() => void handleCopyError(job)}
                        onRetry={() => void handleRetry(job)}
                        onShowDetail={() => setDetailJob(job)}
                        onToggleError={() => toggleExpanded(job.id)}
                        query={query}
                      />
                    ))}
                  </div>
                )}
              </section>
            )
          })
        )}
      </div>

      {detailJob ? (
        <ErrorDetailDialog
          incident={
            detailJob.error_fingerprint
              ? (incidentByFingerprint.get(detailJob.error_fingerprint) ?? null)
              : null
          }
          job={detailJob}
          now={now}
          onClose={() => setDetailJob(null)}
          onCopy={() => void handleCopyError(detailJob)}
        />
      ) : null}

      {pendingIncident && canManageWorkspace ? (
        <BulkRetryDialog
          incident={pendingIncident}
          onCancel={() => setPendingIncident(null)}
          onConfirm={() => void handleBulkRetry(pendingIncident)}
        />
      ) : null}

      {toast ? (
        <div className="jx-toast" role="status">
          {toast}
        </div>
      ) : null}
    </main>
  )
}

function EmptyState({
  hasJobs,
  filter,
  query,
  onClear,
  onShowAll,
}: {
  hasJobs: boolean
  filter: JobFilterKey
  query: string
  onClear: () => void
  onShowAll: () => void
}) {
  // The healthy queue is a different message from an over-narrow filter: one
  // is good news, the other is a dead end.
  if (hasJobs && filter === 'attention' && query === '') {
    return (
      <div className="jx-empty">
        <div className="jx-empty-dot">
          <CheckIcon />
        </div>
        <h4>Nothing needs attention</h4>
        <p>
          Every job the queue has run recently succeeded, and nothing is waiting on
          a person.
        </p>
        <div className="jx-empty-acts">
          <Button variant="ghost" className="jx-btn" onClick={onShowAll} type="button">
            Show all activity
          </Button>
        </div>
      </div>
    )
  }

  return (
    <div className="jx-empty">
      <h4>Nothing matches {query ? `“${query}”` : 'this filter'}</h4>
      <p>
        Search covers job kinds, the pin, dataset or dashboard a job was working on,
        and the full error text.
      </p>
      <div className="jx-empty-acts">
        <Button variant="ghost" className="jx-btn" onClick={onClear} type="button">
          Clear search &amp; filters
        </Button>
      </div>
    </div>
  )
}

function ErrorDetailDialog({
  job,
  incident,
  now,
  onClose,
  onCopy,
}: {
  job: JobRecord
  incident: JobIncident | null
  now: number
  onClose: () => void
  onCopy: () => void
}) {
  const status = statusPresentation(job, now)
  return (
    <Dialog onOpenChange={(open) => !open && onClose()} open>
      <DialogContent className="jx-dialog">
        <DialogHeader>
          <DialogTitle>
            {jobKindLabel(job.job_type)}
            {job.subject ? ` · ${job.subject.label}` : ''}
          </DialogTitle>
          <DialogDescription className="jx-dialog-desc">
            Attempt {job.attempt} of {job.max_attempts} · {status.label}
            {incident ? ` · one of ${incident.jobs.length} jobs in this incident` : ''}
          </DialogDescription>
        </DialogHeader>
        <pre className="jx-err-block">{job.error ?? 'No error recorded.'}</pre>
        <DialogFooter>
          <Button variant="ghost" className="jx-btn" onClick={onClose} type="button">
            Close
          </Button>
          <Button variant="ghost" className="jx-btn" onClick={onCopy} type="button">
            Copy error
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function BulkRetryDialog({
  incident,
  onCancel,
  onConfirm,
}: {
  incident: JobIncident
  onCancel: () => void
  onConfirm: () => void
}) {
  return (
    <Dialog onOpenChange={(open) => !open && onCancel()} open>
      <DialogContent className="jx-dialog">
        <DialogHeader>
          <DialogTitle>Retry {incident.jobs.length} jobs?</DialogTitle>
          <DialogDescription className="jx-dialog-desc">
            These jobs failed for the same reason. Check that the cause is resolved
            before retrying. Jobs already waiting for an automatic retry stay in the queue.
          </DialogDescription>
        </DialogHeader>
        <div className="jx-blast">
          <div className="jx-blast-row">
            <WarnIcon />
            <span>
              <b>{incident.jobs.length}</b> jobs will re-enter the queue at attempt 1
            </span>
          </div>
          <div className="jx-blast-row">
            <WarnIcon />
            <span>{incident.subjectSummary}</span>
          </div>
        </div>
        <pre className="jx-err-block">{incident.error}</pre>
        <DialogFooter>
          <Button variant="ghost" className="jx-btn" onClick={onCancel} type="button">
            Cancel
          </Button>
          <Button variant="ghost" className="jx-btn" onClick={onConfirm} type="button">
            Retry anyway
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
