import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom'

import { DatasetSettingsPage } from '@/features/dataset-settings/DatasetSettingsPage'
import * as datasetSettingsApi from '@/features/dataset-settings/api'
import type { DatasetSettingsRecord } from '@/features/dataset-settings/api'
import * as capabilityContext from '@/lib/useCapabilities'

vi.mock('@/lib/useCapabilities', () => ({
  useCapabilities: vi.fn(),
}))

vi.mock('@/features/dataset-settings/api', () => ({
  getDatasetSettings: vi.fn(),
  patchSemanticLayer: vi.fn(),
  getDrift: vi.fn(),
  dismissDrift: vi.fn(),
  acceptDrift: vi.fn(),
  getDatasetSchema: vi.fn(),
}))

function renderPage(datasetId = 'dataset-1', hash = '') {
  return render(
    <MemoryRouter initialEntries={[`/datasets/${datasetId}/settings${hash}`]}>
      <Routes>
        <Route
          path="/datasets/:datasetId/settings"
          element={<DatasetSettingsPage />}
        />
      </Routes>
    </MemoryRouter>,
  )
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

function ChatRouteProbe() {
  const navigate = useNavigate()

  return (
    <>
      <LocationProbe testId="starter-question-chat-route" />
      <button type="button" onClick={() => navigate(-1)}>
        Back
      </button>
    </>
  )
}

const profilingData = {
  row_count: 18234,
  column_count: 3,
  profiled_at: '2026-01-01T00:00:00Z',
  columns: [
    {
      name: 'ordered_at',
      data_type: 'timestamp with time zone',
      nullable_fraction: 0.0,
      n_distinct: -0.92,
      top_values: [],
      min_value: '2023-01-01 00:00:00+00',
      max_value: '2026-04-30 23:59:00+00',
    },
    {
      name: 'status',
      data_type: 'varchar',
      nullable_fraction: 0.05,
      n_distinct: 4,
      top_values: ['pending', 'shipped', 'delivered'],
      min_value: null,
      max_value: null,
    },
    {
      name: 'amount',
      data_type: 'numeric',
      nullable_fraction: 0.0,
      n_distinct: 1200,
      top_values: [],
      min_value: '0.01',
      max_value: '9999.99',
    },
  ],
  sample_rows: [
    { ordered_at: '2024-01-12 09:14:00+00', status: 'pending', amount: 99.0 },
    { ordered_at: '2024-01-13 10:00:00+00', status: 'shipped', amount: 149.0 },
  ],
}

const baseDataset: DatasetSettingsRecord = {
  id: 'dataset-1',
  workspace_id: 'workspace-1',
  connection_id: 'connection-1',
  schema_name: 'sales',
  table_name: 'orders',
  kind: 'table',
  profiling: profilingData,
  semantic_layer: {
    version: 1,
    table: {
      purpose: 'Sales orders',
      business_context: 'Created when a customer completes checkout.',
      grain: 'one row per order',
      canonical_timestamp: 'ordered_at',
    },
    columns: [
      {
        name: 'ordered_at',
        type: 'timestamp with time zone',
        description: 'When the order was placed.',
        business_context: '',
        role: 'timestamp',
        unit: null,
        currency: null,
        synonyms: ['created_at', 'order_date'],
        nullable_meaning: null,
        enum_values: {},
        confidence: 'high',
        stats_source: 'pg_stats',
      },
      {
        name: 'status',
        type: 'varchar',
        description: 'Order lifecycle state.',
        business_context: '',
        role: 'dimension',
        unit: null,
        currency: null,
        synonyms: null,
        nullable_meaning: null,
        enum_values: { pending: 'Not yet fulfilled', shipped: 'In transit' },
        confidence: 'high',
        stats_source: 'pg_stats',
      },
      {
        name: 'amount',
        type: 'numeric',
        description: 'Total order value.',
        business_context: '',
        role: 'metric',
        unit: null,
        currency: 'USD',
        synonyms: null,
        nullable_meaning: null,
        enum_values: {},
        confidence: 'high',
        stats_source: 'pg_stats',
      },
    ],
    notes_for_insight_agent: 'Always filter by status = shipped for revenue.',
    glossary: {},
  },
  quality_score: 8,
  starter_questions: ['How many orders last month?', 'Top products by revenue?'],
  schema_version: 'v1',
  configurator_state: 'ready',
  can_view_trace: true,
  can_edit_semantic_layer: true,
  can_chat: true,
  can_manage_access: true,
  dataset_refresh_paused: false,
}

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(capabilityContext.useCapabilities).mockReturnValue({
    hasCapability: () => true,
    hasAnyCapability: () => true,
  })
  vi.mocked(datasetSettingsApi.getDatasetSettings).mockResolvedValue({
    dataset: baseDataset,
    etag: '"v1:etag-1"',
  })
  vi.mocked(datasetSettingsApi.patchSemanticLayer).mockResolvedValue({
    dataset: baseDataset,
    etag: '"v1:etag-2"',
  })
  vi.mocked(datasetSettingsApi.getDrift).mockResolvedValue({
    additive: [],
    modifying: [],
    destructive: [],
    checked_at: null,
  })
  vi.mocked(datasetSettingsApi.dismissDrift).mockResolvedValue(baseDataset)
  vi.mocked(datasetSettingsApi.acceptDrift).mockResolvedValue(baseDataset)
  vi.mocked(datasetSettingsApi.getDatasetSchema).mockResolvedValue([
    { name: 'ordered_at', data_type: 'timestamp with time zone', is_nullable: false, column_default: null },
    { name: 'status', data_type: 'varchar', is_nullable: true, column_default: null },
    { name: 'amount', data_type: 'numeric', is_nullable: false, column_default: null },
  ])
})

