import { authFetch, getActiveWorkspaceId } from '@/lib/auth'

export interface SkillVersionInfo {
  role: string
  current_version: number
  available_versions: number[]
}

export interface WidgetVersionInfo {
  widget: string
  version: number
}

export interface WidgetCatalogInfo {
  catalog_version: string
  widgets: WidgetVersionInfo[]
}

export interface StalePinInfo {
  pin_id: string
  dataset_id: string
  dataset_name: string
  title: string
  skill_version: string
}

export interface VersionsResponse {
  skills: SkillVersionInfo[]
  widget_catalog: WidgetCatalogInfo
  current_pin_skill_version: string
  stale_pins: StalePinInfo[]
}

export class VersionsApiError extends Error {
  status: number
  code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'VersionsApiError'
    this.status = status
    this.code = code
  }
}

export async function getVersions(): Promise<VersionsResponse> {
  const response = await authFetch(`${workspacePath()}/admin/versions`)
  return readJson<VersionsResponse>(response)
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

    throw new VersionsApiError(response.status, code, message)
  }

  return body as T
}
