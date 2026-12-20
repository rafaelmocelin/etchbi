import { authFetch, getActiveWorkspaceId } from '@/lib/auth'

import type { ConnectionHealthStatus } from '@/lib/connectionHealth'

import type { ConnectionEngine, DatabaseEngine, TlsFields } from './connectionEngine'

export type { ConnectionHealthStatus } from '@/lib/connectionHealth'

export type { ConnectionEngine, DatabaseEngine } from './connectionEngine'

export interface ConnectionSummary extends TlsFields {
  id: string
  workspace_id: string
  name: string
  host: string
  port: number
  database_name: string
  username: string
  engine?: ConnectionEngine
  /** Auto-provisioned by the sample-data flow; grouped and bulk-cleanable. */
  is_sample: boolean
  dataset_count: number
  dashboard_count: number
  /** ISO-8601 UTC, or null when nothing has ever queried through this connection. */
  last_query_at: string | null
  /** Last cached probe verdict, so the list paints without firing N probes. */
  health: ConnectionHealthStatus
  latency_ms: number | null
  checked_at: string | null
  server_version: string | null
  error_detail: string | null
}

export interface ConnectionTestResult {
  ok: boolean
  health: ConnectionHealthStatus
  latency_ms: number | null
  server_version: string | null
  is_read_only: boolean
  table_count: number | null
  /** Best-effort, sorted, capped at 12 by the backend probe — `[]` when
   * unknown. Never treat a missing/empty list as an error; just don't show a
   * schema list. */
  readable_schemas: string[]
  error_code: string | null
  error_detail: string | null
}

export interface CreateConnectionInput extends TlsFields {
  name: string
  host: string
  port: number
  database_name: string
  username: string
  password: string
  engine?: DatabaseEngine
}

/** Credential rotation — every field optional except the ones being changed. */
export interface UpdateConnectionInput extends TlsFields {
  name?: string
  host?: string
  port?: number
  database_name?: string
  username?: string
  password?: string
}

export interface SchemaRelation {
  schema_name: string
  relation_name: string
  kind: string
  row_estimate: number
}

/**
 * One dataset on a connection, with the freshness signals the detail page
 * needs to say *why* a row needs a human. `Blocked` is deliberately absent —
 * it is derived on the client from connection health, never stored, so one
 * outage can't be recorded six times.
 */
export interface ConnectionDatasetSummary {
  id: string
  schema_name: string
  table_name: string
  kind: string
  admin_only: boolean
  has_semantic_layer: boolean
  described_column_count: number
  /** From the stored profile; null when the relation has never been analyzed. */
  row_estimate: number | null
  /** ISO-8601 UTC — the newest pin refresh on this dataset. */
  last_refreshed_at: string | null
  drift_column_count: number
  drift_detected_at: string | null
  dashboard_count: number
  pin_count: number
  failed_pin_count: number
  /** Effective per-dataset grant, already combined with Workspace role. */
  can_chat: boolean
}

export interface ProbeBucket {
  /** ISO-8601 UTC start of the bucket. */
  start: string
  ok_count: number
  failed_count: number
}

/**
 * Cached probe results over a rolling window. `failing_since` and
 * `consecutive_failures` describe the current unbroken failure run and can
 * predate the bucketed window — a connection down for three days still
 * reports the true start, not the window edge.
 */
export interface ProbeHistory {
  window_hours: number
  buckets: ProbeBucket[]
  last_success_at: string | null
  failing_since: string | null
  consecutive_failures: number
  p50_latency_ms: number | null
  total_probes: number
}

export interface ConnectionActivityEvent {
  at: string
  tone: 'ok' | 'bad' | 'idle'
  headline: string
  detail: string
}

/**
 * Named `…Counts` because `connectionIndex.ts` already exports a
 * presentational `ConnectionBlastRadius`. This one is the server's counts;
 * that one is the index row's rendered summary.
 */
export interface ConnectionBlastRadiusCounts {
  dataset_count: number
  dashboard_count: number
  pin_count: number
  failed_pin_refresh_count: number
}

export interface ConnectionDetail {
  connection: ConnectionSummary
  datasets: ConnectionDatasetSummary[]
  probes: ProbeHistory
  activity: ConnectionActivityEvent[]
  blast_radius: ConnectionBlastRadiusCounts
  /** ISO-8601 UTC of the last credential rotation, from the audit log. */
  credentials_updated_at: string | null
  /** Null when the relation catalog has never been read for this connection. */
  relation_count: number | null
}

export interface RelationColumn {
  name: string
  data_type: string
  is_nullable: boolean
}

