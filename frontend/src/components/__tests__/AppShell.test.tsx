import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import { AppShell } from '@/components/AppShell'
import type { ConversationSummary } from '@/features/chat/api'
import type { Dashboard } from '@/features/dashboards/api'
import type { DatasetListItem } from '@/features/datasets/api'
import type { Pin } from '@/features/pins/api'
import * as chatApi from '@/features/chat/api'
import * as dashboardsApi from '@/features/dashboards/api'
import * as datasetsApi from '@/features/datasets/api'
import * as pinsApi from '@/features/pins/api'
import { CapabilityProvider } from '@/lib/CapabilityContext'

vi.mock('@/components/Sidebar', () => ({
  Sidebar: () => <aside aria-label="Workspace sidebar">Sidebar</aside>,
}))

vi.mock('@/lib/useWorkspaceIdentity', () => ({
  useWorkspaceIdentity: () => ({
    workspaceName: 'EtchBI',
    userEmail: 'analyst@example.com',
  }),
}))

vi.mock('@/features/datasets/api', () => ({
  listDatasets: vi.fn(),
  listSharedDashboards: vi.fn(),
  workspacePath: () => '/api/workspaces/ws-1',
}))

vi.mock('@/features/chat/api', async () => {
  const actual = await vi.importActual<typeof import('@/features/chat/api')>('@/features/chat/api')
  return {
    ...actual,
    listConversations: vi.fn(),
    createConversation: vi.fn(),
  }
})

vi.mock('@/features/pins/api', () => ({
  listPins: vi.fn(),
}))

vi.mock('@/features/dashboards/api', async () => {
  const actual =
    await vi.importActual<typeof import('@/features/dashboards/api')>(
      '@/features/dashboards/api',
    )
  return {
    ...actual,
    listDashboards: vi.fn(),
  }
})

