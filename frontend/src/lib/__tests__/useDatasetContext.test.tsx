import { act, renderHook, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import * as auth from '@/lib/auth'
import { getDatasetContextCache } from '@/lib/datasetContextCache'
import { _clearCache, ReportDatasetContext, useDatasetContext, useRouteDatasetId } from '@/lib/useDatasetContext'

vi.mock('@/lib/auth', () => ({
  authFetch: vi.fn(),
  getActiveWorkspaceId: vi.fn(() => 'workspace-1'),
}))

function wrapper(path: string) {
  return function Wrapper({ children }: { children: React.ReactNode }) {
    return <MemoryRouter initialEntries={[path]}>{children}</MemoryRouter>
  }
}

const datasetResponse = new Response(
  JSON.stringify({ table_name: 'orders', schema_version: 'v3', can_chat: false }),
  { status: 200 },
)
const driftResponse = new Response(
  JSON.stringify({ additive: [], modifying: [], destructive: [], checked_at: null }),
  { status: 200 },
)

beforeEach(() => {
  _clearCache()
  vi.resetAllMocks()
})

// ─── Cycle 1: tracer bullet ───────────────────────────────────────────────────

it('returns null when not on a dataset route', () => {
  const { result } = renderHook(() => useDatasetContext(), {
    wrapper: wrapper('/connections'),
  })
  expect(result.current).toBeNull()
})

// UX-007: the Not Found catch-all renders inside AppShell, whose sidebar calls
// this hook. `useMatch('/datasets/:datasetId/*')` happily matched an UNKNOWN
// sub-path, so landing on Not Found fired dataset detail, drift, pins and
// dashboards requests for whatever garbage sat in the URL. Caught by the
// browser journey's unhandled-request assertion.
it('does not hydrate dataset context on an unknown dataset sub-route', () => {
  const { result } = renderHook(() => useDatasetContext(), {
    wrapper: wrapper('/datasets/does-not-exist/nonsense'),
  })
  expect(result.current).toBeNull()
  expect(auth.authFetch).not.toHaveBeenCalled()
})

// ─── Cycle 2: returns data after fetch ────────────────────────────────────────

it.each([
  'reports/one?share_token=valid',
  'dashboards/one?share_token=valid',
  'reports/one?share_token=',
  'reports/one?share_token=one&share_token=two',
])('skips Dataset navigation and requests on a Report link at %s', (suffix) => {
  vi.mocked(auth.authFetch).mockResolvedValue(new Response(null, { status: 403 }))
  const { result } = renderHook(() => useDatasetContext(), {
    wrapper: wrapper('/datasets/ds-abc/' + suffix),
  })
  expect(result.current).toBeNull()
  expect(auth.authFetch).not.toHaveBeenCalled()
})

it.each(['reports/one', 'dashboards/one', 'reports/one?source=published'])(
  'keeps even cached Dataset details out of a pending or denied Report at %s',
  (suffix) => {
    getDatasetContextCache().set('ds-abc', { name: 'Prior title', schema_version: 'v2', canChat: true })
    vi.mocked(auth.authFetch).mockResolvedValue(new Response(null, { status: 403 }))
    const { result } = renderHook(() => useDatasetContext(), {
      wrapper: wrapper('/datasets/ds-abc/' + suffix),
    })
    expect(result.current).toBeNull()
    expect(auth.authFetch).not.toHaveBeenCalled()
  },
)

it.each([
  ['ds-abc', 'reports/one?source=published', true],
  ['ds-abc', 'dashboards/one', true],
  ['ds-other', 'reports/one', false],
  ['ds-abc', 'reports/one?share_token=link', false],
])('uses only matching Report metadata for %s at %s', (id, path, allowed) => {
  vi.mocked(auth.authFetch).mockResolvedValue(driftResponse.clone())
  const fresh = { datasetId: 'ds-abc', name: 'Orders', schema_version: 'v3', canChat: false }
  getDatasetContextCache().set('ds-abc', { name: 'Prior title', schema_version: 'v2', canChat: true })
  const { result } = renderHook(() => [useRouteDatasetId(), useDatasetContext()], {
    wrapper: ({ children }) => (
      <MemoryRouter initialEntries={['/datasets/' + id + '/' + path]}>
        <ReportDatasetContext.Provider value={[fresh, vi.fn()]}>
          {children}
        </ReportDatasetContext.Provider>
      </MemoryRouter>
    ),
  })
  expect(result.current).toEqual(allowed ? [id, { ...fresh, hasDrift: false }] : [null, null])
  expect(auth.authFetch).toHaveBeenCalledTimes(allowed ? 1 : 0)
  if (allowed) expect(auth.authFetch).toHaveBeenCalledWith(expect.stringMatching(/\/drift$/))
})

it('returns dataset context with name, schema version, and effective Chat grant after fetch resolves', async () => {
  vi.mocked(auth.authFetch)
    .mockResolvedValueOnce(datasetResponse.clone())
    .mockResolvedValueOnce(driftResponse.clone())

  const { result } = renderHook(() => useDatasetContext(), {
    wrapper: wrapper('/datasets/ds-abc/chat'),
  })

  expect(result.current?.datasetId).toBe('ds-abc')

  await waitFor(() => {
    expect(result.current?.name).toBe('orders')
    expect(result.current?.schema_version).toBe('v3')
    expect(result.current?.canChat).toBe(false)
  })
})

// ─── Cycle 3: caches by dataset id ───────────────────────────────────────────

it('does not re-fetch dataset metadata when re-rendering with the same dataset id', async () => {
  vi.mocked(auth.authFetch)
    .mockResolvedValueOnce(datasetResponse.clone())
    .mockResolvedValueOnce(driftResponse.clone())

  const { result, rerender } = renderHook(() => useDatasetContext(), {
    wrapper: wrapper('/datasets/ds-xyz/chat'),
  })

  await waitFor(() => expect(result.current?.name).toBe('orders'))

  rerender()
  rerender()

  // 1 dataset fetch + 1 drift fetch on initial mount; re-renders don't re-run effects
  expect(auth.authFetch).toHaveBeenCalledTimes(2)
})

it('does not repopulate the cache from a request that resolves after unmount and switch cleanup', async () => {
  let finishDataset!: (response: Response) => void
  const pendingDataset = new Promise<Response>((resolve) => {
    finishDataset = resolve
  })
  vi.mocked(auth.authFetch).mockImplementation((input) =>
    String(input).endsWith('/drift')
      ? Promise.resolve(driftResponse.clone())
      : pendingDataset,
  )

  const { unmount } = renderHook(() => useDatasetContext(), {
    wrapper: wrapper('/datasets/ds-stale/chat'),
  })
  unmount()
  _clearCache()

  await act(async () => {
    finishDataset(datasetResponse.clone())
    await pendingDataset
  })

  expect(getDatasetContextCache().has('ds-stale')).toBe(false)
})

// ─── hasDrift: true when drift report has entries ────────────────────────────

it('sets hasDrift true when drift report has modifying entries', async () => {
  vi.mocked(auth.authFetch)
    .mockResolvedValueOnce(datasetResponse.clone())
    .mockResolvedValueOnce(
      new Response(
        JSON.stringify({ additive: [], modifying: ['col_a'], destructive: [], checked_at: null }),
        { status: 200 },
      ),
    )

  const { result } = renderHook(() => useDatasetContext(), {
    wrapper: wrapper('/datasets/ds-drift/chat'),
  })

  await waitFor(() => {
    expect(result.current?.hasDrift).toBe(true)
  })
})

it('sets hasDrift false when drift report is empty', async () => {
  vi.mocked(auth.authFetch)
    .mockResolvedValueOnce(datasetResponse.clone())
    .mockResolvedValueOnce(driftResponse.clone())

  const { result } = renderHook(() => useDatasetContext(), {
    wrapper: wrapper('/datasets/ds-clean/chat'),
  })

  await waitFor(() => {
    expect(result.current?.hasDrift).toBe(false)
  })
})

it('swallows non-ok drift responses and leaves hasDrift false', async () => {
  vi.mocked(auth.authFetch)
    .mockResolvedValueOnce(datasetResponse.clone())
    .mockResolvedValueOnce(new Response('Forbidden', { status: 403 }))

  const { result } = renderHook(() => useDatasetContext(), {
    wrapper: wrapper('/datasets/ds-forbidden/chat'),
  })

  await waitFor(() => {
    expect(result.current?.name).toBe('orders')
    expect(result.current?.hasDrift).toBe(false)
  })
})
