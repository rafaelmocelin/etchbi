/**
 * First-run setup (C-2 contract). The setup endpoints are public: they run before
 * any session exists. `createSetup` returns the same session body as login,
 * and the server sets the session cookie on that response.
 */
import { z } from 'zod'

import type { AuthSession } from '@/features/auth/api'
import { listDashboards } from '@/features/dashboards/api'
import { listDatasets } from '@/features/datasets/api'

/** After login, only consider the provisioned starter, never a similarly named Dataset. */
export async function findSampleReport(workspaceId: string, signal: AbortSignal) {
  const starter = (await listDatasets(workspaceId)).find((dataset) => dataset.is_starter)
  if (!starter || signal.aborted) return null
  const reports = await listDashboards(workspaceId, starter.id)
  const report = reports.find(
    (item) => item.dataset_id === starter.id && item.title === 'Sample performance report',
  )
  return report ? { datasetId: starter.id, dashboardId: report.id } : null
}

export const SetupStatusSchema = z.object({
  needs_setup: z.boolean(),
})

export type SetupStatus = z.infer<typeof SetupStatusSchema>

const AuthSessionBodySchema = z.object({
  user_id: z.string(),
  workspace_id: z.string(),
  user_email: z.string(),
  workspace_name: z.string(),
  role: z.string(),
  capabilities: z.array(z.string()),
  capabilities_version: z.string(),
})

export interface SetupRequest {
  workspace_name: string
  display_name: string
  email: string
  password: string
}

export class SetupApiError extends Error {
  readonly status: number
  /** The server's own error text, or null when the body carried none. */
  readonly detail: string | null

  constructor(status: number, detail: string | null) {
    super(detail ?? `Request failed with status ${status}`)
    this.name = 'SetupApiError'
    this.status = status
    this.detail = detail
  }
}

export async function getSetupStatus(): Promise<SetupStatus> {
  const response = await fetch('/api/setup/status', {
    credentials: 'include',
  })
  const body = await readBody(response)
  if (!response.ok) {
    throw new SetupApiError(response.status, detailText(body))
  }
  return SetupStatusSchema.parse(body)
}

export async function createSetup(request: SetupRequest): Promise<AuthSession> {
  const response = await fetch('/api/setup', {
    method: 'POST',
    credentials: 'include',
    headers: {
      'content-type': 'application/json',
    },
    body: JSON.stringify(request),
  })
  const body = await readBody(response)
  if (!response.ok) {
    throw new SetupApiError(response.status, detailText(body))
  }
  return AuthSessionBodySchema.parse(body)
}

async function readBody(response: Response): Promise<unknown> {
  const text = await response.text()
  if (text === '') return null
  try {
    return JSON.parse(text) as unknown
  } catch {
    // A non-JSON body (for example a proxy error page) carries no server text.
    return null
  }
}

/**
 * FastAPI reports a string `detail` for handled errors, and a list of
 * `{ msg }` objects for request validation (422). Both are server text; any
 * other shape yields null so the page shows its own fallback copy.
 */
function detailText(body: unknown): string | null {
  if (typeof body !== 'object' || body === null || !('detail' in body)) return null
  const detail = body.detail
  if (typeof detail === 'string') return detail.trim() === '' ? null : detail
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item: unknown) =>
        typeof item === 'object' &&
        item !== null &&
        'msg' in item &&
        typeof item.msg === 'string'
          ? item.msg
          : null,
      )
      .filter((message): message is string => message !== null && message !== '')
    return messages.length > 0 ? messages.join(' ') : null
  }
  return null
}
