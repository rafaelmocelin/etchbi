import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'

import { CommandPalette } from '@/components/CommandPalette'
import * as chatApi from '@/features/chat/api'
import * as dashboardsApi from '@/features/dashboards/api'
import * as datasetsApi from '@/features/datasets/api'
import * as pinsApi from '@/features/pins/api'
import type { CapabilityString } from '@/lib/capabilities'
import * as capabilityContext from '@/lib/useCapabilities'

vi.mock('@/lib/auth', () => ({
  getActiveWorkspaceId: vi.fn(() => 'ws-1'),
}))

vi.mock('@/features/datasets/api', () => ({
  listDatasets: vi.fn(),
  listSharedDashboards: vi.fn(),
}))

vi.mock('@/features/chat/api', () => ({
  listConversations: vi.fn(),
}))

vi.mock('@/features/pins/api', () => ({
  listPins: vi.fn(),
}))

vi.mock('@/features/dashboards/api', () => ({
  listDashboards: vi.fn(),
}))

vi.mock('@/lib/useCapabilities', () => ({
  useCapabilities: vi.fn(),
}))

const ALL_TEST_CAPABILITIES: CapabilityString[] = [
  'view_connections',
  'manage_connections',
  'view_dataset',
  'manage_datasets',
  'run_configurator',
  'chat_dataset',
  'pin_create',
  'dashboard_edit',
  'dashboard_view',
]

function allow(...granted: CapabilityString[]) {
  return {
    hasCapability: (capability: CapabilityString) => granted.includes(capability),
    hasAnyCapability: (capabilities: readonly CapabilityString[]) =>
      capabilities.some((capability) => granted.includes(capability)),
  }
}

const orders: datasetsApi.DatasetListItem = {
  id: 'ds-1', connection_id: 'conn-1', table_name: 'orders', schema_name: 'public',
  connection_name: 'prod-db', configurator_state: 'ready', row_count: 1000,
  has_drift: false, is_sample: false, column_count: null, column_names: [],
  dashboard_count: 0, pin_count: 0, can_chat: true, last_opened_at: null,
}

function palette(currentDatasetId: string | null = orders.id, open = true) {
  return (
    <MemoryRouter>
      <CommandPalette currentDatasetId={currentDatasetId} open={open} onOpenChange={() => {}} />
    </MemoryRouter>
  )
}

function search() {
  return screen.getByRole('combobox', { name: 'Search commands' })
}

