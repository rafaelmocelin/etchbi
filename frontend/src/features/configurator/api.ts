import type { ModelSetup } from '@/components/ModelSetupHint'
import type { ConnectionEngine } from '@/features/connections/connectionEngine'
import { authFetch, getActiveWorkspaceId } from '@/lib/auth'

import type { ConnectionHealthStatus } from '@/lib/connectionHealth'

export type { ConnectionHealthStatus } from '@/lib/connectionHealth'

export interface ConnectionSummary {
  model_setup?: ModelSetup
  id: string
  workspace_id: string
  engine?: ConnectionEngine
  name: string
  host: string
  port: number
  database_name: string
  username: string
  is_sample: boolean
  dataset_count: number
  health: ConnectionHealthStatus
  latency_ms: number | null
  error_detail: string | null
}

export interface TableReference {
  schema_name: string
  table_name: string
  kind: 'table' | 'view'
  /** `GREATEST(reltuples, 0)` from pg_class; null when unknown (incl. reltuples -1). */
  row_estimate: number | null
  /** A live Dataset already built on this connection + relation, if any. */
  existing_dataset_id: string | null
  /** Configurator FSM of that Dataset; null when no live Dataset exists. */
  existing_configurator_state: string | null
}

export interface RelationColumn {
  name: string
  data_type: string
}

export interface RelationPreview {
  schema_name: string
  table_name: string
  kind: 'table' | 'view'
  row_estimate: number | null
  columns: RelationColumn[]
  /** At most 5 rows, JSON-safe values. */
  sample_rows: Array<Record<string, unknown>>
  existing_dataset_id: string | null
  existing_configurator_state: string | null
}

export interface DatasetRecord {
  model_setup?: ModelSetup
  id: string
  workspace_id: string
  connection_id: string
  schema_name: string
  table_name: string
  kind: 'table' | 'view'
  profiling: Record<string, unknown>
  semantic_layer: Record<string, unknown>
  quality_score: number | null
  starter_questions: string[] | null
  schema_version: string
  configurator_state: string
}

export interface DatasetDraftInput {
  connection_id: string
  schema_name: string
  table_name: string
  kind: 'table' | 'view'
}

class ConfiguratorApiError extends Error {
  code: string

  constructor(code: string, message: string) {
    super(message)
    this.name = 'ConfiguratorApiError'
    this.code = code
  }
}

export class ModelSetupRequiredError extends Error {
  readonly setup: ModelSetup

  constructor(setup: ModelSetup) {
    super('Set up a model before configuring this Dataset.')
    this.name = 'ModelSetupRequiredError'
    this.setup = setup
  }
}

export class DatasetExistsError extends Error {
  existingDatasetId: string | null

  constructor(existingDatasetId: string | null) {
    super('Dataset already exists for this connection and table')
    this.name = 'DatasetExistsError'
    this.existingDatasetId = existingDatasetId
  }
}

export class ConfiguratorAlreadyRunningError extends Error {
  constructor() {
    super('Configurator session already running for this dataset')
    this.name = 'ConfiguratorAlreadyRunningError'
  }
}

export async function listConnections(): Promise<ConnectionSummary[]> {
  const response = await authFetch(connectionsPath())
  return readJson<ConnectionSummary[]>(response)
}

export async function listTables(connectionId: string, signal?: AbortSignal): Promise<TableReference[]> {
  const response = await authFetch(
    `${connectionsPath()}/${connectionId}/list-tables`,
    { method: 'POST', signal },
  )
  return readJson<TableReference[]>(response)
}

/**
 * Schema + a real sample so step 2 can show what a table actually is before
 * committing to profile it. Same safety harness as `list_tables` (30s
 * statement timeout, row cap); at most 5 sample rows.
 */
