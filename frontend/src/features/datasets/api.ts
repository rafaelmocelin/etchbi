import type { ConnectionEngine } from '@/features/connections/connectionEngine'
import type { ModelSetup } from '@/components/ModelSetupHint'
import { authFetch, getActiveWorkspaceId } from '@/lib/auth'

export interface DatasetListItem {
  model_setup?: ModelSetup
  display_name?: string
  is_starter?: boolean
  engine?: ConnectionEngine
  id: string
  connection_id: string
  table_name: string
  schema_name: string
  connection_name: string
  configurator_state: string
  row_count: number | null
  has_drift: boolean
  is_sample: boolean
  column_count: number | null
  column_names: string[]
  dashboard_count: number
  pin_count: number
  /** Effective per-dataset grant, already combined with Workspace role. */
  can_chat: boolean
  /** ISO-8601 UTC timestamp, or null when the dataset has never been opened. */
  last_opened_at: string | null
}

export interface SharedDashboardListItem {
  id: string
  dataset_id: string
  title: string
  table_name: string
  visibility: 'private' | 'dataset' | 'workspace'
  version: number
}

export async function listDatasets(workspaceId: string): Promise<DatasetListItem[]> {
  const response = await authFetch(`/api/workspaces/${workspaceId}/datasets`)
  const text = await response.text()
  const body = text ? (JSON.parse(text) as unknown) : null
  if (!response.ok) {
    throw new Error(`Failed to load datasets: ${response.status}`)
  }
  return body as DatasetListItem[]
}

export async function listSharedDashboards(
  workspaceId: string,
): Promise<SharedDashboardListItem[]> {
  const response = await authFetch(`/api/workspaces/${workspaceId}/dashboards/shared`)
  const text = await response.text()
  const body = text ? (JSON.parse(text) as unknown) : null
  if (!response.ok) {
    throw new Error(`Failed to load shared dashboards: ${response.status}`)
  }
  return body as SharedDashboardListItem[]
}

export function workspacePath(): string {
  return `/api/workspaces/${getActiveWorkspaceId()}`
}

export async function provisionSampleDataset(
  workspaceId: string,
): Promise<{ dataset_id: string }> {
  const response = await authFetch(
    `/api/workspaces/${workspaceId}/sample-dataset`,
    { method: 'POST' },
  )
  const text = await response.text()
  const body = text ? (JSON.parse(text) as unknown) : null
  if (!response.ok) {
    const detail =
      typeof body === 'object' &&
      body !== null &&
      'detail' in body &&
      typeof body.detail === 'string'
        ? body.detail
        : `Failed to provision sample dataset: ${response.status}`
    throw new Error(detail)
  }
  return body as { dataset_id: string }
}
