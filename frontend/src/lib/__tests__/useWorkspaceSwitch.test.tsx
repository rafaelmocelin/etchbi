import { act, renderHook, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import type { AuthSession } from '@/features/auth/api'
import { AuthApiError } from '@/features/auth/api'
import * as authApi from '@/features/auth/api'
import * as auth from '@/lib/auth'
import * as datasetContextCache from '@/lib/datasetContextCache'
import * as sseClient from '@/lib/sseClient'
import { useWorkspaceSwitch } from '@/lib/useWorkspaceSwitch'

vi.mock('@/features/auth/api', async () => {
  const actual = await vi.importActual<typeof import('@/features/auth/api')>(
    '@/features/auth/api',
  )
  return {
    ...actual,
    switchWorkspace: vi.fn(),
  }
})

vi.mock('@/lib/auth', async () => {
  const actual = await vi.importActual<typeof import('@/lib/auth')>('@/lib/auth')
  return {
    ...actual,
    authFetch: vi.fn(),
    bumpAuthEpoch: vi.fn(actual.bumpAuthEpoch),
    setAuthenticatedSession: vi.fn(),
  }
})

vi.mock('@/lib/sseClient', async () => {
  const actual = await vi.importActual<typeof import('@/lib/sseClient')>('@/lib/sseClient')
  return {
    ...actual,
    abortAllSSEClients: vi.fn(),
  }
})

vi.mock('@/lib/datasetContextCache', async () => {
  const actual = await vi.importActual<typeof import('@/lib/datasetContextCache')>(
    '@/lib/datasetContextCache',
  )
  return {
    ...actual,
    clearDatasetContextCache: vi.fn(),
  }
})

const SESSION: AuthSession = {
  user_id: 'user-1',
  workspace_id: 'workspace-b',
  workspace_name: 'Workspace B',
  user_email: 'admin@example.com',
  role: 'admin',
  capabilities: ['view_dataset'],
  capabilities_version: 'v1',
}

function renderAt(path: string, onSessionRehydrated = vi.fn()) {
  return renderHook(() => useWorkspaceSwitch(onSessionRehydrated), {
    wrapper: ({ children }) => <MemoryRouter initialEntries={[path]}>{children}</MemoryRouter>,
  })
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('useWorkspaceSwitch', () => {
  it('switches successfully: rehydrates the session and blocks the follow-up abort/cache-clear/error state', async () => {
    vi.mocked(authApi.switchWorkspace).mockResolvedValue(SESSION)
    const onSessionRehydrated = vi.fn()

    const { result } = renderAt('/connections', onSessionRehydrated)

    let outcome: Awaited<ReturnType<typeof result.current.switchTo>> | undefined
    await act(async () => {
      outcome = await result.current.switchTo('workspace-b')
    })

    expect(outcome).toBe('switched')
    expect(authApi.switchWorkspace).toHaveBeenCalledWith('workspace-b')
    expect(auth.setAuthenticatedSession).toHaveBeenCalledWith(SESSION)
    expect(sseClient.abortAllSSEClients).toHaveBeenCalledTimes(1)
    expect(datasetContextCache.clearDatasetContextCache).toHaveBeenCalledTimes(1)
    expect(onSessionRehydrated).toHaveBeenCalledWith(SESSION)
    expect(result.current.error).toBeNull()
    expect(result.current.isSwitching).toBe(false)
  })

  it('blocks a duplicate submission — two rapid calls fire exactly one request', async () => {
    let resolveSwitch: (session: AuthSession) => void = () => {}
    vi.mocked(authApi.switchWorkspace).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveSwitch = resolve
        }),
    )

    const { result } = renderAt('/connections')

    let first!: ReturnType<typeof result.current.switchTo>
    let second!: ReturnType<typeof result.current.switchTo>
    act(() => {
      first = result.current.switchTo('workspace-b')
      second = result.current.switchTo('workspace-b')
    })

    expect(authApi.switchWorkspace).toHaveBeenCalledTimes(1)
    await expect(second).resolves.toBe('ignored')

    await act(async () => {
      resolveSwitch(SESSION)
      await Promise.all([first, second])
    })

    expect(authApi.switchWorkspace).toHaveBeenCalledTimes(1)
  })

  it('surfaces a rejected switch as a typed error and touches none of the teardown steps', async () => {
    vi.mocked(authApi.switchWorkspace).mockRejectedValue(
      new AuthApiError('membership_revoked', 'That workspace no longer includes you.', 403),
    )
    const onSessionRehydrated = vi.fn()

    const { result } = renderAt('/connections', onSessionRehydrated)

    let outcome: Awaited<ReturnType<typeof result.current.switchTo>> | undefined
    await act(async () => {
      outcome = await result.current.switchTo('workspace-b')
    })

    expect(outcome).toBe('rejected')
    await waitFor(() => {
      expect(result.current.error).toEqual({
        code: 'membership_revoked',
        message: 'That workspace no longer includes you.',
      })
    })
    expect(result.current.isSwitching).toBe(false)
    expect(auth.setAuthenticatedSession).not.toHaveBeenCalled()
    expect(sseClient.abortAllSSEClients).not.toHaveBeenCalled()
    expect(datasetContextCache.clearDatasetContextCache).not.toHaveBeenCalled()
    expect(onSessionRehydrated).not.toHaveBeenCalled()
  })

  it('clearError resets a previously surfaced error', async () => {
    vi.mocked(authApi.switchWorkspace).mockRejectedValue(
      new AuthApiError('workspace_unavailable', 'Workspace is gone.', 404),
    )
    const { result } = renderAt('/connections')

    await act(async () => {
      await result.current.switchTo('workspace-b')
    })
    expect(result.current.error).not.toBeNull()

    act(() => {
      result.current.clearError()
    })
    expect(result.current.error).toBeNull()
  })
})
