import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import {
  createMemoryRouter,
  MemoryRouter,
  RouterProvider,
  useLocation,
} from 'react-router-dom'

import widgetFixtures from '../../../../../shared/widget-fixtures.json'

import { WidgetSpecSchema, type WidgetSpec } from '@/lib/widgetSpecs'

import { WidgetCatalogPage } from '@/features/widget-catalog/WidgetCatalogPage'
import * as widgetCatalogApi from '@/features/widget-catalog/api'

vi.mock('@/features/widget-catalog/api', async () => {
  const actual = await vi.importActual<
    typeof import('@/features/widget-catalog/api')
  >('@/features/widget-catalog/api')

  return {
    ...actual,
    getWidgetCatalogSamples: vi.fn(),
  }
})

function catalogSamples(): WidgetSpec[] {
  const seenWidgets = new Set<string>()
  const samples: WidgetSpec[] = []

  for (const fixture of widgetFixtures.valid) {
    if (seenWidgets.has(fixture.widget)) {
      continue
    }
    seenWidgets.add(fixture.widget)
    const parsed = WidgetSpecSchema.safeParse(fixture.spec)
    if (parsed.success) {
      samples.push(parsed.data)
    }
  }

  return samples
}

const WIDGET_CATALOG_ENTRY = {
  pathname: '/admin/widget-catalog',
  search: '?from=diagnostics',
  hash: '#preview',
  state: { source: 'admin-diagnostics' },
}

function LocationProbe({ testId }: { testId: string }) {
  const location = useLocation()

  return (
    <output data-testid={testId}>
      {JSON.stringify({
        pathname: location.pathname,
        search: location.search,
        hash: location.hash,
        state: location.state,
      })}
    </output>
  )
}

beforeAll(() => {
  class ResizeObserverMock {
    observe() {}
    unobserve() {}
    disconnect() {}
  }

  Object.defineProperty(window, 'ResizeObserver', {
    configurable: true,
    writable: true,
    value: ResizeObserverMock,
  })

  Object.defineProperty(SVGElement.prototype, 'getBBox', {
    configurable: true,
    value: () => ({
      x: 0,
      y: 0,
      width: 0,
      height: 0,
    }),
  })
})

describe('WidgetCatalogPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(widgetCatalogApi.getWidgetCatalogSamples).mockResolvedValue(
      catalogSamples(),
    )
  })

  it('renders every widget type at sm and lg sizes', async () => {
    render(
      <MemoryRouter>
        <WidgetCatalogPage />
      </MemoryRouter>,
    )

    expect(await screen.findAllByText('Revenue increased week over week.')).toHaveLength(2)
    expect(screen.getAllByText('Net revenue')).toHaveLength(2)
    expect(screen.getAllByRole('heading', { name: 'Daily active users' })).toHaveLength(2)
    expect(screen.getAllByRole('heading', { name: 'Revenue by region' })).toHaveLength(2)
    expect(screen.getAllByRole('heading', { name: 'Top customers' })).toHaveLength(2)
    expect(
      screen.getAllByRole('heading', { name: 'Operators by sitemap' }),
    ).toHaveLength(2)
    expect(screen.getAllByRole('heading', { name: 'Revenue performance' })).toHaveLength(2)
    expect(screen.getAllByText('SM')).toHaveLength(7)
    expect(screen.getAllByText('LG')).toHaveLength(7)
  })

  it('pushes Back to connections without carrying catalog query, hash, or state', async () => {
    const router = createMemoryRouter(
      [
        { path: '/previous', element: <LocationProbe testId="previous-route" /> },
        { path: '/admin/widget-catalog', element: <WidgetCatalogPage /> },
        { path: '/connections', element: <LocationProbe testId="connections-route" /> },
      ],
      {
        initialEntries: [
          { pathname: '/previous', state: { source: 'workspace-menu' } },
          WIDGET_CATALOG_ENTRY,
        ],
        initialIndex: 1,
      },
    )

    render(<RouterProvider router={router} />)

    const link = await screen.findByRole('link', { name: /back to connections/i })
    expect(link).toHaveAttribute('href', '/connections')
    await userEvent.click(link)

    expect(router.state.location).toMatchObject({
      pathname: '/connections',
      search: '',
      hash: '',
      state: null,
    })
    expect(screen.getByTestId('connections-route')).toHaveTextContent(
      JSON.stringify({ pathname: '/connections', search: '', hash: '', state: null }),
    )

    await act(async () => {
      await router.navigate(-1)
    })

    expect(router.state.location).toMatchObject(WIDGET_CATALOG_ENTRY)
    expect(screen.getByRole('link', { name: /back to connections/i })).toBeInTheDocument()
  })

  it('renders a pasted valid widget spec inline', async () => {
    render(
      <MemoryRouter>
        <WidgetCatalogPage />
      </MemoryRouter>,
    )

    const specText = JSON.stringify(
      widgetFixtures.valid.find(
        (fixture) => fixture.name === 'single_number_without_comparison',
      )?.spec,
      null,
      2,
    )

    const textarea = await screen.findByLabelText('Paste spec JSON')

    await userEvent.clear(textarea)
    await userEvent.click(textarea)
    await userEvent.paste(specText)

    expect(await screen.findByText('Active customers')).toBeInTheDocument()
    expect(screen.getByText('8.21K')).toBeInTheDocument()
  })

  it('shows formatted validation errors for an invalid pasted spec', async () => {
    render(
      <MemoryRouter>
        <WidgetCatalogPage />
      </MemoryRouter>,
    )

    const invalidSpecText = JSON.stringify(
      widgetFixtures.invalid.find(
        (fixture) => fixture.name === 'single_number_missing_value',
      )?.spec,
      null,
      2,
    )
    const textarea = await screen.findByLabelText('Paste spec JSON')

    await userEvent.clear(textarea)
    await userEvent.click(textarea)
    await userEvent.paste(invalidSpecText)

    expect(await screen.findByRole('alert')).toHaveTextContent('value')
    expect(screen.getByText('Paste a widget spec to render a live preview.')).toBeInTheDocument()
  })

  it('shows an admin-only message when the catalog API returns 403', async () => {
    vi.mocked(widgetCatalogApi.getWidgetCatalogSamples).mockRejectedValueOnce(
      new widgetCatalogApi.WidgetCatalogApiError(
        403,
        'PermissionDenied',
        'Missing capability: manage_datasets',
      ),
    )

    render(
      <MemoryRouter>
        <WidgetCatalogPage />
      </MemoryRouter>,
    )

    expect(
      await screen.findByText('Widget catalog is restricted to workspace admins.'),
    ).toBeInTheDocument()
  })
})