/**
 * Raw dependent counts, shared shape between the read-only removal-impact
 * endpoint and the `409 connection_has_dependents` body the DELETE guard
 * returns — both are `ConnectionRemovalImpact.as_payload()` on the backend,
 * so the frontend never re-derives these numbers from anything else.
 */
export interface ConnectionDependentCounts {
  dataset_count: number
  conversation_count: number
  pin_count: number
  dashboard_count: number
  active_job_count: number
}

/** The full removal-impact response — the counts above plus the connection
 * id and the server's own `has_dependents` verdict, so the frontend never
 * has to re-derive "is this blocked" from the individual counts. */
export interface ConnectionRemovalImpact extends ConnectionDependentCounts {
  connection_id: string
  has_dependents: boolean
}

export class ConnectionsApiError extends Error {
  code: string
  /**
   * The HTTP status, retained so callers can tell "this connection is gone"
   * (404) from "you may not look at it" (403) from "the request failed" (5xx).
   * Not every failure carries a typed `code` — a bare `HTTPException` has
   * none — so without the status a lapsed session or a dropped request would
   * render as "your database was deleted", which is the exact defect the
   * detail-page redesign set out to remove.
   */
  status: number
  /**
   * Present only on the `409 connection_has_dependents` shape the DELETE
   * guard returns (`detail` is an object there, not a string). `reason` is
   * the machine-readable discriminant; `dependents` is the exact counts, so
   * a caller can render the real blast radius from the *same* failure that
   * blocked the delete, instead of a second round-trip or a generic message.
   */
  reason?: string
  dependents?: ConnectionDependentCounts

  constructor(
    code: string,
    message: string,
    status: number,
    options?: { reason?: string; dependents?: ConnectionDependentCounts },
  ) {
    super(message)
    this.name = 'ConnectionsApiError'
    this.code = code
    this.status = status
    this.reason = options?.reason
    this.dependents = options?.dependents
  }
}

export async function listConnections(): Promise<ConnectionSummary[]> {
  const response = await authFetch(connectionsPath())
  return readJson<ConnectionSummary[]>(response)
}

export async function createConnection(
  input: CreateConnectionInput,
): Promise<ConnectionSummary> {
  const response = await authFetch(connectionsPath(), {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(input),
  })
  return readJson<ConnectionSummary>(response)
}

export async function updateConnection(
  connectionId: string,
  input: UpdateConnectionInput,
): Promise<ConnectionSummary> {
  const response = await authFetch(`${connectionsPath()}/${connectionId}`, {
    method: 'PATCH',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(input),
  })
  return readJson<ConnectionSummary>(response)
}

export async function deleteConnection(connectionId: string): Promise<void> {
  const response = await authFetch(`${connectionsPath()}/${connectionId}`, {
    method: 'DELETE',
  })
  if (!response.ok) {
    await readJson(response)
  }
}

/** Re-probe a stored connection. The result is cached onto the connection row. */
export async function testConnection(
  connectionId: string,
): Promise<ConnectionTestResult> {
  const response = await authFetch(`${connectionsPath()}/${connectionId}/test`, {
    method: 'POST',
  })
  return readJson<ConnectionTestResult>(response)
}

/** Probe unsaved credentials — the pre-save test step in the add dialog. */
export async function testConnectionDraft(
  input: CreateConnectionInput,
): Promise<ConnectionTestResult> {
  const response = await authFetch(`${connectionsPath()}/test`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(input),
  })
  return readJson<ConnectionTestResult>(response)
}

export async function fetchPrivilegeSnippet(input: {
  databaseName: string
  roleName: string
  existingReader?: boolean
  engine?: DatabaseEngine
}): Promise<string> {
  const params = new URLSearchParams({
    database_name: input.databaseName,
    role_name: input.roleName,
  })
  if (input.engine) params.set('engine', input.engine)
  if (input.existingReader) params.set('existing_reader', 'true')
  const response = await authFetch(
    `${connectionsPath()}/privilege-snippet?${params.toString()}`,
  )
  const body = await readJson<{ sql: string }>(response)
  return body.sql
}

/**
 * One connection plus everything the detail page renders. Replaces the old
 * `listConnections().find()`, which fetched the whole workspace to paint one
 * row and collapsed 403, 404 and a dropped request into "Connection not
 * found." Never opens a socket to the customer database, so it still answers
 * while the connection itself is down — which is the case the page is for.
 */
