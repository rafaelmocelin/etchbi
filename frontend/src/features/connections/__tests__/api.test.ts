import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/auth', () => ({
  authFetch: vi.fn(),
  getActiveWorkspaceId: () => 'ws-1',
}))

import { authFetch } from '@/lib/auth'
import {
  ConnectionsApiError,
  deleteConnection,
  getConnectionRemovalImpact,
} from '@/features/connections/api'

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

describe('connections api — readJson error parsing', () => {
  beforeEach(() => {
    vi.mocked(authFetch).mockReset()
  })

  // This is the exact shape the DELETE removal guard sends
  // (backend/api/routes/connections.py `delete_connection`): `detail` is an
  // OBJECT, not a string. Before the fix, `readJson` only ever looked at
  // `typeof body.detail === 'string'`, so an object `detail` fell through to
  // the generic `Request failed with status ${status}` — the exact defect
  // this suite guards against.
  it('surfaces the structured message, reason, and dependents from an object `detail` (409 guard)', async () => {
    const dependentsPayload = {
      dataset_count: 2,
      conversation_count: 5,
      pin_count: 3,
      dashboard_count: 1,
      active_job_count: 0,
    }
    vi.mocked(authFetch).mockResolvedValue(
      jsonResponse(409, {
        detail: {
          reason: 'connection_has_dependents',
          message:
            'This connection has dependent Datasets, Conversations, Pins, Dashboards, or active jobs and cannot be removed.',
          dependents: dependentsPayload,
        },
      }),
    )

    let caught: unknown
    try {
      await deleteConnection('conn-1')
    } catch (error) {
      caught = error
    }

    expect(caught).toBeInstanceOf(ConnectionsApiError)
    const error = caught as InstanceType<typeof ConnectionsApiError>
    // Never the developer-facing fallback string.
    expect(error.message).not.toBe('Request failed with status 409')
    expect(error).toMatchObject({
      message:
        'This connection has dependent Datasets, Conversations, Pins, Dashboards, or active jobs and cannot be removed.',
      status: 409,
      reason: 'connection_has_dependents',
      dependents: dependentsPayload,
    })
  })

  it('still behaves exactly as before when `detail` is a plain string (every other caller)', async () => {
    vi.mocked(authFetch).mockResolvedValue(jsonResponse(404, { detail: 'Connection not found for workspace' }))

    await expect(deleteConnection('conn-1')).rejects.toMatchObject({
      message: 'Connection not found for workspace',
      status: 404,
      reason: undefined,
      dependents: undefined,
    })
  })

  it('falls back to the generic message when there is no detail at all', async () => {
    vi.mocked(authFetch).mockResolvedValue(jsonResponse(500, {}))

    await expect(deleteConnection('conn-1')).rejects.toMatchObject({
      message: 'Request failed with status 500',
      status: 500,
    })
  })

  it('fetches the read-only removal-impact endpoint and returns exact counts', async () => {
    vi.mocked(authFetch).mockResolvedValue(
      jsonResponse(200, {
        connection_id: 'conn-1',
        dataset_count: 2,
        conversation_count: 5,
        pin_count: 3,
        dashboard_count: 1,
        active_job_count: 0,
        has_dependents: true,
      }),
    )

    const impact = await getConnectionRemovalImpact('conn-1')

    expect(impact).toEqual({
      connection_id: 'conn-1',
      dataset_count: 2,
      conversation_count: 5,
      pin_count: 3,
      dashboard_count: 1,
      active_job_count: 0,
      has_dependents: true,
    })
    expect(vi.mocked(authFetch).mock.calls.at(-1)?.[0]).toContain(
      '/connections/conn-1/removal-impact',
    )
  })
})
