import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'

import { DatasetSwitcherPopover } from '@/components/DatasetSwitcherPopover'
import * as datasetsApi from '@/features/datasets/api'
import { CapabilityProvider } from '@/lib/CapabilityContext'

vi.mock('@/features/datasets/api', () => ({
  listDatasets: vi.fn(),
  listSharedDashboards: vi.fn(),
  workspacePath: () => '/api/workspaces/ws-1',
}))

const DATASETS: datasetsApi.DatasetListItem[] = [
  {
    id: 'ds-1',
    connection_id: 'conn-1',
    table_name: 'orders',
    schema_name: 'public',
    connection_name: 'prod-db',
    configurator_state: 'ready',
    row_count: 10000,
    has_drift: false,
    is_sample: false,
    column_count: null,
    column_names: [],
    dashboard_count: 0,
    pin_count: 0,
    can_chat: true,
    last_opened_at: null,
  },
  {
    id: 'ds-2',
    connection_id: 'conn-1',
    table_name: 'users',
    schema_name: 'public',
    connection_name: 'prod-db',
    configurator_state: 'ready',
    row_count: 5000,
    has_drift: false,
    is_sample: false,
    column_count: null,
    column_names: [],
    dashboard_count: 0,
    pin_count: 0,
    can_chat: true,
    last_opened_at: null,
  },
]

function renderSwitcher(props: Partial<React.ComponentProps<typeof DatasetSwitcherPopover>> = {}) {
  return render(
    <MemoryRouter initialEntries={['/datasets/ds-1/chat']}>
      <Routes>
        <Route path="*" element={
          <CapabilityProvider session={null}>
            <DatasetSwitcherPopover
              datasetId="ds-1"
              datasetName="orders"
              schemaVersion="v2"
              {...props}
            />
            <LocationProbe />
          </CapabilityProvider>
        } />
      </Routes>
    </MemoryRouter>,
  )
}

function LocationProbe() {
  const location = useLocation()
  return location.pathname.endsWith('/reports') ? <span>Report destination</span> : null
}

describe('DatasetSwitcherPopover', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(datasetsApi.listDatasets).mockResolvedValue(DATASETS)
  })

  it('renders the chip button with dataset name and schema badge', () => {
    renderSwitcher()
    expect(screen.getByRole('button', { name: /active dataset: orders/i })).toBeInTheDocument()
    expect(screen.getByText('orders')).toBeInTheDocument()
    expect(screen.getByText('v2')).toBeInTheDocument()
  })

  it('opens the popover when the chip button is clicked', async () => {
    renderSwitcher()
    await userEvent.click(screen.getByRole('button', { name: /active dataset/i }))
    expect(await screen.findByRole('listbox', { name: /switch dataset/i })).toBeInTheDocument()
  })

  it('lists all workspace datasets in the popover', async () => {
    renderSwitcher()
    await userEvent.click(screen.getByRole('button', { name: /active dataset/i }))
    expect(await screen.findByRole('option', { name: /orders/i })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: /users/i })).toBeInTheDocument()
  })

  it('renders only the datasets returned by the filtered api response', async () => {
    vi.mocked(datasetsApi.listDatasets).mockResolvedValue([DATASETS[0]!])

    renderSwitcher()
    await userEvent.click(screen.getByRole('button', { name: /active dataset/i }))

    expect(await screen.findByRole('option', { name: /orders/i })).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: /users/i })).not.toBeInTheDocument()
  })

  it('shows an "All datasets" link in the popover', async () => {
    renderSwitcher()
    await userEvent.click(screen.getByRole('button', { name: /active dataset/i }))
    expect(await screen.findByRole('option', { name: /all datasets/i })).toBeInTheDocument()
  })

  it('marks the currently active dataset with aria-selected=true', async () => {
    renderSwitcher()
    await userEvent.click(screen.getByRole('button', { name: /active dataset/i }))
    const activeOption = await screen.findByRole('option', { name: /orders/i })
    expect(activeOption).toHaveAttribute('aria-selected', 'true')
    const inactiveOption = screen.getByRole('option', { name: /users/i })
    expect(inactiveOption).toHaveAttribute('aria-selected', 'false')
  })

  it('closes the popover after selecting a dataset', async () => {
    renderSwitcher()
    await userEvent.click(screen.getByRole('button', { name: /active dataset/i }))
    const usersOption = await screen.findByRole('option', { name: /users/i })
    await userEvent.click(usersOption)
    await waitFor(() => {
      expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
    })
  })

  it('routes a view-only Dataset to Dashboards instead of Chat', async () => {
    vi.mocked(datasetsApi.listDatasets).mockResolvedValue([
      { ...DATASETS[1]!, can_chat: false },
    ])
    renderSwitcher()

    await userEvent.click(screen.getByRole('button', { name: /active dataset/i }))
    await userEvent.click(await screen.findByRole('option', { name: /users/i }))

    expect(await screen.findByText('Report destination')).toBeInTheDocument()
  })

  it('fetches datasets once per open and passes workspaceId correctly', async () => {
    renderSwitcher()
    await userEvent.click(screen.getByRole('button', { name: /active dataset/i }))
    await screen.findByRole('listbox')
    expect(vi.mocked(datasetsApi.listDatasets)).toHaveBeenCalledWith('ws-1')
  })

  it('does not reuse stale Dataset grants while a reopened list is revalidating', async () => {
    renderSwitcher()
    const trigger = screen.getByRole('button', { name: /active dataset/i })

    await userEvent.click(trigger)
    expect(await screen.findByRole('option', { name: /users/i })).toBeInTheDocument()
    await userEvent.click(trigger)
    await waitFor(() => expect(screen.queryByRole('listbox')).not.toBeInTheDocument())

    vi.mocked(datasetsApi.listDatasets).mockReturnValue(new Promise(() => {}))
    await userEvent.click(trigger)
    expect(await screen.findByRole('listbox')).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: /users/i })).not.toBeInTheDocument()
    expect(screen.getByText('Loading…')).toBeInTheDocument()
  })
})