export async function previewRelation(
  connectionId: string,
  schemaName: string,
  tableName: string,
): Promise<RelationPreview> {
  const response = await authFetch(
    `${connectionsPath()}/${connectionId}/preview-relation`,
    {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ schema_name: schemaName, table_name: tableName }),
    },
  )
  return readJson<RelationPreview>(response)
}

export async function createDataset(
  input: DatasetDraftInput,
): Promise<DatasetRecord> {
  const response = await authFetch(datasetsPath(), {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ ...input, for_configuration: true }),
  })
  return readJson<DatasetRecord>(response)
}

export async function getDataset(datasetId: string): Promise<DatasetRecord> {
  const response = await authFetch(datasetApiPath(datasetId))
  return readJson<DatasetRecord>(response)
}

export async function startConfigurator(datasetId: string): Promise<void> {
  const response = await authFetch(configuratorPath(datasetId, 'start'), {
    method: 'POST',
  })
  await readJson<{ dataset_id: string; status: string }>(response)
}

export async function postAnswer(
  datasetId: string,
  answer: string,
  questionId: string,
  answerId?: string,
): Promise<void> {
  const response = await authFetch(configuratorPath(datasetId, 'answer'), {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({
      answer,
      question_id: questionId,
      ...(answerId ? { answer_id: answerId } : {}),
    }),
  })
  await readJson<{ status: string }>(response)
}

export async function finalizeConfigurator(datasetId: string): Promise<void> {
  const response = await authFetch(configuratorPath(datasetId, 'finalize'), {
    method: 'POST',
  })
  await readJson<{ status: string }>(response)
}

export interface ConfiguratorSessionSnapshot {
  session: {
    status: string
    last_error: string | null
    resumable_state: {
      next_question_id: string | null
    }
  }
  events: Array<{
    event: {
      event_type: string
      question_id?: string
      answer_id?: string
      prompt?: string
      options?: string[]
      value?: unknown
    }
  }>
}

export async function getConfiguratorSession(
  datasetId: string,
): Promise<ConfiguratorSessionSnapshot> {
  const response = await authFetch(configuratorPath(datasetId, 'session'))
  return readJson<ConfiguratorSessionSnapshot>(response)
}

export function configuratorMessagesPath(datasetId: string): string {
  return configuratorPath(datasetId, 'messages')
}

export function datasetApiPath(datasetId: string): string {
  return `${datasetsPath()}/${datasetId}`
}

function workspacePath(): string {
  return `/api/workspaces/${getActiveWorkspaceId()}`
}

function connectionsPath(): string {
  return `${workspacePath()}/connections`
}

function datasetsPath(): string {
  return `${workspacePath()}/datasets`
}

function configuratorPath(datasetId: string, action: string): string {
  return `${datasetsPath()}/${datasetId}/configurator/${action}`
}

async function readJson<T>(response: Response): Promise<T> {
  const text = await response.text()
  let body: unknown = null
  if (text) {
    try {
      body = JSON.parse(text) as unknown
    } catch {
      body = null
    }
  }

  if (!response.ok) {
    if (
      response.status === 409 &&
      typeof body === 'object' &&
      body !== null &&
      'detail' in body &&
      typeof body.detail === 'string' &&
      /already (running|resuming)/i.test(body.detail)
    ) {
      throw new ConfiguratorAlreadyRunningError()
    }

    if (
      response.status === 409 &&
      typeof body === 'object' &&
      body !== null &&
      'detail' in body &&
      typeof body.detail === 'object' &&
      body.detail !== null
    ) {
      const detail = body.detail
      if ('model_setup' in detail &&
          (detail.model_setup === 'workspace' || detail.model_setup === 'installation')) {
        throw new ModelSetupRequiredError(detail.model_setup)
      }
      if ('existing_dataset_id' in detail) {
        throw new DatasetExistsError(
          typeof detail.existing_dataset_id === 'string' ? detail.existing_dataset_id : null,
        )
      }
    }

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
        : 'ConfiguratorApiError'
    throw new ConfiguratorApiError(code, message)
  }

  return body as T
}
