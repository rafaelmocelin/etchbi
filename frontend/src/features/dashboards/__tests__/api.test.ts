import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/auth', () => ({
  authFetch: vi.fn(),
  getActiveWorkspaceId: () => 'ws-1',
}))

import { authFetch } from '@/lib/auth'
import {
  DashboardsApiError,
  exportDashboardTileCsv,
  exportPublishedReportPdf,
  fetchTileData,
  getPublishReadiness,
  publishReport,
  restoreReportVersion,
  updateReading,
} from '@/features/dashboards/api'

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

describe('dashboards api — publish refusal parsing', () => {
  beforeEach(() => {
    vi.mocked(authFetch).mockReset()
  })

  // backend/api/routes/dashboards.py `publish`: a 422 refusal's `detail` is a
  // typed object `{code, message, tile_id?}`, not a plain string. Before this
  // fix `DashboardsApiError` only ever carried the call-site label
  // (`publishReport: 422`), so every refusal collapsed into one generic
  // message regardless of which blocker actually fired.
  it('carries the structured code, message, and tile id from a 422 refusal', async () => {
    vi.mocked(authFetch).mockResolvedValue(
      jsonResponse(422, {
        detail: {
          code: 'result_not_current',
          message: 'Revenue by day is showing a stale result.',
          tile_id: 'tile-7',
        },
      }),
    )

    let caught: unknown
    try {
      await publishReport('ws-1', 'dash-1', { expected_version: 3 })
    } catch (error) {
      caught = error
    }

    expect(caught).toBeInstanceOf(DashboardsApiError)
    const error = caught as DashboardsApiError
    expect(error.status).toBe(422)
    expect(error.code).toBe('result_not_current')
    expect(error.tileId).toBe('tile-7')
    expect(error.message).toBe('Revenue by day is showing a stale result.')
  })

  it('falls back to the generic label when detail is a plain string', async () => {
    vi.mocked(authFetch).mockResolvedValue(jsonResponse(404, { detail: 'Dashboard not found' }))

    await expect(publishReport('ws-1', 'dash-1', { expected_version: 1 })).rejects.toMatchObject({
      status: 404,
      code: null,
      tileId: null,
      message: 'publishReport: 404',
    })
  })

  it('falls back to the generic label when there is no detail at all', async () => {
    vi.mocked(authFetch).mockResolvedValue(jsonResponse(500, {}))

    await expect(publishReport('ws-1', 'dash-1', { expected_version: 1 })).rejects.toMatchObject({
      status: 500,
      code: null,
      message: 'publishReport: 500',
    })
  })

  it('sends acknowledge_source_outage alongside the other publish acknowledgements', async () => {
    vi.mocked(authFetch).mockResolvedValue(jsonResponse(200, { id: 'rv-1' }))

    await publishReport('ws-1', 'dash-1', {
      expected_version: 4,
      acknowledged_gap_keys: ['g1'],
      acknowledge_source_outage: true,
    })

    expect(authFetch).toHaveBeenCalledWith(
      '/api/workspaces/ws-1/dashboards/dash-1/publish',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          expected_version: 4,
          acknowledged_gap_keys: ['g1'],
          acknowledge_source_outage: true,
        }),
      }),
    )
  })
})

describe('getPublishReadiness', () => {
  beforeEach(() => {
    vi.mocked(authFetch).mockReset()
  })

  it('GETs the publish-readiness endpoint and returns the parsed body', async () => {
    const readiness = {
      dashboard_version: 5,
      can_publish: false,
      blockers: [],
      gaps: [],
      source_outage: { required: false, tile_ids: [], oldest_cached_at: null, max_age_seconds: 0 },
      published_version: 2,
      has_unpublished_changes: true,
      draft_changes: ['title'],
      recipe_changes: [],
    }
    vi.mocked(authFetch).mockResolvedValue(jsonResponse(200, readiness))

    const result = await getPublishReadiness('ws-1', 'dash-1')

    expect(authFetch).toHaveBeenCalledWith('/api/workspaces/ws-1/dashboards/dash-1/publish-readiness')
    expect(result).toEqual(readiness)
  })
})

