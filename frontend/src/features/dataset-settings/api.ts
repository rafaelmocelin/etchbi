import type { ConnectionEngine } from '@/features/connections/connectionEngine'
import type { ModelSetup } from '@/components/ModelSetupHint'
import type { FileSource } from '@/features/imports/importModel'
import { authFetch, getActiveWorkspaceId } from '@/lib/auth'

export interface ProfilingColumn {
  name: string
  data_type: string
  nullable_fraction: number
  n_distinct: number
  top_values: string[]
  min_value: string | null
  max_value: string | null
}

export interface ProfilingData {
  row_count: number
  column_count: number
  profiled_at: string
  columns: ProfilingColumn[]
  sample_rows: Array<Record<string, string | number | boolean | null>>
}

export interface DatasetSettingsRecord {
  model_setup?: ModelSetup
  engine?: ConnectionEngine
  file_source?: FileSource | null
  id: string
  workspace_id: string
  connection_id: string
  schema_name: string
  display_name?: string
  table_name: string
  kind: 'table' | 'view'
  profiling: ProfilingData | Record<string, never>
  semantic_layer: Record<string, unknown>
  quality_score: number | null
  starter_questions: string[] | null
  schema_version: string
  configurator_state: string
  can_view_trace: boolean
  can_edit_semantic_layer: boolean
  can_chat: boolean
  can_manage_access: boolean
  dataset_refresh_paused: boolean
}

export type DatasetAccessRole = 'admin' | 'member' | 'viewer'

export interface DatasetAccessMember {
  id: string
  email: string
  display_name: string
  role: DatasetAccessRole
  can_view: boolean
  can_chat: boolean
}

export interface DatasetSettingsResponse {
  dataset: DatasetSettingsRecord
  etag: string
}

export class DatasetSettingsApiError extends Error {
  status: number
  code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'DatasetSettingsApiError'
    this.status = status
    this.code = code
  }
}

export async function getDatasetSettings(
  datasetId: string,
): Promise<DatasetSettingsResponse> {
  const response = await authFetch(datasetPath(datasetId))
  const dataset = await readJson<DatasetSettingsRecord>(response)
  return {
    dataset,
    etag: readEtag(response),
  }
}

export interface DriftReport {
  additive: string[]
  modifying: string[]
  destructive: string[]
  checked_at: string | null
}

export async function getDrift(datasetId: string): Promise<DriftReport> {
  const response = await authFetch(`${datasetPath(datasetId)}/drift`)
  return readJson<DriftReport>(response)
}

export async function checkDrift(datasetId: string): Promise<DriftReport> {
  const response = await authFetch(`${datasetPath(datasetId)}/drift/check`, { method: 'POST' })
  return readJson<DriftReport>(response)
}

function reviewQuery(checkedAt: string | null) {
  return checkedAt ? `?checked_at=${encodeURIComponent(checkedAt)}` : ''
}

export async function dismissDrift(
  datasetId: string,
  column: string,
  change_type: string,
  checkedAt: string | null,
): Promise<DatasetSettingsRecord> {
  const response = await authFetch(`${datasetPath(datasetId)}/drift/dismiss${reviewQuery(checkedAt)}`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ column, change_type }),
  })
  return readJson<DatasetSettingsRecord>(response)
}

export async function acceptDrift(datasetId: string, checkedAt: string | null): Promise<DatasetSettingsRecord> {
  const response = await authFetch(`${datasetPath(datasetId)}/drift/accept${reviewQuery(checkedAt)}`, {
    method: 'POST',
  })
  return readJson<DatasetSettingsRecord>(response)
}

export interface DatasetSchemaColumn {
  name: string
  data_type: string
  is_nullable: boolean
  column_default: string | null
}

export async function getDatasetSchema(
  datasetId: string,
): Promise<DatasetSchemaColumn[]> {
  const response = await authFetch(`${datasetPath(datasetId)}/schema`)
  return readJson<DatasetSchemaColumn[]>(response)
}

export async function patchSemanticLayer(
  datasetId: string,
  patch: Record<string, unknown>,
  etag: string,
): Promise<DatasetSettingsResponse> {
  const response = await authFetch(`${datasetPath(datasetId)}/semantic-layer`, {
    method: 'PATCH',
    headers: {
      'content-type': 'application/json',
      'if-match': etag,
    },
    body: JSON.stringify(patch),
  })
  const dataset = await readJson<DatasetSettingsRecord>(response)
  return {
    dataset,
    etag: readEtag(response),
  }
}

export async function listDatasetAccess(
  datasetId: string,
): Promise<DatasetAccessMember[]> {
  const response = await authFetch(`${datasetPath(datasetId)}/access`)
  return readJson<DatasetAccessMember[]>(response)
}

export async function setDatasetAccess(
  datasetId: string,
  userId: string,
  access: Pick<DatasetAccessMember, 'can_view' | 'can_chat'>,
): Promise<DatasetAccessMember> {
  const response = await authFetch(`${datasetPath(datasetId)}/access/${userId}`, {
    method: 'PUT',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(access),
  })
  return readJson<DatasetAccessMember>(response)
}

export async function revokeDatasetAccess(
  datasetId: string,
  userId: string,
): Promise<void> {
  const response = await authFetch(`${datasetPath(datasetId)}/access/${userId}`, {
    method: 'DELETE',
  })
  if (!response.ok) {
    await readJson(response)
  }
}

function workspacePath(): string {
  return `/api/workspaces/${getActiveWorkspaceId()}`
}

function datasetPath(datasetId: string): string {
  return `${workspacePath()}/datasets/${datasetId}`
}

function readEtag(response: Response): string {
  const etag = response.headers.get('etag')
  if (!etag) {
    throw new DatasetSettingsApiError(
      response.status,
      'MissingEtag',
      'Response missing semantic-layer version token.',
    )
  }
  return etag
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
    throw new DatasetSettingsApiError(response.status, code, message)
  }

  return body as T
}
