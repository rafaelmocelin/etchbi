import { authFetch } from '@/lib/auth'

export interface FailureRateStatus {
  degraded: boolean
  reason: string | null
  attempt_count: number
  failure_count: number
}

export interface AuthoringPoolConnectionStatus {
  manager: string
  connection_id: string
  open_connections: number
  idle_connections: number
  in_use_connections: number
  min_connections: number | null
  max_connections: number | null
  availability: 'available' | 'saturated' | 'exhausted' | 'unknown'
}

export interface AuthoringPoolStatus {
  degraded: boolean
  availability: 'available' | 'saturated' | 'exhausted' | 'unknown'
  reason: string | null
  pools: AuthoringPoolConnectionStatus[]
}

export interface DegradedStatus {
  degraded: boolean
  reason: string | null
  failure_rate: FailureRateStatus
  authoring_pool: AuthoringPoolStatus
}

class HealthApiError extends Error {
  code: string

  constructor(code: string, message: string) {
    super(message)
    this.name = 'HealthApiError'
    this.code = code
  }
}

export async function getDegradedStatus(): Promise<DegradedStatus> {
  const response = await authFetch('/health/degraded')
  return readJson<DegradedStatus>(response)
}

async function readJson<T>(response: Response): Promise<T> {
  const text = await response.text()
  const body = text ? (JSON.parse(text) as unknown) : null

  if (!response.ok) {
    const message =
      typeof body === 'object' && body !== null && 'detail' in body && typeof body.detail === 'string'
        ? body.detail
        : `Request failed with status ${response.status}`
    const code =
      typeof body === 'object' && body !== null && 'code' in body && typeof body.code === 'string'
        ? body.code
        : 'HEALTH_API_ERROR'
    throw new HealthApiError(code, message)
  }

  return body as T
}
