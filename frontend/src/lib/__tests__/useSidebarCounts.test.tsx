import { renderHook, waitFor } from '@testing-library/react'

import * as auth from '@/lib/auth'
import { useSidebarCounts } from '@/lib/useSidebarCounts'
import type { CapabilityString } from '@/lib/capabilities'

vi.mock('@/lib/auth', () => ({
  authFetch: vi.fn(),
  getActiveWorkspaceId: vi.fn(() => 'workspace-1'),
}))

function makeListResponse(items: unknown[]) {
  return new Response(JSON.stringify(items), { status: 200 })
}

/** Grants every capability — the shape most tests want so they exercise the
 * counting logic itself, not the suppression policy. */
const allowAll = (): boolean => true

function only(...granted: CapabilityString[]) {
  return (capability: CapabilityString) => granted.includes(capability)
}

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(auth.authFetch).mockResolvedValue(new Response('[]', { status: 200 }))
})

it('returns zero counts initially', () => {
  const { result } = renderHook(() => useSidebarCounts('ds-1', allowAll))
  expect(result.current).toEqual({ conversations: 0, pins: 0, dashboards: 0 })
})

it('returns zero counts when datasetId is null', () => {
  const { result } = renderHook(() => useSidebarCounts(null, allowAll))
  expect(result.current).toEqual({ conversations: 0, pins: 0, dashboards: 0 })
  expect(auth.authFetch).not.toHaveBeenCalled()
})

it('fetches counts from all three endpoints and returns lengths', async () => {
  vi.mocked(auth.authFetch)
    .mockResolvedValueOnce(makeListResponse([{}, {}, {}]))     // conversations
    .mockResolvedValueOnce(makeListResponse([{}, {}]))         // pins
    .mockResolvedValueOnce(makeListResponse([{}, {}, {}, {}])) // dashboards

  const { result } = renderHook(() => useSidebarCounts('ds-1', allowAll))

  await waitFor(() => {
    expect(result.current).toEqual({ conversations: 3, pins: 2, dashboards: 4 })
  })
})

it('returns zero for an endpoint that fails', async () => {
  vi.mocked(auth.authFetch)
    .mockResolvedValueOnce(makeListResponse([{}, {}]))            // conversations ok
    .mockResolvedValueOnce(new Response('', { status: 500 }))    // pins fail
    .mockResolvedValueOnce(makeListResponse([{}]))               // dashboards ok

  const { result } = renderHook(() => useSidebarCounts('ds-1', allowAll))

  await waitFor(() => {
    expect(result.current.conversations).toBe(2)
    expect(result.current.pins).toBe(0)
    expect(result.current.dashboards).toBe(1)
  })
})

it('fetches again when datasetId changes', async () => {
  vi.mocked(auth.authFetch)
    .mockResolvedValue(makeListResponse([]))

  const { rerender } = renderHook(
    ({ id }: { id: string | null }) => useSidebarCounts(id, allowAll),
    { initialProps: { id: 'ds-1' } },
  )

  await waitFor(() => expect(auth.authFetch).toHaveBeenCalledTimes(3))

  rerender({ id: 'ds-2' })

  await waitFor(() => expect(auth.authFetch).toHaveBeenCalledTimes(6))
})

// ─── UX-006 Slice B — request suppression ──────────────────────────────────
//
// The "surprise 403" finding is precisely this: firing a request the caller
// already knows will be denied. A capability-gated count must never call
// authFetch at all when the capability is absent — not call it and discard
// the result.

describe('capability-gated request suppression', () => {
  it('never calls authFetch for conversations/pins when chat_dataset and pin_create are both absent (Viewer)', async () => {
    vi.mocked(auth.authFetch).mockResolvedValueOnce(makeListResponse([{}, {}])) // dashboards only

    const { result } = renderHook(() => useSidebarCounts('ds-1', only('dashboard_view')))

    await waitFor(() => {
      expect(result.current.dashboards).toBe(2)
    })

    expect(auth.authFetch).toHaveBeenCalledTimes(1)
    const [url] = vi.mocked(auth.authFetch).mock.calls[0]
    expect(String(url)).toContain('/dashboards')
    expect(result.current).toEqual({ conversations: 0, pins: 0, dashboards: 2 })
  })

  it('calls authFetch for conversations/pins/dashboards when all three capabilities are granted (Member/Admin)', async () => {
    vi.mocked(auth.authFetch).mockResolvedValue(makeListResponse([]))

    renderHook(() =>
      useSidebarCounts('ds-1', only('chat_dataset', 'pin_create', 'dashboard_view')),
    )

    await waitFor(() => expect(auth.authFetch).toHaveBeenCalledTimes(3))
  })

  it('suppresses only the denied endpoint, not the granted ones', async () => {
    vi.mocked(auth.authFetch)
      .mockResolvedValueOnce(makeListResponse([{}])) // conversations
      .mockResolvedValueOnce(makeListResponse([{}, {}])) // dashboards

    const { result } = renderHook(() =>
      useSidebarCounts('ds-1', only('chat_dataset', 'dashboard_view')),
    )

    await waitFor(() => {
      expect(result.current).toEqual({ conversations: 1, pins: 0, dashboards: 2 })
    })
    expect(auth.authFetch).toHaveBeenCalledTimes(2)
  })
})
