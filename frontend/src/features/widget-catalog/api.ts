import { authFetch, getActiveWorkspaceId } from '@/lib/auth'
import type { WidgetSpec } from '@/lib/widgetSpecs'

export class WidgetCatalogApiError extends Error {
  status: number
  code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'WidgetCatalogApiError'
    this.status = status
    this.code = code
  }
}

export async function getWidgetCatalogSamples(): Promise<WidgetSpec[]> {
  const response = await authFetch(`${workspacePath()}/widget-catalog`)
  return readJson<WidgetSpec[]>(response)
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

    throw new WidgetCatalogApiError(response.status, code, message)
  }

  return body as T
}