describe('exportDashboardTileCsv', () => {
  beforeEach(() => {
    vi.mocked(authFetch).mockReset()
  })

  function csvResponse(): Response {
    return new Response('a,b\n1,2', {
      status: 200,
      headers: { 'content-disposition': 'attachment; filename="tile.csv"' },
    })
  }

  it('sends source=draft when requested', async () => {
    vi.mocked(authFetch).mockResolvedValue(csvResponse())

    await exportDashboardTileCsv(
      'ws-1',
      'dash-1',
      'tile-1',
      { filters: [] },
      { source: 'draft' },
    )

    const [url] = vi.mocked(authFetch).mock.calls[0]
    expect(String(url)).toContain('source=draft')
  })

  it('sends source=published when requested', async () => {
    vi.mocked(authFetch).mockResolvedValue(csvResponse())

    await exportDashboardTileCsv(
      'ws-1',
      'dash-1',
      'tile-1',
      { filters: [] },
      { source: 'published' },
    )

    const [url] = vi.mocked(authFetch).mock.calls[0]
    expect(String(url)).toContain('source=published')
  })

  it('omits the source param when none is given', async () => {
    vi.mocked(authFetch).mockResolvedValue(csvResponse())

    await exportDashboardTileCsv('ws-1', 'dash-1', 'tile-1', { filters: [] })

    const [url] = vi.mocked(authFetch).mock.calls[0]
    expect(String(url)).not.toContain('source=')
  })

  it('carries a share token and published source for a share-link CSV export', async () => {
    vi.mocked(authFetch).mockResolvedValue(csvResponse())

    await exportDashboardTileCsv(
      'ws-1',
      'dash-1',
      'tile-1',
      {
        filters: [{ column: 'region', kind: 'multi_select', values: ['NA'] }],
        dateRange: { preset: 'last_month', label: 'Last month' },
      },
      { source: 'published', shareToken: 'opaque-token' },
    )

    const url = new URL(String(vi.mocked(authFetch).mock.calls[0][0]), 'http://localhost')
    expect(url.searchParams.get('share_token')).toBe('opaque-token')
    expect(url.searchParams.get('source')).toBe('published')
    expect(url.searchParams.getAll('filters')).toEqual(['region:NA'])
    expect(url.searchParams.get('date_preset')).toBe('last_month')
  })

  it('carries a share token and current controls for a share-link PDF export', async () => {
    vi.mocked(authFetch).mockResolvedValue(csvResponse())

    await exportPublishedReportPdf(
      'ws-1',
      'dash-1',
      {
        filters: [{ column: 'region', kind: 'multi_select', values: ['NA'] }],
        dateRange: { preset: 'last_month', label: 'Last month' },
      },
      { shareToken: 'opaque-token' },
    )

    const url = new URL(String(vi.mocked(authFetch).mock.calls[0][0]), 'http://localhost')
    expect(url.searchParams.get('share_token')).toBe('opaque-token')
    expect(url.searchParams.getAll('filters')).toEqual(['region:NA'])
    expect(url.searchParams.get('date_preset')).toBe('last_month')
  })
})

describe('tile-data wire format', () => {
  beforeEach(() => {
    vi.mocked(authFetch).mockReset()
  })

  it('sends only filters and the period: no parameters, compare or breakdown', async () => {
    vi.mocked(authFetch).mockResolvedValue(jsonResponse(200, { applied_columns: [], not_affected_columns: [] }))

    await fetchTileData('ws-1', 'dash-1', 'tile-1', {
      filters: [{ column: 'squad', kind: 'multi_select', values: ['North Hub', 'South Hub'] }],
      dateRange: { preset: 'last_month', label: 'Last month' },
    })

    const url = String(vi.mocked(authFetch).mock.calls[0][0])
    const search = new URL(url, 'http://localhost').searchParams
    expect(search.getAll('filters')).toEqual(['squad:North Hub', 'squad:South Hub'])
    expect(search.get('date_preset')).toBe('last_month')
    for (const gone of ['parameters', 'compare_to', 'breakdown', 'breakdowns']) {
      expect(search.has(gone)).toBe(false)
    }
  })

  it('sends force_refresh only for an explicit tile-data refresh', async () => {
    vi.mocked(authFetch).mockResolvedValue(jsonResponse(200, { applied_columns: [], not_affected_columns: [] }))

    await fetchTileData('ws-1', 'dash-1', 'tile-1', {
      filters: [],
      forceRefresh: true,
    })

    const fetchUrl = new URL(String(vi.mocked(authFetch).mock.calls[0][0]), 'http://localhost')
    expect(fetchUrl.searchParams.get('force_refresh')).toBe('true')

    vi.mocked(authFetch).mockResolvedValue(
      new Response('csv', {
        status: 200,
        headers: { 'content-disposition': 'attachment; filename="tile.csv"' },
      }),
    )
    await exportDashboardTileCsv('ws-1', 'dash-1', 'tile-1', {
      filters: [],
      forceRefresh: true,
    })

    const exportUrl = new URL(String(vi.mocked(authFetch).mock.calls[1][0]), 'http://localhost')
    expect(exportUrl.searchParams.has('force_refresh')).toBe(false)
  })
})