// ---------------------------------------------------------------------------
// 1. With profiling present (Schema tab = default)
// ---------------------------------------------------------------------------

describe('with profiling data', () => {
  it('renders the profiled facts strip (rows, columns, completeness, grain) with no quality score', async () => {
    renderPage()

    expect(await screen.findByText('Rows')).toBeInTheDocument()
    expect(screen.getByText('18,234')).toBeInTheDocument()
    expect(screen.getByText('3')).toBeInTheDocument()
    expect(screen.getByText('Completeness')).toBeInTheDocument()
    // mean null fraction across the 3 columns = 0.0167 -> 98%, ~2% avg null
    expect(screen.getByText('98%')).toBeInTheDocument()
    expect(screen.getByText(/avg 2% null across columns/)).toBeInTheDocument()
    expect(screen.getByText('Grain')).toBeInTheDocument()
    expect(screen.getByText('one row per order')).toBeInTheDocument()

    // The quality score is gone entirely — not just hidden.
    expect(screen.queryByText(/Quality/)).not.toBeInTheDocument()
    expect(screen.queryByText('8/10')).not.toBeInTheDocument()
  })

  it('renders starter questions as clickable rows that prefill chat', async () => {
    renderPage()

    const first = await screen.findByRole('link', {
      name: /How many orders last month\?/,
    })
    expect(first).toHaveAttribute(
      'href',
      expect.stringContaining(
        `/datasets/dataset-1/conversations?q=${encodeURIComponent('How many orders last month?')}`,
      ),
    )

    const second = screen.getByRole('link', { name: /Top products by revenue\?/ })
    expect(second).toHaveAttribute(
      'href',
      expect.stringContaining(
        `/datasets/dataset-1/conversations?q=${encodeURIComponent('Top products by revenue?')}`,
      ),
    )
  })

  it('pushes an exactly encoded starter question without carrying Settings query, hash, or state', async () => {
    const datasetId = 'new /?#% & settings'
    const question = 'What / ? # % &'
    const initialEntry = {
      pathname: '/datasets/new%20%2F%3F%23%25%20%26%20settings/settings',
      search: '?q=old&q=duplicate&from=settings',
      hash: '#schema',
      state: { source: 'settings' },
    }

    vi.mocked(datasetSettingsApi.getDatasetSettings).mockResolvedValue({
      dataset: { ...baseDataset, id: datasetId, starter_questions: [question] },
      etag: '"v1:etag-1"',
    })

    render(
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route
            path="/datasets/:datasetId/settings"
            element={
              <>
                <DatasetSettingsPage />
                <LocationProbe testId="starter-question-settings-route" />
              </>
            }
          />
          <Route path="/datasets/:datasetId/conversations" element={<ChatRouteProbe />} />
        </Routes>
      </MemoryRouter>,
    )

    const link = await screen.findByRole('link', { name: question })
    expect(link).toHaveAttribute(
      'href',
      '/datasets/new%20%2F%3F%23%25%20%26%20settings/conversations?q=What%20%2F%20%3F%20%23%20%25%20%26',
    )

    await userEvent.click(link)

    expect(screen.getByTestId('starter-question-chat-route').textContent).toBe(
      JSON.stringify({
        pathname: '/datasets/new%20%2F%3F%23%25%20%26%20settings/conversations',
        search: '?q=What%20%2F%20%3F%20%23%20%25%20%26',
        hash: '',
        state: null,
      }),
    )

    await userEvent.click(screen.getByRole('button', { name: 'Back' }))

    expect(screen.getByTestId('starter-question-settings-route').textContent).toBe(
      JSON.stringify(initialEntry),
    )
  })

  it('hides the starter questions section when there are none', async () => {
    vi.mocked(datasetSettingsApi.getDatasetSettings).mockResolvedValue({
      dataset: { ...baseDataset, starter_questions: [] },
      etag: '"v1:etag-1"',
    })

    renderPage()

    await screen.findByText('Rows')
    expect(screen.queryByText('Starter questions')).not.toBeInTheDocument()
  })

  it('renders the Sample rows summary closed by default and expands on click', async () => {
    renderPage()

    const summary = await screen.findByText('Sample rows', { exact: false })
    expect(screen.getByText('2 of 10 cached')).toBeInTheDocument()
    // jsdom renders <details> content regardless of open state; verify the
    // summary element itself is present and the details has no open attribute
    const details = summary.closest('details')
    expect(details).not.toHaveAttribute('open')

    await userEvent.click(screen.getByText('Preview data'))
    expect(details).toHaveAttribute('open')
  })

  it('renders columns table on the Schema tab with type, nullable and range data', async () => {
    renderPage()

    await screen.findByText('Rows')

    // type badge visible in SchemaColumnsTable — wait for live schema fetch to complete
    expect((await screen.findAllByText('varchar')).length).toBeGreaterThanOrEqual(1)
    // nullable % for status (0.05 → 5% null)
    expect(screen.getByText('5% null')).toBeInTheDocument()
    // top values for status rendered in Range/sample cell
    expect(screen.getByText(/pending, shipped, delivered/)).toBeInTheDocument()
  })

  it('filters the columns table by name and shows an honest empty state on no match', async () => {
    renderPage()

    const filterInput = await screen.findByPlaceholderText('Filter columns…')
    // Scope to the columns section: the (collapsed) sample-rows table shares
    // the same column names in its header row, since jsdom renders <details>
    // content regardless of its open state.
    const columnsSection = filterInput.closest('section')!

    await userEvent.type(filterInput, 'status')

    expect(within(columnsSection).getByText('status')).toBeInTheDocument()
    expect(within(columnsSection).queryByText('ordered_at')).not.toBeInTheDocument()

    await userEvent.clear(filterInput)
    await userEvent.type(filterInput, 'no-such-column')

    expect(within(columnsSection).getByText(/no columns match/i)).toBeInTheDocument()
  })

  it('the Describe affordance on a column row jumps to the Semantic layer tab', async () => {
    renderPage()

    const describeLinks = await screen.findAllByText('Describe')
    await userEvent.click(describeLinks[0])

    expect(
      await screen.findByRole('button', { name: 'Table narrative' }),
    ).toHaveAttribute('aria-pressed', 'true')
  })

  it('renders the table grain and canonical_timestamp fields on the semantic tab', async () => {
    renderPage('dataset-1', '#semantic')

    const grainInput = await screen.findByLabelText('Table grain')
    expect(grainInput).toHaveValue('one row per order')

    const tsInput = screen.getByLabelText('Canonical timestamp')
    expect(tsInput).toHaveValue('ordered_at')
  })

  it('renders notes for insight agent on the semantic tab', async () => {
    renderPage('dataset-1', '#semantic')

    const notesField = await screen.findByLabelText('Notes for insight agent')
    expect(notesField).toHaveValue('Always filter by status = shipped for revenue.')
  })
})