export async function getConnectionDetail(
  connectionId: string,
): Promise<ConnectionDetail> {
  const response = await authFetch(
    `${connectionsPath()}/${encodeURIComponent(connectionId)}`,
  )
  return readJson<ConnectionDetail>(response)
}

/**
 * Columns and types straight from the catalog — no profiling, no sampling.
 * Powers the relation peek so nobody queues a ~40s profiling job just to find
 * out what a table holds.
 */
export async function getRelationColumns(
  connectionId: string,
  schemaName: string,
  relationName: string,
): Promise<RelationColumn[]> {
  const response = await authFetch(
    `${connectionsPath()}/${encodeURIComponent(connectionId)}/schema/` +
      `${encodeURIComponent(schemaName)}/${encodeURIComponent(relationName)}`,
  )
  const body = await readJson<{ columns: RelationColumn[] }>(response)
  return body.columns
}

/**
 * Queue a refresh for every live pin on this connection, or on one dataset.
 * Returns the number of jobs queued — the worker does the actual refresh, so
 * the caller reports what was started, never a completion it can't observe.
 */
export async function refreshConnectionPins(
  connectionId: string,
  datasetId?: string,
): Promise<{ queued: number }> {
  const query = datasetId
    ? `?dataset_id=${encodeURIComponent(datasetId)}`
    : ''
  const response = await authFetch(
    `${connectionsPath()}/${encodeURIComponent(connectionId)}/refresh-pins${query}`,
    { method: 'POST' },
  )
  return readJson<{ queued: number }>(response)
}

/**
 * Read-only removal-impact preview — exact counts of what depends on this
 * Connection, from the same storage-derived computation the DELETE guard
 * uses to decide whether to reject the request. Never deletes anything.
 */
export async function getConnectionRemovalImpact(
  connectionId: string,
): Promise<ConnectionRemovalImpact> {
  const response = await authFetch(
    `${connectionsPath()}/${encodeURIComponent(connectionId)}/removal-impact`,
  )
  return readJson<ConnectionRemovalImpact>(response)
}

export async function getConnectionSchema(
  connectionId: string,
): Promise<SchemaRelation[]> {
  const response = await authFetch(`${connectionsPath()}/${connectionId}/schema`)
  return readJson<SchemaRelation[]>(response)
}

function connectionsPath(): string {
  return `/api/workspaces/${getActiveWorkspaceId()}/connections`
}

/** Narrows an unknown `detail.dependents` payload to the shape the removal
 * guard actually sends — five integer counts, nothing else (no credentials,
 * no DSN material ever belongs in this object). Anything short of that is
 * treated as absent rather than guessed at. */
function asDependentCounts(value: unknown): ConnectionDependentCounts | undefined {
  if (typeof value !== 'object' || value === null) return undefined
  const record = value as Record<string, unknown>
  const keys: (keyof ConnectionDependentCounts)[] = [
    'dataset_count',
    'conversation_count',
    'pin_count',
    'dashboard_count',
    'active_job_count',
  ]
  if (!keys.every((key) => typeof record[key] === 'number')) return undefined
  return {
    dataset_count: record.dataset_count as number,
    conversation_count: record.conversation_count as number,
    pin_count: record.pin_count as number,
    dashboard_count: record.dashboard_count as number,
    active_job_count: record.active_job_count as number,
  }
}

async function readJson<T>(response: Response): Promise<T> {
  const text = await response.text()
  const body = text ? (JSON.parse(text) as unknown) : null

  if (!response.ok) {
    const detail =
      typeof body === 'object' && body !== null && 'detail' in body
        ? (body as { detail: unknown }).detail
        : undefined

    // The DELETE removal guard sends `detail` as an object —
    // `{reason, message, dependents}` — not a string. Every other endpoint
    // still sends a plain string. Both are handled faithfully here; neither
    // regresses the other.
    let message = `Request failed with status ${response.status}`
    let reason: string | undefined
    let dependents: ConnectionDependentCounts | undefined

    if (typeof detail === 'string') {
      message = detail
    } else if (typeof detail === 'object' && detail !== null) {
      const detailRecord = detail as Record<string, unknown>
      if (typeof detailRecord.message === 'string') message = detailRecord.message
      if (typeof detailRecord.reason === 'string') reason = detailRecord.reason
      dependents = asDependentCounts(detailRecord.dependents)
    }

    const code =
      typeof body === 'object' &&
      body !== null &&
      'code' in body &&
      typeof (body as { code: unknown }).code === 'string'
        ? (body as { code: string }).code
        : 'ConnectionsApiError'
    throw new ConnectionsApiError(code, message, response.status, { reason, dependents })
  }

  return body as T
}
