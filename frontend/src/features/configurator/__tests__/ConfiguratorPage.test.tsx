import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom'

import { ConfiguratorPage } from '@/features/configurator/ConfiguratorPage'
import * as configuratorApi from '@/features/configurator/api'
import type { ConnectionSummary, TableReference } from '@/features/configurator/api'
import { DatasetReadyCard } from '@/features/configurator/components/DatasetReadyCard'
import { ProfileTrace } from '@/features/configurator/components/ProfileTrace'
import { Step2Table } from '@/features/configurator/components/Step2Table'
import type { TraceItem } from '@/features/configurator/types'
import { ENGINE_OPTIONS } from '@/features/connections/connectionEngine'
import { CapabilityContext } from '@/lib/useCapabilities'
import { createSSEClient } from '@/lib/sseClient'

vi.mock('@/features/configurator/api', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/features/configurator/api')>(),
  listConnections: vi.fn(),
  listTables: vi.fn(),
  previewRelation: vi.fn(),
  createDataset: vi.fn(),
  getDataset: vi.fn(),
  startConfigurator: vi.fn(),
  postAnswer: vi.fn(),
  finalizeConfigurator: vi.fn(),
  getConfiguratorSession: vi.fn(),
  configuratorMessagesPath: vi.fn(),
  datasetApiPath: vi.fn(),
  DatasetExistsError: class DatasetExistsError extends Error {
    existingDatasetId: string | null

    constructor(existingDatasetId: string | null) {
      super('Dataset already exists for this connection and table')
      this.name = 'DatasetExistsError'
      this.existingDatasetId = existingDatasetId
    }
  },
  ConfiguratorAlreadyRunningError: class ConfiguratorAlreadyRunningError extends Error {
    constructor() {
      super('Configurator session already running for this dataset')
      this.name = 'ConfiguratorAlreadyRunningError'
    }
  },
}))

vi.mock('@/lib/sseClient', () => ({
  createSSEClient: vi.fn(),
}))

function connectionSummary(overrides: Partial<ConnectionSummary> = {}): ConnectionSummary {
  return {
    id: 'conn-1',
    workspace_id: 'workspace-1',
    name: 'Warehouse',
    host: 'warehouse.internal',
    port: 5432,
    database_name: 'analytics',
    username: 'readonly',
    is_sample: false,
    dataset_count: 3,
    health: 'ok',
    latency_ms: 42,
    error_detail: null,
    ...overrides,
  }
}

function tableRef(overrides: Partial<TableReference> = {}): TableReference {
  return {
    schema_name: 'public',
    table_name: 'orders',
    kind: 'table',
    row_estimate: 2_400,
    existing_dataset_id: null,
    existing_configurator_state: null,
    ...overrides,
  }
}

const WAREHOUSE_CONN = connectionSummary()
const FINANCE_CONN = connectionSummary({
  id: 'conn-2',
  name: 'Finance',
  host: 'finance.internal',
  database_name: 'ledger',
  username: 'readonly_finance',
})

const DATASET_PENDING = {
  id: 'dataset-1',
  workspace_id: 'workspace-1',
  connection_id: 'conn-1',
  schema_name: 'public',
  table_name: 'orders',
  kind: 'table' as const,
  profiling: {},
  semantic_layer: {},
  quality_score: null,
  starter_questions: null,
  schema_version: 'v1',
  configurator_state: 'pending',
}

const DATASET_READY = {
  ...DATASET_PENDING,
  semantic_layer: {
    table: {
      grain: 'One row per order',
      purpose: 'Sales orders placed by customers.',
    },
    columns: [
      { name: 'total_amount', role: 'measure' },
      { name: 'region', role: 'dimension' },
    ],
  },
  quality_score: 8,
  starter_questions: ['What changed in order volume last month?'],
  configurator_state: 'ready',
}