// ---------------------------------------------------------------------------
// 2. Without profiling
// ---------------------------------------------------------------------------

describe('without profiling data', () => {
  it('does not render the profiled facts strip, starter questions, or sample rows', async () => {
    vi.mocked(datasetSettingsApi.getDatasetSettings).mockResolvedValue({
      dataset: { ...baseDataset, profiling: {}, quality_score: null, starter_questions: null },
      etag: '"v1:etag-1"',
    })

    renderPage()

    await screen.findAllByText('sales.orders')

    expect(screen.queryByText('Rows')).not.toBeInTheDocument()
    expect(screen.queryByText('Completeness')).not.toBeInTheDocument()
    expect(screen.queryByText('Sample rows', { exact: false })).not.toBeInTheDocument()
    expect(screen.queryByText('Starter questions')).not.toBeInTheDocument()
  })

  it('shows live schema columns with no stats when profiling is absent', async () => {
    vi.mocked(datasetSettingsApi.getDatasetSettings).mockResolvedValue({
      dataset: { ...baseDataset, profiling: {} },
      etag: '"v1:etag-1"',
    })

    renderPage()

    // Column names from the live schema fetch are visible
    await screen.findByText('ordered_at')
    expect(screen.getByText('status')).toBeInTheDocument()
    expect(screen.getByText('amount')).toBeInTheDocument()
    // The hint that stats are unavailable should appear
    expect(screen.getByText(/profiling stats unavailable/i)).toBeInTheDocument()
    // The profiled facts strip should not render (no row_count)
    expect(screen.queryByText('Rows')).not.toBeInTheDocument()
  })

  it('renders empty state when the live schema returns no columns', async () => {
    vi.mocked(datasetSettingsApi.getDatasetSettings).mockResolvedValue({
      dataset: { ...baseDataset, profiling: {} },
      etag: '"v1:etag-1"',
    })
    vi.mocked(datasetSettingsApi.getDatasetSchema).mockResolvedValue([])

    renderPage()

    expect(await screen.findByText(/no columns found for this table/i)).toBeInTheDocument()
  })

  it('still renders semantic layer form fields on the semantic tab', async () => {
    vi.mocked(datasetSettingsApi.getDatasetSettings).mockResolvedValue({
      dataset: { ...baseDataset, profiling: {} },
      etag: '"v1:etag-1"',
    })

    renderPage('dataset-1', '#semantic')

    expect(await screen.findByLabelText('Table purpose')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Columns' }))
    expect(screen.getByText('ordered_at')).toBeInTheDocument()
  })
})

// ---------------------------------------------------------------------------
// 3. Advanced disclosure interaction (semantic tab)
// ---------------------------------------------------------------------------

describe('column advanced fields disclosure', () => {
  it('shows the disclosure summary and opens to reveal role input', async () => {
    renderPage('dataset-1', '#semantic')

    await userEvent.click(await screen.findByRole('button', { name: 'Columns' }))

    const summaries = screen.getAllByText('Show advanced fields')
    expect(summaries.length).toBeGreaterThan(0)

    // Click the first column's disclosure (ordered_at — role: "timestamp")
    await userEvent.click(summaries[0])

    const roleInput = screen.getAllByLabelText('Role')[0]
    expect(roleInput).toHaveValue('timestamp')
  })

  it('shows comma-separated synonyms in the synonyms input', async () => {
    renderPage('dataset-1', '#semantic')

    await userEvent.click(await screen.findByRole('button', { name: 'Columns' }))

    const summaries = screen.getAllByText('Show advanced fields')
    await userEvent.click(summaries[0])

    const synonymsInput = screen.getAllByLabelText(/synonyms/i)[0]
    expect(synonymsInput).toHaveValue('created_at, order_date')
  })

  it('renders enum_values as a read-only definition list', async () => {
    renderPage('dataset-1', '#semantic')

    await userEvent.click(await screen.findByRole('button', { name: 'Columns' }))

    // status column (index 1) has enum_values; click its disclosure
    const summaries = screen.getAllByText('Show advanced fields')
    await userEvent.click(summaries[1])

    // scope to the status column's <details> to avoid matching the stats line
    const disclosure = summaries[1].closest('details')!
    expect(within(disclosure).getAllByText('pending').length).toBeGreaterThanOrEqual(1)
    expect(within(disclosure).getByText('Not yet fulfilled')).toBeInTheDocument()
  })
})

// ---------------------------------------------------------------------------
// 4. Save patch round-trip
// ---------------------------------------------------------------------------

describe('save patch round-trip', () => {
  it('patch includes new table fields and advanced column fields', async () => {
    renderPage('dataset-1', '#semantic')

    const grainInput = await screen.findByLabelText('Table grain')
    await userEvent.clear(grainInput)
    await userEvent.type(grainInput, 'one row per transaction')

    await userEvent.click(screen.getByRole('button', { name: /save semantic layer/i }))

    await waitFor(() => {
      const call = vi.mocked(datasetSettingsApi.patchSemanticLayer).mock.calls[0]
      const patch = call[1] as Record<string, unknown>
      const table = patch.table as Record<string, unknown>

      expect(table.grain).toBe('one row per transaction')
      expect(table.canonical_timestamp).toBe('ordered_at')
      expect(patch.notes_for_insight_agent).toBe(
        'Always filter by status = shipped for revenue.',
      )

      const columns = patch.columns as Array<Record<string, unknown>>
      expect(columns[0].role).toBe('timestamp')
      expect(columns[0].synonyms).toEqual(['created_at', 'order_date'])
      expect(columns[2].currency).toBe('USD')
    })
  })

  it('disables all new inputs in read-only mode', async () => {
    vi.mocked(datasetSettingsApi.getDatasetSettings).mockResolvedValue({
      dataset: { ...baseDataset, can_edit_semantic_layer: false },
      etag: '"v1:etag-1"',
    })

    renderPage('dataset-1', '#semantic')

    expect(await screen.findByLabelText('Table grain')).toBeDisabled()
    expect(screen.getByLabelText('Canonical timestamp')).toBeDisabled()
    expect(screen.getByLabelText('Notes for insight agent')).toBeDisabled()
  })
})