describe('CommandPalette', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(
      allow(...ALL_TEST_CAPABILITIES),
    )
    vi.mocked(datasetsApi.listDatasets).mockResolvedValue([orders])
    vi.mocked(chatApi.listConversations).mockResolvedValue([])
    vi.mocked(pinsApi.listPins).mockResolvedValue([])
    vi.mocked(dashboardsApi.listDashboards).mockResolvedValue([])
  })

  it('searches readable conversations without offering a new one for a view-only Dataset grant', async () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(
      allow('view_dataset', 'chat_dataset', 'dashboard_view'),
    )
    vi.mocked(datasetsApi.listDatasets).mockResolvedValue([{ ...orders, can_chat: false }])
    vi.mocked(chatApi.listConversations).mockResolvedValue([{
      id: 'conversation-1',
      title: 'August revenue',
      created_at: '2026-09-24T00:00:00Z',
      soft_deleted_at: null,
    }])

    const user = userEvent.setup()
    render(palette())
    await waitFor(() => expect(screen.getByRole('listbox')).toHaveAttribute('aria-busy', 'false'))
    expect(datasetsApi.listDatasets).toHaveBeenCalledTimes(1)
    expect(chatApi.listConversations).toHaveBeenCalledWith('ds-1')
    expect(screen.queryByRole('option', { name: /new conversation/i })).not.toBeInTheDocument()
    expect(search()).toHaveFocus()
    await user.paste('August revenue')
    expect(await screen.findByRole('option', { name: /August revenue/i })).toBeInTheDocument()
  })

  it('renders only the datasets returned by the filtered list api', async () => {
    const user = userEvent.setup()
    render(palette(null))
    await user.paste('orders')
    expect(await screen.findByRole('option', { name: /orders/i })).toBeInTheDocument()
    expect(screen.queryByText('customers')).not.toBeInTheDocument()
  })

  it('associates the focused search with its selected result through arrow wrap and filtering', async () => {
    vi.mocked(datasetsApi.listDatasets).mockResolvedValue([orders, { ...orders, id: 'ds-2', table_name: 'orders_new' }])
    const user = userEvent.setup()
    render(palette(null))
    await user.paste('orders')
    const [first, last] = await screen.findAllByRole('option')
    expect(search()).toHaveAttribute('aria-controls', screen.getByRole('listbox').id)
    expect(search()).toHaveAttribute('aria-activedescendant', first.id)
    await user.keyboard('{ArrowUp}')
    expect(search()).toHaveFocus()
    expect(search()).toHaveAttribute('aria-activedescendant', last.id)
    expect(last).toHaveAttribute('aria-selected', 'true')
    await user.keyboard('{ArrowDown}')
    expect(search()).toHaveAttribute('aria-activedescendant', first.id)
    await user.paste('xxx')
    expect(search()).not.toHaveAttribute('aria-activedescendant')
    expect(screen.getByText('No matches found.')).toBeVisible()
  })

  it('keeps the typed query when navigation finishes and retires the previous list', async () => {
    let release!: (datasets: datasetsApi.DatasetListItem[]) => void
    vi.mocked(datasetsApi.listDatasets).mockImplementationOnce(() => new Promise((resolve) => { release = resolve }))
    const user = userEvent.setup()
    const { rerender } = render(palette(null))
    const field = search()
    await user.paste('orders')
    expect(screen.getByText('Loading results…')).toBeVisible()
    expect(screen.queryByText('No matches found.')).toBeNull()
    vi.mocked(datasetsApi.listDatasets).mockResolvedValue([])
    rerender(palette())
    expect(search()).toBe(field)
    expect(search()).toHaveValue('orders')
    release([orders])
    expect(await screen.findByText('No matches found.')).toBeVisible()
    expect(screen.queryByRole('option', { name: /orders/i })).toBeNull()
  })

  it('discards the query and list on a workspace switch', async () => {
    const user = userEvent.setup()
    const { rerender } = render(palette())
    await user.paste('orders')
    expect(await screen.findByRole('option', { name: /orders/i })).toBeVisible()
    const { getActiveWorkspaceId } = await import('@/lib/auth')
    vi.mocked(getActiveWorkspaceId).mockReturnValue('ws-2')
    vi.mocked(datasetsApi.listDatasets).mockResolvedValue([])
    rerender(palette())
    expect(search()).toHaveValue('')
    await user.paste('orders')
    expect(await screen.findByText('No matches found.')).toBeVisible()
    expect(screen.queryByRole('option', { name: /orders/i })).toBeNull()
  })

  it('keeps successful lists available and retries without losing the query', async () => {
    vi.mocked(dashboardsApi.listDashboards).mockRejectedValueOnce(new Error('internal query text'))
    const user = userEvent.setup()
    render(palette())
    await user.paste('orders')
    expect(await screen.findByText('Some results couldn’t load.')).toBeVisible()
    expect(screen.queryByText(/internal query text/)).toBeNull()
    expect(screen.getByRole('option', { name: /orders/i })).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(screen.getByRole('listbox')).toHaveAttribute('aria-busy', 'false'))
    expect(search()).toHaveValue('orders')
    expect(search()).toHaveFocus()
    expect(dashboardsApi.listDashboards).toHaveBeenCalledTimes(2)
    expect(screen.queryByText('Some results couldn’t load.')).toBeNull()
  })

  it('never reuses a previous Chat grant when reopening with a failed Dataset request', async () => {
    const { rerender } = render(palette())
    expect(await screen.findByRole('option', { name: /new conversation/i })).toBeVisible()
    rerender(palette(orders.id, false))
    vi.mocked(datasetsApi.listDatasets).mockRejectedValueOnce(new Error('offline'))
    rerender(palette())
    expect(screen.queryByRole('option', { name: /new conversation/i })).toBeNull()
    expect(await screen.findByText('Some results couldn’t load.')).toBeVisible()
    expect(screen.queryByRole('option', { name: /new conversation/i })).toBeNull()
  })
})
