import { authFetch, getActiveWorkspaceId } from '@/lib/auth'

/**
 * `pending` and `retrying` are both the queue's `pending` state: `retrying` is a
 * job that already crashed at least once and is backing off, `pending` is one
 * that has never run. The old page collapsed both into one amber chip, which is
 * the single most misleading thing on it — see the Jobs redesign comp §01.
 */
export type JobStatus =
  | 'pending'
  | 'retrying'
  | 'in_progress'
  | 'complete'
  | 'failed'
  | 'cancelled'

/** Exactly what the server's `_subject_ref` can emit. It previously also
 * declared 'connection' and 'workspace'; no job kind produced either, so the
 * destination resolver carried a branch that could never run. */
export type JobSubjectType = 'pin' | 'dataset' | 'dashboard'

export interface JobSubject {
  type: JobSubjectType
  /** Null when the target row was deleted after the job was enqueued. */
  id: string | null
  label: string
  /** The subject's parent Dataset (UX-007 Slice B). Pins and Dashboards are
   * only reachable through their Dataset, so a canonical destination cannot be
   * built without it. Null for subjects with no parent Dataset, and for targets
   * that have since been deleted. */
  dataset_id?: string | null
}

export interface JobRecord {
  id: string
  job_type: string
  status: JobStatus
  created_at: string
  started_at: string | null
  completed_at: string | null
  /** When the queue will next pick this job up — drives "Retrying · in 2 m". */
  run_after: string | null
  attempt: number
  max_attempts: number
  /** Admin-initiated retries, counted separately so they never burn an attempt. */
  manual_retries: number
  error: string | null
  /** Exception class name, e.g. `ConnectionDoesNotExistError`. */
  error_code: string | null
  /** Stable hash of the normalised error — jobs sharing one are one incident. */
  error_fingerprint: string | null
  /** The pin / dataset / dashboard the job was working on, resolved to a name. */
  subject: JobSubject | null
  /** Scheduler bookkeeping (`schedule_*`, `purge_soft_deletes`). */
  is_sweep: boolean
}

export interface QueueWorker {
  id: string
  last_seen_at: string
  claimed: number
}

export interface QueueSnapshot {
  /** Jobs in `pending` — waiting for a worker, including those backing off. */
  depth: number
  running: number
  oldest_pending_age_s: number | null
  workers: QueueWorker[]
  /** False when no worker has checked in inside the liveness window. */
  worker_online: boolean
  last_heartbeat_at: string | null
  checked_at: string
}

export interface BulkRetrySkip {
  job_id: string
  reason: string
}

export interface BulkRetryResult {
  retried: JobRecord[]
  skipped: BulkRetrySkip[]
}

export class JobsApiError extends Error {
  status: number
  code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'JobsApiError'
    this.status = status
    this.code = code
  }
}

export async function listJobs(): Promise<JobRecord[]> {
  const response = await authFetch(`${workspacePath()}/admin/jobs`)
  return readJson<JobRecord[]>(response)
}

export async function getQueueSnapshot(): Promise<QueueSnapshot> {
  const response = await authFetch(`${workspacePath()}/admin/queue`)
  return readJson<QueueSnapshot>(response)
}

export async function retryJob(jobId: string): Promise<JobRecord> {
  const response = await authFetch(`${workspacePath()}/admin/jobs/${jobId}/retry`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({}),
  })
  return readJson<JobRecord>(response)
}

export async function retryJobs(request: {
  job_ids?: string[]
  error_fingerprint?: string
}): Promise<BulkRetryResult> {
  const response = await authFetch(`${workspacePath()}/admin/jobs/retry`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(request),
  })
  return readJson<BulkRetryResult>(response)
}

export async function cancelJob(jobId: string): Promise<JobRecord> {
  const response = await authFetch(`${workspacePath()}/admin/jobs/${jobId}/cancel`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({}),
  })
  return readJson<JobRecord>(response)
}

function workspacePath(): string {
  return `/api/workspaces/${getActiveWorkspaceId()}`
}

async function readJson<T>(response: Response): Promise<T> {
  const text = await response.text()
  const body = text ? (JSON.parse(text) as unknown) : null

  if (!response.ok) {
    const message =
      typeof body === 'object' &&
      body !== null &&
      'detail' in body &&
      typeof body.detail === 'string'
        ? body.detail
        : `Request failed with status ${response.status}`
    const code =
      typeof body === 'object' &&
      body !== null &&
      'code' in body &&
      typeof body.code === 'string'
        ? body.code
        : `HTTP_${response.status}`

    throw new JobsApiError(response.status, code, message)
  }

  return body as T
}