describe('restoreReportVersion', () => {
  beforeEach(() => {
    vi.mocked(authFetch).mockReset()
  })

  it('returns the operation_id the restore was recorded as', async () => {
    vi.mocked(authFetch).mockResolvedValue(
      jsonResponse(200, {
        id: 'dash-1',
        workspace_id: 'ws-1',
        dataset_id: 'dataset-1',
        title: 'Q1 Revenue',
        visibility: 'dataset',
        layout: [],
        version: 4,
        soft_deleted_at: null,
        created_at: '2026-01-01T00:00:00Z',
        created_by: null,
        operation_id: 'op-99',
      }),
    )

    const result = await restoreReportVersion('ws-1', 'dash-1', 2, { expected_version: 3 })

    expect(result.operation_id).toBe('op-99')
    expect(authFetch).toHaveBeenCalledWith(
      '/api/workspaces/ws-1/dashboards/dash-1/versions/2/restore',
      expect.objectContaining({ method: 'POST' }),
    )
  })
})

describe('dashboards api — updateReading', () => {
  beforeEach(() => {
    vi.mocked(authFetch).mockReset()
  })

  it('posts the selection the tile-data request would send, in the same wire forms', async () => {
    vi.mocked(authFetch).mockResolvedValue(
      jsonResponse(200, {
        title: 'Sign-ups in July',
        reading: 'Sign-ups rose.',
        reading_label: {},
        operation_id: 'op-1',
      }),
    )

    const result = await updateReading('ws-1', 'dash-1', 'tile-1', {
      filters: [{ column: 'region', kind: 'multi_select', values: ['EU', 'US'] }],
      dateRange: { preset: 'custom', label: 'Custom', start: '2026-07-01', end: '2026-07-31' },
    })

    expect(result.operation_id).toBe('op-1')
    const [url, init] = vi.mocked(authFetch).mock.calls[0]
    expect(url).toBe('/api/workspaces/ws-1/dashboards/dash-1/tiles/tile-1/reading')
    expect(init?.method).toBe('POST')
    expect(JSON.parse(String(init?.body))).toEqual({
      filters: ['region:EU', 'region:US'],
      date_range: '2026-07-01:2026-07-31',
      date_preset: null,
    })
  })

  it('preserves an explicit fresh read alongside a grouping', async () => {
    vi.mocked(authFetch).mockResolvedValue(jsonResponse(200, {}))

    await updateReading('ws-1', 'dash-1', 'tile-1', {
      filters: [], forceRefresh: true,
    }, { breakdown: 'squad' })

    expect(JSON.parse(String(vi.mocked(authFetch).mock.calls[0][1]?.body))).toEqual({
      filters: [], date_range: null, date_preset: null, force_refresh: true, breakdown: 'squad',
    })
  })

  it('sends a preset as date_preset', async () => {
    vi.mocked(authFetch).mockResolvedValue(jsonResponse(200, {}))

    await updateReading('ws-1', 'dash-1', 'tile-1', {
      filters: [],
      dateRange: { preset: 'last_month', label: 'Last month' },
    })

    expect(JSON.parse(String(vi.mocked(authFetch).mock.calls[0][1]?.body))).toEqual({
      filters: [],
      date_range: null,
      date_preset: 'last_month',
    })
  })

  it('throws the server message on a refusal', async () => {
    vi.mocked(authFetch).mockResolvedValue(
      jsonResponse(409, { detail: 'Nothing to describe for this selection.' }),
    )

    await expect(
      updateReading('ws-1', 'dash-1', 'tile-1', { filters: [] }),
    ).rejects.toMatchObject({
      status: 409,
      message: 'Nothing to describe for this selection.',
    })
  })
})