const DATASETS: DatasetListItem[] = [
  {
    id: 'ds-1',
    connection_id: 'conn-1',
    table_name: 'Orders',
    schema_name: 'public',
    connection_name: 'Warehouse',
    configurator_state: 'ready',
    row_count: 1200,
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
    connection_id: 'conn-2',
    table_name: 'Finance',
    schema_name: 'analytics',
    connection_name: 'Warehouse',
    configurator_state: 'ready',
    row_count: 300,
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

const CONVERSATIONS: Record<string, ConversationSummary[]> = {
  'ds-1': [
    {
      id: 'conv-1',
      title: 'Revenue follow-up',
      created_at: '2026-05-20T00:00:00Z',
      soft_deleted_at: null,
    },
  ],
  'ds-2': [
    {
      id: 'conv-2',
      title: 'Executive notes',
      created_at: '2026-05-21T00:00:00Z',
      soft_deleted_at: null,
    },
  ],
}

const PINS: Record<string, Pin[]> = {
  'ds-1': [
    {
      id: 'pin-1',
      workspace_id: 'ws-1',
      dataset_id: 'ds-1',
      conversation_id: 'conv-1',
      turn_id: 'turn-1',
      title: 'Top SKUs',
      original_question: 'Which SKUs are leading?',
      sql: 'select 1',
      widget_spec: {},
      prose: null,
      widget_catalog_version: 'v1',
      skill_version: 'v1',
      time_reference_mode: 'current',
      last_refreshed_at: null,
      last_result_rows: null,
      last_refresh_error: null,
      refresh_paused: false,
      soft_deleted_at: null,
      created_at: '2026-05-20T00:00:00Z',
      created_by: null,
      dashboard_count: 0,
    },
  ],
  'ds-2': [],
}

const DASHBOARDS: Record<string, Dashboard[]> = {
  'ds-1': [
    {
      id: 'dash-1',
      workspace_id: 'ws-1',
      dataset_id: 'ds-1',
      title: 'Executive Overview',
      layout: [],
      version: 1,
      soft_deleted_at: null,
      created_at: '2026-05-20T00:00:00Z',
      created_by: null,
    },
  ],
  'ds-2': [],
}

function renderShell(path: string) {
  return render(
    <CapabilityProvider session={null}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route
            path="*"
            element={
              <AppShell>
                <Routes>
                  <Route path="/" element={<main>home page</main>} />
                  <Route path="/connections" element={<main>connections page</main>} />
                  <Route path="/health" element={<main>health page</main>} />
                  <Route path="/datasets" element={<main>datasets page</main>} />
                  <Route path="/datasets/:datasetId/conversations" element={<main>chat page</main>} />
                  <Route
                    path="/datasets/:datasetId/conversations/:conversationId"
                    element={<main>conversation page</main>}
                  />
                  <Route path="/datasets/:datasetId/kept-answers" element={<main>pins page</main>} />
                  <Route
                    path="/datasets/:datasetId/reports"
                    element={<main>dashboards page</main>}
                  />
                  <Route
                    path="/datasets/:datasetId/reports/:dashboardId"
                    element={<main>dashboard detail page</main>}
                  />
                </Routes>
              </AppShell>
            }
          />
        </Routes>
      </MemoryRouter>
    </CapabilityProvider>,
  )
}

describe('AppShell', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    window.localStorage?.removeItem?.('etchbi.palette.recents')
    vi.mocked(datasetsApi.listDatasets).mockResolvedValue(DATASETS)
    vi.mocked(chatApi.listConversations).mockImplementation(async (datasetId) => {
      return CONVERSATIONS[datasetId] ?? []
    })
    vi.mocked(pinsApi.listPins).mockImplementation(async (_workspaceId, datasetId) => {
      return PINS[datasetId] ?? []
    })
    vi.mocked(dashboardsApi.listDashboards).mockImplementation(async (_workspaceId, datasetId) => {
      return DASHBOARDS[datasetId] ?? []
    })
    vi.mocked(chatApi.createConversation).mockResolvedValue({ id: 'conv-new' })
  })

  it('renders the sidebar alongside children', () => {
    renderShell('/connections')
    expect(screen.getByRole('complementary', { name: /workspace sidebar/i })).toBeInTheDocument()
    expect(screen.getByText('connections page')).toBeInTheDocument()
  })

  it('sidebar is present on the connections route', () => {
    renderShell('/connections')
    expect(screen.getByRole('complementary', { name: /workspace sidebar/i })).toBeInTheDocument()
  })

  it('sidebar is present on the health route', () => {
    renderShell('/health')
    expect(screen.getByRole('complementary', { name: /workspace sidebar/i })).toBeInTheDocument()
  })

  it('opens the command palette with Ctrl+K and shows recent items grouped', async () => {
    localStorage.setItem(
      'etchbi.palette.recents',
      JSON.stringify(['dashboard:dash-1', 'conversation:conv-1']),
    )

    renderShell('/datasets/ds-1/conversations')

    await userEvent.keyboard('{Control>}k{/Control}')

    expect(await screen.findByRole('dialog', { name: /search and actions/i })).toBeInTheDocument()
    expect(await screen.findByText('Conversations')).toBeInTheDocument()
    expect(screen.getByText('Reports')).toBeInTheDocument()
    expect(screen.getByText('Revenue follow-up')).toBeInTheDocument()
    expect(screen.getByText('Executive Overview')).toBeInTheDocument()
    expect(screen.getAllByText('Orders').length).toBeGreaterThan(0)
  })

  it('shows quick actions for a new user and supports arrow-key selection plus escape', async () => {
    renderShell('/datasets/ds-1/conversations')

    await userEvent.keyboard('{Meta>}k{/Meta}')

    const listbox = await screen.findByRole('listbox', { name: /command results/i })
    expect(screen.getByRole('option', { name: /new conversation/i })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    expect(screen.getByRole('option', { name: /add connection/i })).toBeInTheDocument()

    await userEvent.keyboard('{ArrowDown}')

    expect(screen.getByRole('option', { name: /add connection/i })).toHaveAttribute(
      'aria-selected',
      'true',
    )

    await userEvent.keyboard('{Escape}')

    await waitFor(() => {
      expect(listbox).not.toBeInTheDocument()
    })
  })

  it('filters in real time, navigates on Enter, and records the visited item', async () => {
    renderShell('/datasets/ds-1/conversations')

    await userEvent.keyboard('{Control>}k{/Control}')

    const input = await screen.findByRole('combobox', { name: /search commands/i })
    await userEvent.type(input, 'overview')

    expect(await screen.findByRole('option', { name: /executive overview/i })).toHaveAttribute(
      'aria-selected',
      'true',
    )

    await userEvent.keyboard('{Enter}')

    await waitFor(() => {
      expect(screen.getByText('dashboard detail page')).toBeInTheDocument()
    })
    expect(localStorage.getItem('etchbi.palette.recents')).toContain('dashboard:dash-1')
  })

  it('does not reuse stale command results while Dataset grants are revalidating', async () => {
    renderShell('/datasets/ds-1/conversations')

    await userEvent.keyboard('{Control>}k{/Control}')
    const firstInput = await screen.findByRole('combobox', { name: /search commands/i })
    await userEvent.type(firstInput, 'revenue')
    expect(
      await screen.findByRole('option', { name: /revenue follow-up/i }),
    ).toBeInTheDocument()

    await userEvent.keyboard('{Escape}')
    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: /search and actions/i })).not.toBeInTheDocument()
    })

    vi.mocked(datasetsApi.listDatasets).mockReturnValue(new Promise(() => {}))
    await userEvent.keyboard('{Control>}k{/Control}')
    const secondInput = await screen.findByRole('combobox', { name: /search commands/i })
    await userEvent.type(secondInput, 'revenue')

    expect(
      screen.queryByRole('option', { name: /revenue follow-up/i }),
    ).not.toBeInTheDocument()
  })
})