const DATASET_CLARIFYING = {
  ...DATASET_PENDING,
  id: 'dataset-2',
  configurator_state: 'clarifying',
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

function CompletionRouteProbe() {
  const navigate = useNavigate()

  return (
    <>
      <LocationProbe testId="completion-route-probe" />
      <button type="button" onClick={() => navigate(-1)}>
        Back
      </button>
    </>
  )
}

describe('ConfiguratorPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(configuratorApi.previewRelation).mockImplementation(async (_id, schema, table) => ({
      ...tableRef({ schema_name: schema, table_name: table }),
      columns: [{ name: 'source_row_id', data_type: 'integer' }],
      sample_rows: [],
    }))
    vi.mocked(configuratorApi.configuratorMessagesPath).mockReturnValue(
      '/api/workspaces/workspace-1/datasets/dataset-1/configurator/messages',
    )
    vi.mocked(configuratorApi.datasetApiPath).mockImplementation(
      (datasetId) => `/api/workspaces/workspace-1/datasets/${datasetId}`,
    )
    vi.mocked(configuratorApi.getConfiguratorSession).mockResolvedValue({
      session: {
        status: 'waiting',
        last_error: null,
        resumable_state: { next_question_id: null },
      },
      events: [],
    })
    vi.mocked(createSSEClient).mockReturnValue({ close: vi.fn() })
  })

  function renderSetup(path = '/datasets/new?connection=conn-1&schema=public&table=orders', admin = true) {
    render(
      <CapabilityContext.Provider value={{ hasCapability: () => admin, hasAnyCapability: () => admin }}>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/datasets/new" element={<ConfiguratorPage />} />
            <Route path="/datasets/:datasetId/configure" element={<ConfiguratorPage />} />
          </Routes>
        </MemoryRouter>
      </CapabilityContext.Provider>,
    )
  }

  it('keeps the table preview during provider setup without creating a pending Dataset', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([
      connectionSummary({ model_setup: 'workspace' }),
    ])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([tableRef()])
    vi.useFakeTimers()
    try {
      renderSetup()
      // Selecting the prefilled table runs in a React effect once connections load.
      await act(async () => { await vi.runOnlyPendingTimersAsync() })
      const settings = screen.getByRole('link', { name: /set up a model in workspace settings/i })
      expect(settings).toHaveAttribute('href', '/workspace/settings')
      await act(async () => { await vi.runOnlyPendingTimersAsync() })
    } finally {
      vi.useRealTimers()
    }

    expect(screen.getByText('source_row_id')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /profile this table/i })).toBeNull()
    expect(configuratorApi.createDataset).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: /^back$/i })).toBeEnabled()
  })

  it.each([
    ['installation', /ask the installation administrator/i],
    ['workspace', /ask a workspace admin/i],
  ] as const)('directs an unfinished Dataset to %s provider setup on resume', async (model_setup, hint) => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.getDataset).mockResolvedValue({ ...DATASET_PENDING, model_setup })
    renderSetup('/datasets/dataset-1/configure', false)

    expect(await screen.findByText(hint)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /back to datasets/i })).toHaveAttribute('href', '/datasets')
    expect(screen.queryByRole('list', { name: 'Configurator progress' })).toBeNull()
    expect(configuratorApi.startConfigurator).not.toHaveBeenCalled()
    expect(createSSEClient).not.toHaveBeenCalled()
  })

  it.each(['createDataset', 'startConfigurator'] as const)(
    'shows provider setup if settings change before %s', async (operation) => {
      vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
      vi.mocked(configuratorApi.listTables).mockResolvedValue([tableRef()])
      vi.mocked(configuratorApi.createDataset).mockResolvedValue(DATASET_PENDING)
      vi.mocked(configuratorApi[operation]).mockRejectedValue(
        new configuratorApi.ModelSetupRequiredError('installation'),
      )
      renderSetup()
      fireEvent.click(await screen.findByRole('button', { name: /profile this table/i }))
      expect(await screen.findByText(/ask the installation administrator/i)).toBeInTheDocument()
      expect(screen.queryByText('Profiling')).toBeNull()
      expect(createSSEClient).not.toHaveBeenCalled()
    },
  )

  it('stops the progress indicator and offers a way back after a terminal profiling failure', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([tableRef()])
    vi.mocked(configuratorApi.createDataset).mockResolvedValue(DATASET_PENDING)
    renderSetup()
    fireEvent.click(await screen.findByRole('button', { name: /profile this table/i }))
    expect(await screen.findByText('Configurator agent')).toBeInTheDocument()
    await waitFor(() => expect(createSSEClient).toHaveBeenCalledOnce())
    const handler = vi.mocked(createSSEClient).mock.calls[0][1]
    await act(async () => handler({
      event: 'error', code: 'unavailable', message: 'Service unavailable', surface: 'banner',
    }))
    expect(screen.getByText('Service unavailable')).toBeInTheDocument()
    expect(screen.queryByText('Profiling')).toBeNull()
    expect(screen.queryByRole('list', { name: 'Configurator progress' })).toBeNull()
    expect(screen.getByRole('link', { name: /retry configuration/i })).toHaveAttribute(
      'href', '/datasets/dataset-1/configure',
    )
  })

  it('lists usable connections and advances straight into the table browser on selection', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN, FINANCE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([])

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    expect(await screen.findByText('Warehouse')).toBeInTheDocument()
    expect(screen.getByText('Finance')).toBeInTheDocument()

    // Selecting a usable source is one click — there is no separate
    // "continue" step for picking a connection.
    fireEvent.click(screen.getByRole('button', { name: /select warehouse/i }))

    expect(await screen.findByLabelText('Search tables')).toBeInTheDocument()
    expect(configuratorApi.listTables).toHaveBeenCalledWith('conn-1', expect.any(AbortSignal))
  })

  it('renders an unreachable connection as a dashed, unpickable card with its reason', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([
      WAREHOUSE_CONN,
      connectionSummary({
        id: 'conn-3',
        name: 'Snowflake bridge',
        health: 'unreachable',
        error_detail: "Can't reach dwh.panther.internal:5432",
      }),
    ])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([])

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    expect(await screen.findByText('Snowflake bridge')).toBeInTheDocument()
    expect(
      screen.getByText("Can't reach dwh.panther.internal:5432 — fix it to use this source"),
    ).toBeInTheDocument()
    // A broken source has no select control at all — it is not merely
    // disabled, it is not interactive.
    expect(
      screen.queryByRole('button', { name: /select snowflake bridge/i }),
    ).not.toBeInTheDocument()
  })

  it('keeps a saved URL on source selection when the reader loses access', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([
      { ...WAREHOUSE_CONN, health: 'missing_select' },
    ])
    render(
      <MemoryRouter initialEntries={['/datasets/new?connection=conn-1&schema=public&table=orders']}>
        <ConfiguratorPage />
      </MemoryRouter>,
    )
    expect(await screen.findByText(/no readable tables or views/i)).toBeInTheDocument()
    expect(configuratorApi.listTables).not.toHaveBeenCalled()
    expect(screen.queryByLabelText('Search tables')).not.toBeInTheDocument()
  })

  it('skips to the handed-off table when connection schema and table query params are present', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      tableRef({ table_name: 'orders' }),
      tableRef({ table_name: 'customers' }),
    ])

    render(
      <MemoryRouter
        initialEntries={['/datasets/new?connection=conn-1&schema=public&table=orders']}
      >
        <ConfiguratorPage />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Search tables')).toBeInTheDocument()

    await waitFor(() => {
      expect(configuratorApi.listTables).toHaveBeenCalledWith('conn-1', expect.any(AbortSignal))
    })

    expect(screen.queryByText('Where does this data live?')).not.toBeInTheDocument()
    const ordersRow = await screen.findByRole('button', { name: /select public.orders/i })
    expect(ordersRow).toHaveAttribute('aria-pressed', 'true')
    expect(await screen.findByText('source_row_id')).toBeInTheDocument()
    expect(configuratorApi.previewRelation).toHaveBeenCalledWith('conn-1', 'public', 'orders')
    const customersRow = screen.getByRole('button', { name: /select public.customers/i })
    expect(customersRow).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getByRole('button', { name: /profile this table/i })).toBeEnabled()
  })

  it('lets the user leave slow discovery and ignores the result even if it still arrives', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN, FINANCE_CONN])
    let finish!: (tables: TableReference[]) => void
    vi.mocked(configuratorApi.listTables)
      .mockReturnValueOnce(new Promise((resolve) => { finish = resolve }))
      .mockResolvedValueOnce([tableRef({ table_name: 'balances' })])
    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)
    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    expect(screen.getByText('Loading tables…')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Back' }))
    expect(vi.mocked(configuratorApi.listTables).mock.calls[0][1]?.aborted).toBe(true)
    fireEvent.click(await screen.findByRole('button', { name: /select finance/i }))
    await screen.findByRole('button', { name: /select public.balances/i })
    await act(async () => { finish([tableRef()]) })
    expect(screen.queryByRole('button', { name: /select public.orders/i })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /select public.balances/i })).toBeInTheDocument()
  })

  function SwitchSource() {
    const navigate = useNavigate()
    return (
      <button onClick={() => navigate('/datasets/new?connection=conn-2&schema=public&table=accounts')}>
        Open Finance table
      </button>
    )
  }

  it.each(['success', 'failure'])('ignores late table discovery %s after switching Connections', async (outcome) => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN, FINANCE_CONN])
    let finish!: () => void
    const pending = new Promise<TableReference[]>((resolve, reject) => {
      finish = () => outcome === 'success'
        ? resolve([tableRef({ table_name: 'orders' })])
        : reject(new Error('Old warehouse is offline'))
    })
    vi.mocked(configuratorApi.listTables)
      .mockReturnValueOnce(pending)
      .mockResolvedValueOnce([tableRef({ table_name: 'accounts' })])

    render(
      <MemoryRouter initialEntries={['/datasets/new?connection=conn-1&schema=public&table=orders']}>
        <SwitchSource />
        <ConfiguratorPage />
      </MemoryRouter>,
    )
    await screen.findByText('Loading tables…')
    fireEvent.click(screen.getByRole('button', { name: 'Open Finance table' }))
    await screen.findByRole('button', { name: /select public.accounts/i })
    await act(async () => { finish() })
    expect(screen.queryByText(/old warehouse is offline/i)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /select public.orders/i })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /select public.accounts/i })).toHaveAttribute('aria-pressed', 'true')
    expect(await screen.findByText('source_row_id')).toBeInTheDocument()
    expect(configuratorApi.previewRelation).toHaveBeenCalledExactlyOnceWith('conn-2', 'public', 'accounts')
  })

  it('drops metadata from the previous preview immediately when the highlighted table changes', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      tableRef({ table_name: 'orders' }),
      tableRef({ table_name: 'customers', row_estimate: 20 }),
    ])
    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)
    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))
    expect(await screen.findByText('Table · 1 column · ~2K rows')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /select public.customers/i }))
    expect(screen.queryByText('Table · 1 column · ~2K rows')).not.toBeInTheDocument()
    expect(screen.getByText(/Table · .*20 rows/)).toBeInTheDocument()
  })

  it('groups the table browser by schema and filters it via search', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      tableRef({ schema_name: 'public', table_name: 'orders' }),
      tableRef({ schema_name: 'finance', table_name: 'monthly_revenue', kind: 'view' }),
    ])

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))

    expect(await screen.findByText('orders')).toBeInTheDocument()
    expect(screen.getByText('monthly_revenue')).toBeInTheDocument()
    expect(screen.getByText('public · 1 table')).toBeInTheDocument()
    expect(screen.getByText('finance · 1 table')).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('Search tables'), { target: { value: 'finance' } })

    expect(screen.queryByText('orders')).not.toBeInTheDocument()
    expect(screen.getByText('monthly_revenue')).toBeInTheDocument()
    expect(screen.getByText('finance · 1 match')).toBeInTheDocument()
  })

  it('clears stale table results when loading another connection fails', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN, FINANCE_CONN])
    vi.mocked(configuratorApi.listTables)
      .mockResolvedValueOnce([tableRef({ table_name: 'orders' })])
      .mockRejectedValueOnce(new Error('Unable to inspect connection.'))

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    expect(await screen.findByText('orders')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /^back$/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select finance/i }))

    expect(await screen.findByText('Unable to inspect connection.')).toBeInTheDocument()
    expect(screen.queryByText('orders')).not.toBeInTheDocument()
  })

  it('profiles the selected table, enters clarification, and shows the finalized ready card (no quality score)', async () => {
    let onEvent: ((event: {
      event:
        | 'thinking_trace_entry'
        | 'query_started'
        | 'query_completed'
        | 'query_failed'
        | 'ask_clarification_started'
        | 'prose_chunk'
        | 'done'
        | 'error'
      [key: string]: unknown
    }) => void) | null = null

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      { schema_name: 'public', table_name: 'orders', kind: 'table', row_estimate: 2_400, existing_dataset_id: null, existing_configurator_state: null },
    ])
    vi.mocked(configuratorApi.createDataset).mockResolvedValue(DATASET_PENDING)
    vi.mocked(configuratorApi.getDataset).mockResolvedValue(DATASET_READY)
    vi.mocked(configuratorApi.finalizeConfigurator).mockResolvedValue(undefined)
    vi.mocked(createSSEClient).mockImplementation((_url, handler) => {
      onEvent = handler as typeof onEvent
      return { close: vi.fn() }
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))
    const continueToProfileButton = screen.getByRole('button', { name: /profile this table/i })
    expect(continueToProfileButton).toBeEnabled()
    fireEvent.click(continueToProfileButton)

    await waitFor(() => {
      expect(configuratorApi.createDataset).toHaveBeenCalledWith({
        connection_id: 'conn-1',
        schema_name: 'public',
        table_name: 'orders',
        kind: 'table',
      })
      expect(configuratorApi.startConfigurator).toHaveBeenCalledWith('dataset-1')
    })

    // Live profile trace is visible while profiling.
    expect(await screen.findByText('Configurator agent')).toBeInTheDocument()

    // Fire profiling events
    await act(async () => {
      onEvent?.({
        event: 'thinking_trace_entry',
        text: 'Discovering tables in schema',
      })
      onEvent?.({
        event: 'query_started',
        query_id: 'q1',
        sql: 'select count(*) from orders',
        purpose: 'list_tables',
      })
      onEvent?.({
        event: 'query_completed',
        query_id: 'q1',
        row_count: 17,
        duration_ms: 142,
      })
    })

    expect(screen.getByText('Discovering tables in schema')).toBeInTheDocument()

    // Fire clarification question — the live trace collapses into the receipt row.
    await act(async () => {
      onEvent?.({
        event: 'ask_clarification_started',
        question_id: 'row-grain-question',
        question: 'Is one row one order?',
        options: ['Yes', 'No'],
      })
      onEvent?.({
        event: 'ask_clarification_started',
        question_id: 'row-grain-question',
        question: 'Is one row one order?',
        options: ['Yes', 'No'],
      })
    })

    expect(await screen.findByText('Is one row one order?')).toBeInTheDocument()
    expect(screen.getAllByText('Is one row one order?')).toHaveLength(1)
    expect(screen.getByRole('radio', { name: 'Yes' })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'No' })).toBeInTheDocument()
    expect(screen.getByText('Clarify the dataset')).toBeInTheDocument()
    expect(screen.queryByText('Configurator agent')).not.toBeInTheDocument()
    expect(screen.getByText('Profile complete')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /finish now/i })).toBeInTheDocument()
    const progress = screen.getByRole('list', { name: 'Configurator progress' })
    expect(progress).toHaveTextContent('0 answered')
    expect(progress).not.toHaveTextContent(/\d+ of \d+ answered/)

    fireEvent.change(screen.getByLabelText('Answer in your own words'), {
      target: { value: 'Yes, one row is one order.' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))

    expect(configuratorApi.postAnswer).toHaveBeenCalledWith(
      'dataset-1',
      'Yes, one row is one order.',
      'row-grain-question',
    )

    // After sending, idle indicator appears and input is hidden
    await waitFor(() => {
      expect(screen.getByTestId('clarification-idle')).toBeInTheDocument()
    })
    expect(progress).toHaveTextContent('1 answered')
    expect(progress).not.toHaveTextContent(/\d+ of \d+ answered/)
    expect(screen.queryByLabelText('Answer in your own words')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Continue' })).not.toBeInTheDocument()

    await act(async () => {
      onEvent?.({
        event: 'ask_clarification_started',
        question_id: 'timestamp-question',
        question: 'Which timestamp should define order date?',
        options: ['created_at', 'updated_at'],
      })
    })
    expect(await screen.findByText('Which timestamp should define order date?')).toBeInTheDocument()
    expect(progress).toHaveTextContent('1 answered')
    expect(progress).not.toHaveTextContent(/\d+ of \d+ answered/)
    // "Finish now" remains accessible while idle
    expect(screen.getByRole('button', { name: /finish now/i })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /finish now/i }))
    expect(configuratorApi.finalizeConfigurator).toHaveBeenCalledWith('dataset-1')

    await act(async () => {
      onEvent?.({ event: 'done' })
    })

    expect(await screen.findByText('Dataset ready')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Dataset ready' })).toBeInTheDocument()
    expect(screen.queryByRole('list', { name: 'Configurator progress' })).not.toBeInTheDocument()
    expect(screen.queryByText(/quality score/i)).not.toBeInTheDocument()
    expect(screen.getByText('One row per order')).toBeInTheDocument()
    expect(screen.getByText('total_amount')).toBeInTheDocument()
    expect(screen.getByText('region')).toBeInTheDocument()
    expect(screen.getByText('What changed in order volume last month?')).toBeInTheDocument()
    expect(
      within(screen.getByRole('banner')).getByRole('link', { name: 'Review dataset setup' }),
    ).toHaveAttribute(
      'href',
      '/datasets/dataset-1/settings',
    )
    expect(screen.getByRole('link', { name: /start asking questions/i })).toHaveAttribute(
      'href',
      '/datasets/dataset-1/conversations',
    )
  })

  it('encodes finalized dataset destinations and preserves the starter-question query serialization', () => {
    const datasetId = 'new /?#% & ready'
    const question = 'What / ? # % &'

    render(
      <MemoryRouter>
        <DatasetReadyCard
          datasetId={datasetId}
          openQuestionsAtFinalize={['What is the reporting timezone?']}
          summary={{
            ...DATASET_READY,
            id: datasetId,
            starter_questions: [question],
          }}
        />
      </MemoryRouter>,
    )

    expect(
      within(screen.getByRole('banner')).getByRole('link', { name: 'Review dataset setup' }),
    ).toHaveAttribute(
      'href',
      '/datasets/new%20%2F%3F%23%25%20%26%20ready/settings',
    )
    expect(screen.getByRole('link', { name: /start asking questions/i })).toHaveAttribute(
      'href',
      '/datasets/new%20%2F%3F%23%25%20%26%20ready/conversations',
    )
    expect(screen.getByRole('link', { name: 'Review these notes' })).toHaveAttribute(
      'href',
      '/datasets/new%20%2F%3F%23%25%20%26%20ready/settings',
    )
    expect(screen.getByRole('link', { name: question })).toHaveAttribute(
      'href',
      '/datasets/new%20%2F%3F%23%25%20%26%20ready/conversations?q=What%20%2F%20%3F%20%23%20%25%20%26',
    )
  })

  it('pushes a starter question without carrying Configurator query, hash, or state', () => {
    const datasetId = 'new /?#% & ready'
    const question = 'What / ? # % &'
    const initialEntry = {
      pathname: '/datasets/new',
      search: '?connection=conn%2Fprimary&schema=odd%20schema&table=table%2Fname',
      hash: '#configurator',
      state: { source: 'connection-detail' },
    }

    render(
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route
            path="/datasets/new"
            element={
              <>
                <DatasetReadyCard
                  datasetId={datasetId}
                  openQuestionsAtFinalize={[]}
                  summary={{ ...DATASET_READY, id: datasetId, starter_questions: [question] }}
                />
                <LocationProbe testId="configurator-location-probe" />
              </>
            }
          />
          <Route path="/datasets/:datasetId/conversations" element={<CompletionRouteProbe />} />
        </Routes>
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByRole('link', { name: question }))

    expect(screen.getByTestId('completion-route-probe').textContent).toBe(
      JSON.stringify({
        pathname: '/datasets/new%20%2F%3F%23%25%20%26%20ready/conversations',
        search: '?q=What%20%2F%20%3F%20%23%20%25%20%26',
        hash: '',
        state: null,
      }),
    )

    fireEvent.click(screen.getByRole('button', { name: 'Back' }))

    expect(screen.getByTestId('configurator-location-probe').textContent).toBe(
      JSON.stringify(initialEntry),
    )
  })

  it('pushes an existing-dataset recovery link without carrying Configurator query, hash, or state', () => {
    const existingDatasetId = 'new /?#% & existing'
    const initialEntry = {
      pathname: '/datasets/new',
      search: '?connection=conn%2Frecovery',
      hash: '#table',
      state: { source: 'configurator-retry' },
    }

    render(
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route
            path="/datasets/new"
            element={
              <>
                <Step2Table
                  errorMessage="A dataset for this table already exists."
                  existingDatasetId={existingDatasetId}
                  isLoading={false}
                  isLoadingPreview={false}
                  onBack={vi.fn()}
                  onContinue={vi.fn()}
                  onSearchChange={vi.fn()}
                  onSelect={vi.fn()}
                  preview={null}
                  previewError={null}
                  searchValue=""
                  selectedTable={null}
                  tables={[]}
                />
                <LocationProbe testId="configurator-location-probe" />
              </>
            }
          />
          <Route path="/datasets/:datasetId/settings" element={<CompletionRouteProbe />} />
        </Routes>
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByRole('link', { name: /open semantic layer/i }))

    expect(screen.getByTestId('completion-route-probe').textContent).toBe(
      JSON.stringify({
        pathname: '/datasets/new%20%2F%3F%23%25%20%26%20existing/settings',
        search: '',
        hash: '',
        state: null,
      }),
    )

    fireEvent.click(screen.getByRole('button', { name: 'Back' }))

    expect(screen.getByTestId('configurator-location-probe').textContent).toBe(
      JSON.stringify(initialEntry),
    )
  })

  it('uses authenticated fetch SSE, reconnects transient stream failures, and surfaces repeated failures', async () => {
    let onEvent: ((event: {
      event:
        | 'thinking_trace_entry'
        | 'query_started'
        | 'query_completed'
        | 'query_failed'
        | 'prose_chunk'
        | 'done'
        | 'error'
      [key: string]: unknown
    }) => void) | null = null
    let streamOptions:
      | { fetcher?: unknown; onTransportError?: (event: Event) => void }
      | undefined
    const createdClients: Array<{ close: ReturnType<typeof vi.fn> }> = []

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      { schema_name: 'public', table_name: 'orders', kind: 'table', row_estimate: 2_400, existing_dataset_id: null, existing_configurator_state: null },
    ])
    vi.mocked(configuratorApi.createDataset).mockResolvedValue(DATASET_PENDING)
    vi.mocked(configuratorApi.getDataset).mockResolvedValue(DATASET_PENDING)
    vi.mocked(createSSEClient).mockImplementation((_url, handler, options) => {
      onEvent = handler as typeof onEvent
      streamOptions = options as typeof streamOptions
      const client = { close: vi.fn() }
      createdClients.push(client)
      return client
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))
    fireEvent.click(screen.getByRole('button', { name: /profile this table/i }))

    await waitFor(() => {
      expect(configuratorApi.startConfigurator).toHaveBeenCalledWith('dataset-1')
      expect(createSSEClient).toHaveBeenCalled()
    })

    expect(streamOptions?.fetcher).toEqual(expect.any(Function))

    await act(async () => {
      onEvent?.({
        event: 'thinking_trace_entry',
        text: 'Profiling the dataset shape before I ask a clarification.',
      })
    })

    expect(
      await screen.findByText('Profiling the dataset shape before I ask a clarification.'),
    ).toBeInTheDocument()

    await act(async () => {
      streamOptions?.onTransportError?.(new Event('error'))
    })

    expect(createSSEClient).toHaveBeenCalledTimes(2)
    expect(
      await screen.findByText('The configurator stream disconnected. Reconnecting...'),
    ).toBeInTheDocument()

    await act(async () => {
      streamOptions?.onTransportError?.(new Event('error'))
    })
    await act(async () => {
      streamOptions?.onTransportError?.(new Event('error'))
    })

    expect(
      await screen.findByText('The configurator stream disconnected unexpectedly.'),
    ).toBeInTheDocument()

    // UX-016 follow-on defect (P2): the give-up branch used to leave the
    // last-created SSE client open in the registry forever, unlike the
    // in-between reconnect attempts (each of which closes-then-recreates).
    expect(createdClients).toHaveLength(3)
    expect(createdClients[2].close).toHaveBeenCalledTimes(1)
  })

  it('recovers from a stream transport error when the dataset is already finalized', async () => {
    let onEvent: ((event: {
      event:
        | 'thinking_trace_entry'
        | 'query_started'
        | 'query_completed'
        | 'query_failed'
        | 'ask_clarification_started'
        | 'prose_chunk'
        | 'done'
        | 'error'
      [key: string]: unknown
    }) => void) | null = null
    let streamOptions:
      | { fetcher?: unknown; onTransportError?: (event: Event) => void }
      | undefined

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      { schema_name: 'public', table_name: 'orders', kind: 'table', row_estimate: 2_400, existing_dataset_id: null, existing_configurator_state: null },
    ])
    vi.mocked(configuratorApi.createDataset).mockResolvedValue(DATASET_PENDING)
    vi.mocked(configuratorApi.postAnswer).mockResolvedValue(undefined)
    vi.mocked(configuratorApi.getDataset).mockResolvedValue(DATASET_READY)
    vi.mocked(createSSEClient).mockImplementation((_url, handler, options) => {
      onEvent = handler as typeof onEvent
      streamOptions = options as typeof streamOptions
      return { close: vi.fn() }
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))
    fireEvent.click(screen.getByRole('button', { name: /profile this table/i }))

    await waitFor(() => {
      expect(configuratorApi.startConfigurator).toHaveBeenCalledWith('dataset-1')
      expect(createSSEClient).toHaveBeenCalled()
    })

    await act(async () => {
      onEvent?.({
        event: 'ask_clarification_started',
        question: 'Is one row one order?',
        options: [],
      })
    })

    fireEvent.change(await screen.findByLabelText('Answer in your own words'), {
      target: { value: 'Yes' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))

    await waitFor(() => {
      expect(configuratorApi.postAnswer).toHaveBeenCalledWith(
        'dataset-1',
        'Yes',
        expect.any(String),
      )
    })

    await act(async () => {
      streamOptions?.onTransportError?.(new Event('error'))
    })

    expect(configuratorApi.getDataset).toHaveBeenCalledWith('dataset-1')
    expect(await screen.findByText('Dataset ready')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Dataset ready' })).toBeInTheDocument()
    expect(screen.queryByRole('list', { name: 'Configurator progress' })).not.toBeInTheDocument()
    expect(screen.queryByText(/quality score/i)).not.toBeInTheDocument()
    expect(
      screen.queryByText('The configurator stream disconnected unexpectedly.'),
    ).not.toBeInTheDocument()
    // A subsequent recovery must reflect the latest record, not the earlier ready receipt.
    vi.mocked(configuratorApi.getDataset).mockResolvedValue(DATASET_PENDING)
    await act(async () => {
      streamOptions?.onTransportError?.(new Event('error'))
    })
    expect(screen.queryByRole('heading', { name: 'Dataset ready' })).not.toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'Configurator progress' })).toBeInTheDocument()
  })

  it('shows the "next" hint while profiling and swaps straight to the ready card when the run finishes without questions', async () => {
    let onEvent: ((event: {
      event:
        | 'thinking_trace_entry'
        | 'query_started'
        | 'query_completed'
        | 'query_failed'
        | 'done'
        | 'error'
      [key: string]: unknown
    }) => void) | null = null

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      { schema_name: 'public', table_name: 'orders', kind: 'table', row_estimate: 2_400, existing_dataset_id: null, existing_configurator_state: null },
    ])
    vi.mocked(configuratorApi.createDataset).mockResolvedValue(DATASET_PENDING)
    vi.mocked(configuratorApi.getDataset).mockResolvedValue(DATASET_READY)
    vi.mocked(createSSEClient).mockImplementation((_url, handler) => {
      onEvent = handler as typeof onEvent
      return { close: vi.fn() }
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))
    fireEvent.click(screen.getByRole('button', { name: /profile this table/i }))

    await waitFor(() => expect(configuratorApi.startConfigurator).toHaveBeenCalled())

    // Live profiling: the "up next" hint is visible before any events arrive.
    const upNextText = /the configurator asks only what the profile couldn.t answer/i
    expect(await screen.findByText(upNextText)).toBeInTheDocument()

    await act(async () => {
      onEvent?.({ event: 'thinking_trace_entry', text: 'Discovering tables' })
      onEvent?.({ event: 'query_started', query_id: 'q1', sql: 'SELECT 1', purpose: 'list_tables' })
      onEvent?.({ event: 'query_completed', query_id: 'q1', row_count: 5, duration_ms: 10 })
    })

    // Still profiling (no clarification, no done yet) → hint remains.
    expect(screen.getByText('Configurator agent')).toBeInTheDocument()
    expect(screen.getByText(upNextText)).toBeInTheDocument()

    // Fire done → run finished with zero questions, straight to the ready card.
    await act(async () => {
      onEvent?.({ event: 'done' })
    })

    expect(await screen.findByText('Dataset ready')).toBeInTheDocument()
    expect(screen.queryByText('Configurator agent')).not.toBeInTheDocument()
    expect(screen.queryByText(upNextText)).not.toBeInTheDocument()
    expect(screen.queryByText('Profile complete')).not.toBeInTheDocument()
    expect(screen.queryByRole('list', { name: 'Configurator progress' })).not.toBeInTheDocument()
  })

  it('SQL toggle expands and collapses the code block', async () => {
    let onEvent: ((event: {
      event:
        | 'thinking_trace_entry'
        | 'query_started'
        | 'query_completed'
        | 'query_failed'
        | 'error'
      [key: string]: unknown
    }) => void) | null = null

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      { schema_name: 'public', table_name: 'orders', kind: 'table', row_estimate: 2_400, existing_dataset_id: null, existing_configurator_state: null },
    ])
    vi.mocked(configuratorApi.createDataset).mockResolvedValue(DATASET_PENDING)
    vi.mocked(createSSEClient).mockImplementation((_url, handler) => {
      onEvent = handler as typeof onEvent
      return { close: vi.fn() }
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))
    fireEvent.click(screen.getByRole('button', { name: /profile this table/i }))

    await waitFor(() => expect(configuratorApi.startConfigurator).toHaveBeenCalled())

    await act(async () => {
      onEvent?.({ event: 'thinking_trace_entry', text: 'Running test query' })
      onEvent?.({
        event: 'query_started',
        query_id: 'q1',
        sql: 'SELECT 1 AS test',
        purpose: 'column_stats',
      })
      onEvent?.({
        event: 'query_completed',
        query_id: 'q1',
        row_count: 1,
        duration_ms: 5,
      })
    })

    // SQL toggle button appears for done steps with SQL
    const toggleButton = await screen.findByRole('button', { name: /^sql$/i })
    expect(screen.queryByTestId('sql-block-q1')).not.toBeInTheDocument()

    // Expand
    fireEvent.click(toggleButton)
    // SQL block shows plain text content
    expect(screen.getByTestId('sql-block-q1')).toHaveTextContent('SELECT 1 AS test')

    // Collapse
    fireEvent.click(toggleButton)
    expect(screen.queryByTestId('sql-block-q1')).not.toBeInTheDocument()
  })

  it('marks the active profiling step failed when a query_failed event arrives', async () => {
    let onEvent: ((event: {
      event:
        | 'thinking_trace_entry'
        | 'query_started'
        | 'query_completed'
        | 'query_failed'
        | 'error'
      [key: string]: unknown
    }) => void) | null = null

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      { schema_name: 'public', table_name: 'orders', kind: 'table', row_estimate: 2_400, existing_dataset_id: null, existing_configurator_state: null },
    ])
    vi.mocked(configuratorApi.createDataset).mockResolvedValue(DATASET_PENDING)
    vi.mocked(createSSEClient).mockImplementation((_url, handler) => {
      onEvent = handler as typeof onEvent
      return { close: vi.fn() }
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))
    fireEvent.click(screen.getByRole('button', { name: /profile this table/i }))

    await waitFor(() => expect(configuratorApi.startConfigurator).toHaveBeenCalled())

    await act(async () => {
      onEvent?.({ event: 'thinking_trace_entry', text: 'Sampling top values' })
      onEvent?.({
        event: 'query_started',
        query_id: 'q1',
        sql: 'SELECT bad sql',
        purpose: 'top_k_categories',
      })
      onEvent?.({
        event: 'query_failed',
        query_id: 'q1',
        duration_ms: 7,
        error_code: 'SafetyHarnessError',
        message: 'Query rejected before execution. Invalid SQL shape; rewrite as one valid SELECT.',
      })
    })

    expect(await screen.findByText('Failed')).toBeInTheDocument()
    expect(
      screen.getByText(
        'Query rejected before execution. Invalid SQL shape; rewrite as one valid SELECT.',
      ),
    ).toBeInTheDocument()
  })

  it('shows sample rows for the sample_rows profiling step', async () => {
    let onEvent: ((event: {
      event:
        | 'thinking_trace_entry'
        | 'query_started'
        | 'query_completed'
        | 'query_failed'
        | 'error'
      [key: string]: unknown
    }) => void) | null = null

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      { schema_name: 'public', table_name: 'orders', kind: 'table', row_estimate: 2_400, existing_dataset_id: null, existing_configurator_state: null },
    ])
    vi.mocked(configuratorApi.createDataset).mockResolvedValue(DATASET_PENDING)
    vi.mocked(createSSEClient).mockImplementation((_url, handler) => {
      onEvent = handler as typeof onEvent
      return { close: vi.fn() }
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))
    fireEvent.click(screen.getByRole('button', { name: /profile this table/i }))

    await waitFor(() => expect(configuratorApi.startConfigurator).toHaveBeenCalled())

    await act(async () => {
      onEvent?.({ event: 'thinking_trace_entry', text: 'Sampling rows for end-to-end sanity' })
      onEvent?.({
        event: 'query_started',
        query_id: 'q1',
        sql: 'SELECT * FROM orders LIMIT 10',
        purpose: 'sample_rows',
      })
      onEvent?.({
        event: 'query_completed',
        query_id: 'q1',
        row_count: 3,
        duration_ms: 12,
        result_sample: [
          { order_id: 101, status: 'paid' },
          { order_id: 102, status: 'pending' },
        ],
      })
    })

    expect(await screen.findByText('Sample rows')).toBeInTheDocument()
    expect(screen.getByTestId('result-sample-q1')).toBeInTheDocument()
    expect(screen.getByText('order_id')).toBeInTheDocument()
    expect(screen.getByText('paid')).toBeInTheDocument()
    expect(screen.getByText('pending')).toBeInTheDocument()
  })

  it('option chip fills the draft answer input', async () => {
    let onEvent: ((event: {
      event: 'ask_clarification_started' | 'error'
      [key: string]: unknown
    }) => void) | null = null

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      { schema_name: 'public', table_name: 'orders', kind: 'table', row_estimate: 2_400, existing_dataset_id: null, existing_configurator_state: null },
    ])
    vi.mocked(configuratorApi.createDataset).mockResolvedValue(DATASET_PENDING)
    vi.mocked(createSSEClient).mockImplementation((_url, handler) => {
      onEvent = handler as typeof onEvent
      return { close: vi.fn() }
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))
    fireEvent.click(screen.getByRole('button', { name: /profile this table/i }))

    await waitFor(() => expect(configuratorApi.startConfigurator).toHaveBeenCalled())

    await act(async () => {
      onEvent?.({
        event: 'ask_clarification_started',
        question: 'What is the grain of this table?',
        options: ['Order', 'Line item'],
      })
    })

    // Option chips render
    const orderChoice = await screen.findByRole('radio', { name: 'Order' })
    expect(orderChoice).toBeInTheDocument()

    // Clicking a chip fills the draft answer input
    fireEvent.click(orderChoice)
    expect(screen.getByLabelText('Answer in your own words')).toHaveValue('Order')
  })

  it('shows clarification idle after sending an answer and clears it when the next question arrives', async () => {
    let onEvent: ((event: {
      event: 'ask_clarification_started' | 'done' | 'error'
      [key: string]: unknown
    }) => void) | null = null

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      { schema_name: 'public', table_name: 'orders', kind: 'table', row_estimate: 2_400, existing_dataset_id: null, existing_configurator_state: null },
    ])
    vi.mocked(configuratorApi.createDataset).mockResolvedValue(DATASET_PENDING)
    vi.mocked(createSSEClient).mockImplementation((_url, handler) => {
      onEvent = handler as typeof onEvent
      return { close: vi.fn() }
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))
    fireEvent.click(screen.getByRole('button', { name: /profile this table/i }))

    await waitFor(() => expect(configuratorApi.startConfigurator).toHaveBeenCalled())

    // Fire first clarification question
    await act(async () => {
      onEvent?.({ event: 'ask_clarification_started', question: 'What is the grain?', options: [] })
    })

    // Input and Answer button are visible (not idle yet)
    expect(await screen.findByLabelText('Answer in your own words')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Continue' })).toBeInTheDocument()
    expect(screen.queryByTestId('clarification-idle')).not.toBeInTheDocument()

    // Type and send answer
    fireEvent.change(screen.getByLabelText('Answer in your own words'), { target: { value: 'One row per order' } })
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))

    // Idle appears; input and Answer button disappear
    await waitFor(() => {
      expect(screen.getByTestId('clarification-idle')).toBeInTheDocument()
    })
    expect(screen.queryByLabelText('Answer in your own words')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Continue' })).not.toBeInTheDocument()
    // "Finish now" stays accessible
    expect(screen.getByRole('button', { name: /finish now/i })).toBeInTheDocument()

    // Next question arrives — idle clears, input returns
    await act(async () => {
      onEvent?.({ event: 'ask_clarification_started', question: 'What is the canonical timestamp?', options: [] })
    })

    expect(screen.queryByTestId('clarification-idle')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Answer in your own words')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Continue' })).toBeInTheDocument()
  })

  it('recovers a missed next question from the durable session while idle', async () => {
    let onEvent: ((event: {
      event: 'ask_clarification_started' | 'done' | 'error'
      [key: string]: unknown
    }) => void) | null = null

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      { schema_name: 'public', table_name: 'orders', kind: 'table', row_estimate: 2_400, existing_dataset_id: null, existing_configurator_state: null },
    ])
    vi.mocked(configuratorApi.createDataset).mockResolvedValue(DATASET_PENDING)
    vi.mocked(configuratorApi.postAnswer).mockResolvedValue(undefined)
    vi.mocked(configuratorApi.getConfiguratorSession).mockResolvedValue({
      session: {
        status: 'waiting',
        last_error: null,
        resumable_state: { next_question_id: 'q-metric' },
      },
      events: [
        {
          event: {
            event_type: 'question',
            question_id: 'q-metric',
            prompt: 'Which representative metric should we approve?',
            options: ['Signups → FTD conversion', 'All three'],
          },
        },
      ],
    })
    vi.mocked(createSSEClient).mockImplementation((_url, handler) => {
      onEvent = handler as typeof onEvent
      return { close: vi.fn() }
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))
    fireEvent.click(screen.getByRole('button', { name: /profile this table/i }))

    await waitFor(() => expect(configuratorApi.startConfigurator).toHaveBeenCalled())

    await act(async () => {
      onEvent?.({ event: 'ask_clarification_started', question: 'What is the grain?', options: [] })
    })

    fireEvent.change(await screen.findByLabelText('Answer in your own words'), {
      target: { value: 'One row per order' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))

    await waitFor(() => {
      expect(screen.getByTestId('clarification-idle')).toBeInTheDocument()
    })

    expect(
      await screen.findByText('Which representative metric should we approve?'),
    ).toBeInTheDocument()
    expect(screen.queryByTestId('clarification-idle')).not.toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Signups → FTD conversion' })).toBeInTheDocument()
  })

  it('prose_chunk events appear as separate commentary rows in the trace', async () => {
    let onEvent: ((event: {
      event: 'prose_chunk' | 'error'
      [key: string]: unknown
    }) => void) | null = null

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      { schema_name: 'public', table_name: 'orders', kind: 'table', row_estimate: 2_400, existing_dataset_id: null, existing_configurator_state: null },
    ])
    vi.mocked(configuratorApi.createDataset).mockResolvedValue(DATASET_PENDING)
    vi.mocked(createSSEClient).mockImplementation((_url, handler) => {
      onEvent = handler as typeof onEvent
      return { close: vi.fn() }
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))
    fireEvent.click(screen.getByRole('button', { name: /profile this table/i }))

    await waitFor(() => expect(configuratorApi.startConfigurator).toHaveBeenCalled())

    await act(async () => {
      onEvent?.({ event: 'prose_chunk', markdown: 'Large table, checking distributions.' })
      onEvent?.({ event: 'prose_chunk', markdown: 'Timestamps look like UTC.' })
    })

    // Each prose_chunk is a separate commentary row, not concatenated
    expect(await screen.findByText('Large table, checking distributions.')).toBeInTheDocument()
    expect(screen.getByText('Timestamps look like UTC.')).toBeInTheDocument()
  })

  it('captures an unanswered question as an assumption when Finish now is clicked mid-clarification', async () => {
    let onEvent: ((event: {
      event: 'ask_clarification_started' | 'done' | 'error'
      [key: string]: unknown
    }) => void) | null = null

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      { schema_name: 'public', table_name: 'orders', kind: 'table', row_estimate: 2_400, existing_dataset_id: null, existing_configurator_state: null },
    ])
    vi.mocked(configuratorApi.createDataset).mockResolvedValue(DATASET_PENDING)
    vi.mocked(configuratorApi.finalizeConfigurator).mockResolvedValue(undefined)
    vi.mocked(configuratorApi.getDataset).mockResolvedValue(DATASET_READY)
    vi.mocked(createSSEClient).mockImplementation((_url, handler) => {
      onEvent = handler as typeof onEvent
      return { close: vi.fn() }
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))
    fireEvent.click(screen.getByRole('button', { name: /profile this table/i }))

    await waitFor(() => expect(configuratorApi.startConfigurator).toHaveBeenCalled())

    await act(async () => {
      onEvent?.({
        event: 'ask_clarification_started',
        question: 'What is the grain of this table?',
        options: [],
      })
    })

    expect(await screen.findByText('What is the grain of this table?')).toBeInTheDocument()

    // Only one "Finish now" is on screen — the receipt row's copy is hidden
    // while a clarification question is active.
    fireEvent.click(screen.getByRole('button', { name: /finish now/i }))
    expect(configuratorApi.finalizeConfigurator).toHaveBeenCalledWith('dataset-1')

    await act(async () => {
      onEvent?.({ event: 'done' })
    })

    expect(await screen.findByText('Dataset ready')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '1 setup note to review' })).toBeInTheDocument()
    expect(
      screen.getByText('What is the grain of this table?'),
    ).toBeInTheDocument()
  })

  it('shows the ready card when Finish now fails after the dataset is already ready', async () => {
    let onEvent: ((event: {
      event: 'ask_clarification_started' | 'done' | 'error'
      [key: string]: unknown
    }) => void) | null = null

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      { schema_name: 'public', table_name: 'orders', kind: 'table', row_estimate: 2_400, existing_dataset_id: null, existing_configurator_state: null },
    ])
    vi.mocked(configuratorApi.createDataset).mockResolvedValue(DATASET_PENDING)
    vi.mocked(configuratorApi.finalizeConfigurator).mockRejectedValue(
      new SyntaxError("Unexpected token '<', \"<!DOCTYPE \"... is not valid JSON"),
    )
    vi.mocked(configuratorApi.getDataset).mockResolvedValue(DATASET_READY)
    vi.mocked(createSSEClient).mockImplementation((_url, handler) => {
      onEvent = handler as typeof onEvent
      return { close: vi.fn() }
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))
    fireEvent.click(screen.getByRole('button', { name: /profile this table/i }))

    await waitFor(() => expect(configuratorApi.startConfigurator).toHaveBeenCalled())

    await act(async () => {
      onEvent?.({
        event: 'ask_clarification_started',
        question: 'What currency are earnings in?',
        options: ['USD', 'EUR'],
      })
    })

    fireEvent.click(await screen.findByRole('button', { name: /finish now/i }))

    expect(await screen.findByText('Dataset ready')).toBeInTheDocument()
    expect(screen.queryByText(/unexpected token/i)).not.toBeInTheDocument()
  })

  it('offers chat and semantic-layer links when the dataset already exists', async () => {
    const existingDatasetId = 'new /?#% & existing'

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      { schema_name: 'public', table_name: 'orders', kind: 'table', row_estimate: 2_400, existing_dataset_id: null, existing_configurator_state: null },
    ])
    vi.mocked(configuratorApi.createDataset).mockRejectedValue(
      new configuratorApi.DatasetExistsError(existingDatasetId),
    )
    vi.mocked(configuratorApi.getDataset).mockResolvedValue({
      ...DATASET_READY,
      id: existingDatasetId,
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))
    fireEvent.click(screen.getByRole('button', { name: /profile this table/i }))

    expect(await screen.findByText('A dataset for this table already exists.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /open semantic layer/i })).toHaveAttribute(
      'href',
      '/datasets/new%20%2F%3F%23%25%20%26%20existing/settings',
    )
    expect(screen.getByRole('link', { name: /go to existing dataset/i })).toHaveAttribute(
      'href',
      '/datasets/new%20%2F%3F%23%25%20%26%20existing/conversations',
    )
    expect(configuratorApi.startConfigurator).not.toHaveBeenCalled()
  })

  it('has one current step while a resumed dataset loads and after loading fails', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([])
    let rejectDataset!: (error: Error) => void
    vi.mocked(configuratorApi.getDataset).mockReturnValue(new Promise((_, reject) => {
      rejectDataset = reject
    }))
    render(
      <MemoryRouter initialEntries={['/datasets/dataset-2/configure']}>
        <Routes>
          <Route path="/datasets/:datasetId/configure" element={<ConfiguratorPage />} />
        </Routes>
      </MemoryRouter>,
    )

    const progress = screen.getByRole('list', { name: 'Configurator progress' })
    expect(progress.querySelectorAll('[aria-current="step"]')).toHaveLength(1)
    expect(progress.querySelector('[aria-current="step"]')).toHaveAccessibleName('Clarify: 0 answered')

    // Let the independent connections request settle before rejecting dataset loading.
    await waitFor(() => expect(configuratorApi.listConnections).toHaveBeenCalled())
    await act(async () => rejectDataset(new Error('Dataset unavailable')))

    expect(await screen.findByText('Dataset unavailable')).toBeInTheDocument()
    expect(progress.querySelectorAll('[aria-current="step"]')).toHaveLength(1)
    expect(progress.querySelector('[aria-current="step"]')).toHaveAccessibleName('Clarify: 0 answered')
  })

  it('resumes configurator when the existing dataset is unfinished', async () => {
    let onEvent: ((event: {
      event: 'ask_clarification_started' | 'error'
      [key: string]: unknown
    }) => void) | null = null

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      { schema_name: 'public', table_name: 'orders', kind: 'table', row_estimate: 2_400, existing_dataset_id: null, existing_configurator_state: null },
    ])
    vi.mocked(configuratorApi.createDataset).mockRejectedValue(
      new configuratorApi.DatasetExistsError('dataset-2'),
    )
    vi.mocked(configuratorApi.getDataset).mockResolvedValue(DATASET_CLARIFYING)
    vi.mocked(createSSEClient).mockImplementation((_url, handler) => {
      onEvent = handler as typeof onEvent
      return { close: vi.fn() }
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))
    fireEvent.click(screen.getByRole('button', { name: /profile this table/i }))

    await waitFor(() => {
      expect(configuratorApi.getDataset).toHaveBeenCalledWith('dataset-2')
      expect(configuratorApi.startConfigurator).toHaveBeenCalledWith('dataset-2')
      expect(createSSEClient).toHaveBeenCalled()
    })

    await act(async () => {
      onEvent?.({
        event: 'ask_clarification_started',
        question: 'What does one row mean?',
        options: [],
      })
    })

    expect(await screen.findByText('What does one row mean?')).toBeInTheDocument()
    const progress = screen.getByRole('list', { name: 'Configurator progress' })
    expect(progress).toHaveTextContent('0 answered')
    expect(progress.querySelectorAll('[aria-current="step"]')).toHaveLength(1)
    expect(progress.querySelector('[aria-current="step"]')).toHaveAccessibleName('Clarify: 0 answered')
    expect(screen.queryByText('A dataset for this table already exists.')).not.toBeInTheDocument()
  })

  it('attaches to an already-running configurator when resume start conflicts', async () => {
    let onEvent: ((event: {
      event: 'ask_clarification_started' | 'error'
      [key: string]: unknown
    }) => void) | null = null

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      { schema_name: 'public', table_name: 'orders', kind: 'table', row_estimate: 2_400, existing_dataset_id: null, existing_configurator_state: null },
    ])
    vi.mocked(configuratorApi.createDataset).mockRejectedValue(
      new configuratorApi.DatasetExistsError('dataset-2'),
    )
    vi.mocked(configuratorApi.getDataset).mockResolvedValue(DATASET_CLARIFYING)
    vi.mocked(configuratorApi.startConfigurator).mockRejectedValue(
      new configuratorApi.ConfiguratorAlreadyRunningError(),
    )
    vi.mocked(createSSEClient).mockImplementation((_url, handler) => {
      onEvent = handler as typeof onEvent
      return { close: vi.fn() }
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))
    fireEvent.click(screen.getByRole('button', { name: /profile this table/i }))

    await waitFor(() => {
      expect(configuratorApi.startConfigurator).toHaveBeenCalledWith('dataset-2')
      expect(createSSEClient).toHaveBeenCalled()
    })

    await act(async () => {
      onEvent?.({
        event: 'ask_clarification_started',
        question: 'Which representative metric should we approve?',
        options: ['Signups → FTD conversion'],
      })
    })

    expect(
      await screen.findByText('Which representative metric should we approve?'),
    ).toBeInTheDocument()
    expect(screen.queryByText('A dataset for this table already exists.')).not.toBeInTheDocument()
  })

  // Cycle 14 — no back-link
  it('does not render a "Back to connections" link', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([])
    render(
      <MemoryRouter initialEntries={['/datasets/new']}>
        <ConfiguratorPage />
      </MemoryRouter>,
    )
    await waitFor(() => expect(screen.getByText(/create a new dataset/i)).toBeInTheDocument())
    expect(screen.queryByRole('link', { name: /back to connections/i })).not.toBeInTheDocument()
  })

  it('offers all installed databases and file import even when only file readers exist', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([
      { ...WAREHOUSE_CONN, engine: 'file', name: 'Imported snapshot' },
    ])

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    expect(await screen.findByText('No connections yet.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /select imported snapshot/i })).not.toBeInTheDocument()
    const guidance = screen.getByText(/Use read-only credentials for/)
    expect(guidance).toHaveTextContent(/PostgreSQL.*StarRocks/)
    for (const { label } of ENGINE_OPTIONS) expect(guidance).toHaveTextContent(label)
    expect(screen.getByRole('link', { name: 'Add a connection' })).toHaveAttribute(
      'href', '/connections/new',
    )
    expect(screen.getByRole('link', { name: 'Import a file' })).toHaveAttribute(
      'href', '/datasets/new?source=file',
    )
    const progress = screen.getByRole('list', { name: 'Configurator progress' })
    expect(progress.querySelectorAll('[role="listitem"]')).toHaveLength(4)
    expect(progress.querySelector('[aria-current="step"]')).toHaveAttribute(
      'aria-label',
      'Connection: Choose one',
    )
    expect(progress).toHaveTextContent('Connection')
    expect(progress).toHaveTextContent('Table')
    expect(progress).toHaveTextContent('Profile')
    expect(progress).toHaveTextContent('Clarify')
    expect(screen.getByRole('listitem', { name: 'Table' })).toBeInTheDocument()
    expect(screen.queryByText('Up next')).not.toBeInTheDocument()
    expect(screen.queryByText('Where does this data live?')).not.toBeInTheDocument()
  })

  it('fetches and renders a table preview once a row is selected', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([tableRef({ table_name: 'orders' })])
    vi.mocked(configuratorApi.previewRelation).mockResolvedValue({
      schema_name: 'public',
      table_name: 'orders',
      kind: 'table',
      row_estimate: 2_400,
      columns: [
        { name: 'id', data_type: 'integer' },
        { name: 'status', data_type: 'text' },
      ],
      sample_rows: [{ id: 1, status: 'paid' }],
      existing_dataset_id: null,
      existing_configurator_state: null,
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))

    await waitFor(() => {
      expect(configuratorApi.previewRelation).toHaveBeenCalledWith('conn-1', 'public', 'orders')
    })

    expect(await screen.findByText('Table · 2 columns · ~2K rows')).toBeInTheDocument()
    // "status" appears twice — the column chip and the sample table header.
    expect(screen.getAllByText('status')).toHaveLength(2)
    expect(screen.getByText('Sample — 1 of ~2K rows')).toBeInTheDocument()
    expect(screen.getByText('paid')).toBeInTheDocument()
    expect(screen.getByText('Not used by a dataset yet')).toBeInTheDocument()
  })

  it.each([undefined, 'workspace'] as const)('keeps existing Dataset access with %s setup', async (model_setup) => {
    // The whole point of the "in use" signal is that nobody profiles the same
    // table twice. A "Profile this table" CTA here has exactly one possible
    // outcome — a 409 — so the primary action must be the one that helps.
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([connectionSummary({ model_setup })])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      tableRef({
        table_name: 'orders',
        existing_dataset_id: 'ds-existing',
        existing_configurator_state: 'ready',
      }),
    ])
    vi.mocked(configuratorApi.previewRelation).mockResolvedValue({
      schema_name: 'public',
      table_name: 'orders',
      kind: 'table',
      row_estimate: 2_400,
      columns: [{ name: 'id', data_type: 'integer' }],
      sample_rows: [{ id: 1 }],
      existing_dataset_id: 'ds-existing',
      existing_configurator_state: 'ready',
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))

    const open = await screen.findByRole('link', { name: /open the existing dataset/i })
    expect(open).toHaveAttribute('href', '/datasets/ds-existing/conversations')
    expect(
      screen.queryByRole('button', { name: /profile this table/i }),
    ).not.toBeInTheDocument()
    expect(configuratorApi.createDataset).not.toHaveBeenCalled()
  })

  it('debounces rapid row-to-row navigation into a single preview request for the last row', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      tableRef({ table_name: 'orders' }),
      tableRef({ table_name: 'customers' }),
      tableRef({ table_name: 'shipments' }),
    ])
    vi.mocked(configuratorApi.previewRelation).mockResolvedValue({
      schema_name: 'public',
      table_name: 'shipments',
      kind: 'table',
      row_estimate: 100,
      columns: [],
      sample_rows: [],
      existing_dataset_id: null,
      existing_configurator_state: null,
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    await screen.findByRole('button', { name: /select public.orders/i })

    // Three selections in quick succession — no awaits between them — should
    // collapse into exactly one debounced fetch, for the last one highlighted.
    fireEvent.click(screen.getByRole('button', { name: /select public.orders/i }))
    fireEvent.click(screen.getByRole('button', { name: /select public.customers/i }))
    fireEvent.click(screen.getByRole('button', { name: /select public.shipments/i }))

    await waitFor(() => {
      expect(configuratorApi.previewRelation).toHaveBeenCalledTimes(1)
    })
    expect(configuratorApi.previewRelation).toHaveBeenCalledWith('conn-1', 'public', 'shipments')
  })

  it('never lets a slow, superseded preview response paint into the currently selected table panel', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      tableRef({ table_name: 'orders' }),
      tableRef({ table_name: 'customers' }),
    ])

    // Promise executors run synchronously, so this is assigned before the
    // `new Promise(...)` call below returns — definite-assignment asserted
    // rather than typed nullable to sidestep a TS control-flow narrowing
    // quirk on `let`s only ever reassigned from inside a nested closure.
    let resolveOrdersPreview!: (value: configuratorApi.RelationPreview) => void
    const ordersPreview = new Promise<configuratorApi.RelationPreview>((resolve) => {
      resolveOrdersPreview = resolve
    })

    vi.mocked(configuratorApi.previewRelation).mockImplementation((_connectionId, schema, table) => {
      if (table === 'orders') return ordersPreview
      return Promise.resolve({
        schema_name: schema,
        table_name: table,
        kind: 'table' as const,
        row_estimate: 500,
        columns: [{ name: 'email', data_type: 'text' }],
        sample_rows: [{ email: 'a@example.com' }],
        existing_dataset_id: null,
        existing_configurator_state: null,
      })
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))

    // Let the debounce settle so orders' fetch is genuinely in flight before
    // navigating away — this is the "still-loading response for a relation
    // the user has since moved past" case, not just a debounce collapse.
    await waitFor(() => {
      expect(configuratorApi.previewRelation).toHaveBeenCalledWith('conn-1', 'public', 'orders')
    })

    fireEvent.click(screen.getByRole('button', { name: /select public.customers/i }))

    // "email" appears twice — the column chip and the sample table header.
    await waitFor(() => expect(screen.getAllByText('email')).toHaveLength(2))

    // The slow orders response finally arrives — it must be dropped, not
    // painted over the customers panel that's now showing.
    resolveOrdersPreview({
      schema_name: 'public',
      table_name: 'orders',
      kind: 'table',
      row_estimate: 2_400,
      columns: [{ name: 'id', data_type: 'integer' }],
      sample_rows: [{ id: 1 }],
      existing_dataset_id: null,
      existing_configurator_state: null,
    })

    await Promise.resolve()
    expect(screen.getAllByText('email')).toHaveLength(2)
    expect(screen.queryByText('id')).not.toBeInTheDocument()
  })

  it('keeps "Profile this table" available when the preview fails to load', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([tableRef({ table_name: 'orders' })])
    vi.mocked(configuratorApi.previewRelation).mockRejectedValue(new Error('Preview query timed out.'))

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))

    expect(await screen.findByText(/Preview query timed out\./)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /profile this table/i })).toBeEnabled()
  })

  it.each([undefined, 'installation'] as const)('links to unfinished configuration with %s setup', async (model_setup) => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([connectionSummary({ model_setup })])
    vi.mocked(configuratorApi.listTables).mockResolvedValue([
      tableRef({
        table_name: 'orders',
        existing_dataset_id: 'ds-clarifying',
        existing_configurator_state: 'clarifying',
      }),
    ])
    vi.mocked(configuratorApi.previewRelation).mockResolvedValue({
      schema_name: 'public',
      table_name: 'orders',
      kind: 'table',
      row_estimate: 2_400,
      columns: [{ name: 'id', data_type: 'integer' }],
      sample_rows: [{ id: 1 }],
      existing_dataset_id: 'ds-clarifying',
      existing_configurator_state: 'clarifying',
    })

    render(<MemoryRouter><ConfiguratorPage /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: /select warehouse/i }))
    fireEvent.click(await screen.findByRole('button', { name: /select public.orders/i }))

    const continueLink = await screen.findByRole('link', { name: /continue configuration/i })
    expect(continueLink).toHaveAttribute('href', '/datasets/ds-clarifying/configure')
    expect(
      screen.queryByRole('button', { name: /profile this table/i }),
    ).not.toBeInTheDocument()
    expect(
      screen.queryByRole('link', { name: /open the existing dataset/i }),
    ).not.toBeInTheDocument()
    expect(screen.getByText('This table is still being configured.')).toBeInTheDocument()
  })

  it('hydrates prior Q&A and the pending question from the configure deep link', async () => {
    const answeredId = 'q-1'
    const pendingId = 'q-8'

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.getDataset).mockResolvedValue(DATASET_CLARIFYING)
    vi.mocked(configuratorApi.getConfiguratorSession).mockResolvedValue({
      session: {
        status: 'waiting',
        last_error: null,
        resumable_state: { next_question_id: pendingId },
      },
      events: [
        {
          event: {
            event_type: 'question',
            question_id: answeredId,
            prompt: 'What does one row mean?',
            options: ['One order', 'One line'],
          },
        },
        {
          event: {
            event_type: 'answer',
            question_id: answeredId,
            answer_id: 'a-1',
            value: 'One order',
          },
        },
        {
          event: {
            event_type: 'question',
            question_id: pendingId,
            prompt: 'Which representative metric should we approve?',
            options: ['Signups → FTD conversion', 'All three'],
          },
        },
      ],
    })
    vi.mocked(createSSEClient).mockReturnValue({ close: vi.fn() })

    render(
      <MemoryRouter initialEntries={['/datasets/dataset-2/configure']}>
        <Routes>
          <Route path="/datasets/:datasetId/configure" element={<ConfiguratorPage />} />
          <Route path="/datasets/:datasetId/settings" element={<div>settings</div>} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText('Continue configuration')).toBeInTheDocument()
    expect(await screen.findByText('What does one row mean?')).toBeInTheDocument()
    expect(screen.getByText('One order')).toBeInTheDocument()
    expect(
      await screen.findByText('Which representative metric should we approve?'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^continue$/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /finish now/i })).toBeInTheDocument()
    expect(screen.queryByLabelText('Search tables')).not.toBeInTheDocument()
    await waitFor(() => {
      expect(configuratorApi.startConfigurator).toHaveBeenCalledWith('dataset-2')
      expect(createSSEClient).toHaveBeenCalled()
    })
  })

  it('replaces a hydrated pending question when a later SSE question arrives', async () => {
    let onEvent: ((event: {
      event: 'ask_clarification_started'
      [key: string]: unknown
    }) => void) | null = null
    const pendingId = 'q-69'

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.getDataset).mockResolvedValue(DATASET_CLARIFYING)
    vi.mocked(configuratorApi.getConfiguratorSession).mockResolvedValue({
      session: {
        status: 'waiting',
        last_error: null,
        resumable_state: { next_question_id: pendingId },
      },
      events: [
        {
          event: {
            event_type: 'question',
            question_id: pendingId,
            prompt: 'Retry finalization now?',
            options: ['Retry finalization now', 'Skip finalization and stop'],
          },
        },
      ],
    })
    vi.mocked(createSSEClient).mockImplementation((_url, handler) => {
      onEvent = handler as typeof onEvent
      return { close: vi.fn() }
    })

    render(
      <MemoryRouter initialEntries={['/datasets/dataset-2/configure']}>
        <Routes>
          <Route path="/datasets/:datasetId/configure" element={<ConfiguratorPage />} />
          <Route path="/datasets/:datasetId/settings" element={<div>settings</div>} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText('Retry finalization now?')).toBeInTheDocument()

    await act(async () => {
      onEvent?.({
        event: 'ask_clarification_started',
        question_id: 'q-rs',
        question:
          "I'm reading rs as revshare revenue, sls as a flat payout, and adj as a manual adjustment. Is that right?",
        options: ['Correct as described', 'Different entirely'],
      })
    })

    expect(
      await screen.findByText(/I'm reading rs as revshare revenue/),
    ).toBeInTheDocument()
    expect(screen.queryByText('Retry finalization now?')).not.toBeInTheDocument()
    expect(
      screen.getByRole('radio', { name: 'Correct as described' }),
    ).toBeInTheDocument()
  })

  it('restarts the configurator when answering finds no in-memory session', async () => {
    const pendingId = 'q-69'

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.getDataset).mockResolvedValue(DATASET_CLARIFYING)
    vi.mocked(configuratorApi.getConfiguratorSession).mockResolvedValue({
      session: {
        status: 'waiting',
        last_error: null,
        resumable_state: { next_question_id: pendingId },
      },
      events: [
        {
          event: {
            event_type: 'question',
            question_id: pendingId,
            prompt: 'Retry finalization now?',
            options: ['Retry finalization now', 'Skip finalization and stop'],
          },
        },
      ],
    })
    vi.mocked(configuratorApi.postAnswer)
      .mockRejectedValueOnce(
        new Error('No active configurator session for this dataset'),
      )
      .mockResolvedValue(undefined)
    vi.mocked(createSSEClient).mockReturnValue({ close: vi.fn() })

    render(
      <MemoryRouter initialEntries={['/datasets/dataset-2/configure']}>
        <Routes>
          <Route path="/datasets/:datasetId/configure" element={<ConfiguratorPage />} />
          <Route path="/datasets/:datasetId/settings" element={<div>settings</div>} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText('Retry finalization now?')).toBeInTheDocument()
    await waitFor(() => {
      expect(configuratorApi.startConfigurator).toHaveBeenCalledTimes(1)
    })
    fireEvent.click(screen.getByRole('radio', { name: 'Retry finalization now' }))
    fireEvent.click(screen.getByRole('button', { name: /^continue$/i }))

    await waitFor(() => {
      expect(configuratorApi.startConfigurator).toHaveBeenCalledTimes(2)
      expect(configuratorApi.postAnswer).toHaveBeenCalledTimes(2)
    })
    expect(configuratorApi.postAnswer).toHaveBeenLastCalledWith(
      'dataset-2',
      'Retry finalization now',
      pendingId,
    )
  })

  it('keeps the pending question answerable if the stream drops while waiting', async () => {
    const answeredId = 'q-1'
    const pendingId = 'q-8'
    let streamOptions:
      | { onTransportError?: (event: Event) => void }
      | undefined

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.getDataset).mockResolvedValue(DATASET_CLARIFYING)
    vi.mocked(configuratorApi.getConfiguratorSession).mockResolvedValue({
      session: {
        status: 'waiting',
        last_error: null,
        resumable_state: { next_question_id: pendingId },
      },
      events: [
        {
          event: {
            event_type: 'question',
            question_id: answeredId,
            prompt: 'What does one row mean?',
            options: ['One order', 'One line'],
          },
        },
        {
          event: {
            event_type: 'answer',
            question_id: answeredId,
            answer_id: 'a-1',
            value: 'One order',
          },
        },
        {
          event: {
            event_type: 'question',
            question_id: pendingId,
            prompt: 'Which representative metric should we approve?',
            options: ['Signups → FTD conversion', 'All three'],
          },
        },
      ],
    })
    vi.mocked(createSSEClient).mockImplementation((_url, _handler, options) => {
      streamOptions = options as typeof streamOptions
      return { close: vi.fn() }
    })

    render(
      <MemoryRouter initialEntries={['/datasets/dataset-2/configure']}>
        <Routes>
          <Route path="/datasets/:datasetId/configure" element={<ConfiguratorPage />} />
          <Route path="/datasets/:datasetId/settings" element={<div>settings</div>} />
        </Routes>
      </MemoryRouter>,
    )

    expect(
      await screen.findByText('Which representative metric should we approve?'),
    ).toBeInTheDocument()
    await waitFor(() => {
      expect(streamOptions?.onTransportError).toEqual(expect.any(Function))
    })

    await act(async () => {
      streamOptions?.onTransportError?.(new Event('error'))
    })
    await act(async () => {
      streamOptions?.onTransportError?.(new Event('error'))
    })
    await act(async () => {
      streamOptions?.onTransportError?.(new Event('error'))
    })

    expect(
      screen.queryByText('The configurator stream disconnected unexpectedly.'),
    ).not.toBeInTheDocument()
    expect(
      screen.getByText('Which representative metric should we approve?'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^continue$/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /finish now/i })).toBeInTheDocument()
  })

  it('replaces a stale pending question from the durable session after the stream drops', async () => {
    const staleId = 'q-8'
    const liveId = 'q-69'
    let streamOptions:
      | { onTransportError?: (event: Event) => void }
      | undefined

    vi.mocked(configuratorApi.listConnections).mockResolvedValue([WAREHOUSE_CONN])
    vi.mocked(configuratorApi.getDataset).mockResolvedValue(DATASET_CLARIFYING)
    vi.mocked(configuratorApi.getConfiguratorSession)
      .mockResolvedValueOnce({
        session: {
          status: 'waiting',
          last_error: null,
          resumable_state: { next_question_id: staleId },
        },
        events: [
          {
            event: {
              event_type: 'question',
              question_id: staleId,
              prompt: 'Which representative metric should we approve?',
              options: ['Signups → FTD conversion', 'All three'],
            },
          },
        ],
      })
      .mockResolvedValue({
        session: {
          status: 'waiting',
          last_error: null,
          resumable_state: { next_question_id: liveId },
        },
        events: [
          {
            event: {
              event_type: 'question',
              question_id: staleId,
              prompt: 'Which representative metric should we approve?',
              options: ['Signups → FTD conversion', 'All three'],
            },
          },
          {
            event: {
              event_type: 'answer',
              question_id: staleId,
              answer_id: 'a-8',
              value: 'All three',
            },
          },
          {
            event: {
              event_type: 'question',
              question_id: liveId,
              prompt: 'Retry finalization now?',
              options: ['Retry finalization now', 'Skip finalization and stop'],
            },
          },
        ],
      })
    vi.mocked(createSSEClient).mockImplementation((_url, _handler, options) => {
      streamOptions = options as typeof streamOptions
      return { close: vi.fn() }
    })

    render(
      <MemoryRouter initialEntries={['/datasets/dataset-2/configure']}>
        <Routes>
          <Route path="/datasets/:datasetId/configure" element={<ConfiguratorPage />} />
          <Route path="/datasets/:datasetId/settings" element={<div>settings</div>} />
        </Routes>
      </MemoryRouter>,
    )

    expect(
      await screen.findByText('Which representative metric should we approve?'),
    ).toBeInTheDocument()

    await waitFor(() => {
      expect(streamOptions?.onTransportError).toEqual(expect.any(Function))
    })

    await act(async () => {
      streamOptions?.onTransportError?.(new Event('error'))
    })

    expect(await screen.findByText('Retry finalization now?')).toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'All three' }),
    ).not.toBeInTheDocument()
    expect(screen.getByText('All three')).toBeInTheDocument()
  })

  it('shows the dataset ready card on the configure deep link instead of settings', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([])
    vi.mocked(configuratorApi.getDataset).mockResolvedValue({
      ...DATASET_READY,
      id: 'dataset-ready',
      model_setup: 'workspace',
    })

    render(
      <MemoryRouter initialEntries={['/datasets/dataset-ready/configure']}>
        <Routes>
          <Route path="/datasets/:datasetId/configure" element={<ConfiguratorPage />} />
          <Route
            path="/datasets/:datasetId/settings"
            element={<div data-testid="settings-page">settings</div>}
          />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText('Dataset ready')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Dataset ready' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /start asking questions/i })).toBeInTheDocument()
    expect(screen.queryByTestId('settings-page')).not.toBeInTheDocument()
    expect(screen.queryByRole('list', { name: 'Configurator progress' })).not.toBeInTheDocument()
    expect(configuratorApi.startConfigurator).not.toHaveBeenCalled()
  })

  it('keeps the setup header and one active rail step when recovery still returns a pending dataset', async () => {
    vi.mocked(configuratorApi.listConnections).mockResolvedValue([])
    vi.mocked(configuratorApi.getDataset)
      .mockResolvedValueOnce(DATASET_CLARIFYING)
      .mockResolvedValueOnce(DATASET_PENDING)
    vi.mocked(configuratorApi.getConfiguratorSession).mockResolvedValue({
      session: { status: 'finalized', last_error: null, resumable_state: { next_question_id: null } },
      events: [],
    })

    render(
      <MemoryRouter initialEntries={['/datasets/dataset-2/configure']}>
        <Routes>
          <Route path="/datasets/:datasetId/configure" element={<ConfiguratorPage />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByRole('heading', { name: 'Continue configuration' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Dataset ready' })).not.toBeInTheDocument()
    const progress = screen.getByRole('list', { name: 'Configurator progress' })
    expect(progress.querySelectorAll('[aria-current="step"]')).toHaveLength(1)
    expect(progress.querySelector('[aria-current="step"]')).toHaveAccessibleName(
      'Clarify: 0 answered',
    )
  })
})

describe('ProfileTrace receipt', () => {
  it('shows a Finish now button in the receipt row when profiling completed with zero questions, wired to onFinalize', () => {
    const onFinalize = vi.fn()
    const items: TraceItem[] = [
      {
        kind: 'step',
        stepId: 's1',
        queryId: 'q1',
        label: 'Discovered tables',
        state: 'done',
        rowCount: 3,
        durationMs: 120,
      },
    ]

    render(
      <ProfileTrace
        isFinalizing={false}
        items={items}
        onFinalize={onFinalize}
        profileComplete
        profileDurationMs={4200}
        showFinalize
      />,
    )

    expect(screen.getByText('Profile complete')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /finish now/i }))
    expect(onFinalize).toHaveBeenCalledTimes(1)
  })

  it('hides the Finish now button once a clarification question exists', () => {
    render(
      <ProfileTrace
        isFinalizing={false}
        items={[]}
        onFinalize={vi.fn()}
        profileComplete
        profileDurationMs={1000}
        showFinalize={false}
      />,
    )

    expect(screen.getByText('Profile complete')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /finish now/i })).not.toBeInTheDocument()
  })

  it('toggles the expanded trace rows via "View trace"', () => {
    const items: TraceItem[] = [
      { kind: 'commentary', id: 'c1', text: 'Timestamps look like UTC.' },
    ]

    render(
      <ProfileTrace
        isFinalizing={false}
        items={items}
        onFinalize={vi.fn()}
        profileComplete
        profileDurationMs={2000}
        showFinalize={false}
      />,
    )

    expect(screen.queryByText('Timestamps look like UTC.')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /view trace/i }))
    expect(screen.getByText('Timestamps look like UTC.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /view trace/i }))
    expect(screen.queryByText('Timestamps look like UTC.')).not.toBeInTheDocument()
  })
})
