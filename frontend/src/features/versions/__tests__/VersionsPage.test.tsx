import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import { VersionsPage } from '@/features/versions/VersionsPage'
import * as versionsApi from '@/features/versions/api'

vi.mock('@/features/versions/api', async () => {
  const actual = await vi.importActual<typeof import('@/features/versions/api')>(
    '@/features/versions/api',
  )
  return {
    ...actual,
    getVersions: vi.fn(),
  }
})

function makeResponse(
  overrides: Partial<versionsApi.VersionsResponse> = {},
): versionsApi.VersionsResponse {
  return {
    skills: [
      { role: 'analytics-viz', current_version: 2, available_versions: [1, 2] },
      { role: 'configurator', current_version: 1, available_versions: [1] },
      { role: 'dashboard-planner', current_version: 1, available_versions: [1] },
    ],
    widget_catalog: {
      catalog_version: 'v1',
      widgets: [
        { widget: 'prose', version: 1 },
        { widget: 'ranked_breakdown', version: 1 },
        { widget: 'single_number', version: 1 },
        { widget: 'tabular', version: 1 },
        { widget: 'time_trend', version: 1 },
      ],
    },
    current_pin_skill_version: 'analytics-viz/v2',
    stale_pins: [],
    ...overrides,
  }
}

describe('VersionsPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
  })

  it('lists stale pins read-only, with no regeneration action', async () => {
    vi.mocked(versionsApi.getVersions).mockResolvedValue(
      makeResponse({
        stale_pins: [
          {
            pin_id: 'abc-123',
            dataset_id: 'ds-1',
            dataset_name: 'orders',
            title: 'Revenue last 30d',
            skill_version: 'analytics-viz/v1',
          },
        ],
      }),
    )

    render(
      <MemoryRouter>
        <VersionsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Revenue last 30d')).toBeInTheDocument()
    expect(screen.queryAllByRole('button', { name: /regenerate/i })).toHaveLength(0)
  })

  it('renders skill roles and widget catalog when loaded', async () => {
    vi.mocked(versionsApi.getVersions).mockResolvedValue(makeResponse())

    render(
      <MemoryRouter>
        <VersionsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText('analytics-viz')).toBeInTheDocument()
    expect(screen.getByText('configurator')).toBeInTheDocument()
    expect(screen.getByText('dashboard-planner')).toBeInTheDocument()

    // at least one v2 badge (analytics-viz current version)
    expect(screen.getByText('v2')).toBeInTheDocument()
    // widget catalog section heading includes the catalog version
    expect(screen.getByText('Widget catalog')).toBeInTheDocument()

    expect(screen.getByText('prose')).toBeInTheDocument()
    expect(screen.getByText('single_number')).toBeInTheDocument()
    expect(screen.getByText('tabular')).toBeInTheDocument()
  })

  it('renders the "all on latest" empty state when stale_pins is empty', async () => {
    vi.mocked(versionsApi.getVersions).mockResolvedValue(makeResponse())

    render(
      <MemoryRouter>
        <VersionsPage />
      </MemoryRouter>,
    )

    expect(
      await screen.findByTestId('all-on-latest'),
    ).toBeInTheDocument()
    expect(screen.getByTestId('all-on-latest').textContent).toContain(
      'analytics-viz/v2',
    )
  })

  it('renders stale pins table when stale_pins is non-empty', async () => {
    vi.mocked(versionsApi.getVersions).mockResolvedValue(
      makeResponse({
        stale_pins: [
          {
            pin_id: 'abc-123',
            dataset_id: 'ds-1',
            dataset_name: 'orders',
            title: 'Revenue last 30d',
            skill_version: 'analytics-viz/v1',
          },
        ],
      }),
    )

    render(
      <MemoryRouter>
        <VersionsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Revenue last 30d')).toBeInTheDocument()
    expect(screen.getByText('orders')).toBeInTheDocument()
    expect(screen.getByText('analytics-viz/v1')).toBeInTheDocument()
    expect(screen.queryByTestId('all-on-latest')).not.toBeInTheDocument()
  })

  it('shows a capability-neutral access message on a 403', async () => {
    vi.mocked(versionsApi.getVersions).mockRejectedValue(
      new versionsApi.VersionsApiError(403, 'FORBIDDEN', 'Forbidden'),
    )

    render(
      <MemoryRouter>
        <VersionsPage />
      </MemoryRouter>,
    )

    expect(
      await screen.findByText('You do not have access to version diagnostics.'),
    ).toBeInTheDocument()
  })
})
