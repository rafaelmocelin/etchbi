import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import { DatasetSettingsPage } from '@/features/dataset-settings/DatasetSettingsPage'
import * as datasetSettingsApi from '@/features/dataset-settings/api'
import { routePath } from '@/lib/routePolicy'
import * as capabilityContext from '@/lib/useCapabilities'

vi.mock('@/lib/useCapabilities', () => ({
  useCapabilities: vi.fn(),
}))

vi.mock('@/features/dataset-settings/api', () => ({
  getDatasetSettings: vi.fn(),
  patchSemanticLayer: vi.fn(),
  getDrift: vi.fn(),
  checkDrift: vi.fn(),
  dismissDrift: vi.fn(),
  acceptDrift: vi.fn(),
  getDatasetSchema: vi.fn(),
  listDatasetAccess: vi.fn(),
  setDatasetAccess: vi.fn(),
  revokeDatasetAccess: vi.fn(),
  DatasetSettingsApiError: class DatasetSettingsApiError extends Error {
    status: number
    code: string

    constructor(status: number, code: string, message: string) {
      super(message)
      this.name = 'DatasetSettingsApiError'
      this.status = status
      this.code = code
    }
  },
}))

type LoadedSettings = Awaited<
  ReturnType<typeof datasetSettingsApi.getDatasetSettings>
>

function renderDatasetSettingsPage(datasetId = 'dataset-1', hash = '') {
  return render(
    <MemoryRouter initialEntries={[`/datasets/${datasetId}/settings${hash}`]}>
      <Routes>
        <Route
          path="/datasets/:datasetId/settings"
          element={<DatasetSettingsPage />}
        />
        <Route
          path="/datasets/:datasetId/configure"
          element={<div data-testid="configure-page">Configure</div>}
        />
      </Routes>
    </MemoryRouter>,
  )
}

const editableDataset = {
  id: 'dataset-1',
  workspace_id: 'workspace-1',
  connection_id: 'connection-1',
  schema_name: 'sales',
  table_name: 'orders',
  kind: 'table' as const,
  profiling: {},
  semantic_layer: {
    version: 1,
    table: {
      purpose: 'Sales orders',
      business_context: 'Created when a customer completes checkout.',
    },
    columns: [
      {
        name: 'status',
        type: 'varchar',
        description: 'Order lifecycle state.',
        business_context: 'Used by support and fulfillment teams.',
      },
    ],
    glossary: {
      'net revenue': 'Revenue after refunds.',
    },
    default_time_dimension: 'ordered_at',
  },
  quality_score: 8,
  starter_questions: ['How many orders were placed last month?'],
  schema_version: 'v1',
  configurator_state: 'ready',
  can_view_trace: true,
  can_edit_semantic_layer: true,
  can_chat: true,
  can_manage_access: false,
  dataset_refresh_paused: false,
}

describe('DatasetSettingsPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue({
      hasCapability: () => true,
      hasAnyCapability: () => true,
    })
    vi.mocked(datasetSettingsApi.getDatasetSettings).mockResolvedValue({
      dataset: editableDataset,
      etag: '"v1:etag-1"',
    })
    vi.mocked(datasetSettingsApi.patchSemanticLayer).mockResolvedValue({
      dataset: editableDataset,
      etag: '"v1:etag-2"',
    })
    vi.mocked(datasetSettingsApi.getDrift).mockResolvedValue({
      additive: [],
      modifying: [],
      destructive: [],
      checked_at: null,
    })
    vi.mocked(datasetSettingsApi.dismissDrift).mockResolvedValue(editableDataset)
    vi.mocked(datasetSettingsApi.acceptDrift).mockResolvedValue(editableDataset)
    vi.mocked(datasetSettingsApi.getDatasetSchema).mockResolvedValue([
      { name: 'status', data_type: 'varchar', is_nullable: false, column_default: null },
    ])
  })

  it('renders schema-version pill and saves admin edits through patchSemanticLayer', async () => {
    renderDatasetSettingsPage('dataset-1', '#semantic')

    expect(await screen.findByText('sales.orders')).toBeInTheDocument()
    // Schema version badge appears once in the page header
    expect(screen.getAllByText('Schema v1')).toHaveLength(1)

    const purposeInput = await screen.findByLabelText('Table purpose')
    await userEvent.clear(purposeInput)
    await userEvent.type(purposeInput, 'One row per completed sales order.')

    await userEvent.click(screen.getByRole('button', { name: /save semantic layer/i }))

    await waitFor(() => {
      expect(datasetSettingsApi.patchSemanticLayer).toHaveBeenCalledWith(
        'dataset-1',
        {
          table: {
            purpose: 'One row per completed sales order.',
            business_context: 'Created when a customer completes checkout.',
            grain: null,
            canonical_timestamp: null,
          },
          notes_for_insight_agent: null,
          columns: [
            {
              name: 'status',
              type: 'varchar',
              description: 'Order lifecycle state.',
              business_context: 'Used by support and fulfillment teams.',
              role: null,
              unit: null,
              currency: null,
              nullable_meaning: null,
              confidence: null,
              stats_source: null,
              synonyms: null,
            },
          ],
          metrics: [],
          glossary: {
            'net revenue': 'Revenue after refunds.',
          },
        },
        '"v1:etag-1"',
      )
    })
  })

  it('shows bounded provenance and semantic validation status', async () => {
    vi.mocked(datasetSettingsApi.getDatasetSettings).mockResolvedValue({
      dataset: {
        ...editableDataset,
        semantic_layer: {
          ...editableDataset.semantic_layer,
          table: {
            ...editableDataset.semantic_layer.table,
            metadata: {
              confidence: 'high',
              freshness: 'current',
              provenance: [
                { source: 'profiler', source_id: 'internal-query-42' },
                { source: 'administrator', source_id: 'answer-7' },
              ],
            },
          },
          semantic_validation: {
            status: 'blocked',
            findings: [
              {
                next_action: 'Confirm the reporting timezone.',
              },
            ],
          },
        },
      },
      etag: '"v1:etag-1"',
    })

    renderDatasetSettingsPage('dataset-1', '#semantic')

    expect(await screen.findByRole('region', { name: 'Semantic knowledge status' })).toBeInTheDocument()
    expect(screen.getByText('profiler, administrator')).toBeInTheDocument()
    expect(screen.getByText('blocked')).toBeInTheDocument()
    expect(screen.getByText(/Confirm the reporting timezone/)).toBeInTheDocument()
    expect(screen.queryByText('internal-query-42')).not.toBeInTheDocument()
  })

  it('scrolls the schema tab as a document instead of clipping it', async () => {
    renderDatasetSettingsPage()

    expect(await screen.findByRole('tab', { name: /schema/i })).toBeInTheDocument()
    const page = screen.getByRole('main', { name: 'Dataset settings page' })
    expect(page.querySelector('.ds-page__stack')).not.toBeNull()
    expect(page.querySelector('.ds-shell__body')?.className).toContain(
      'ds-shell__body--scroll',
    )
    expect(page.querySelector('.ds-shell__body .flex-1.overflow-hidden')).toBeNull()
  })

  it('offers Continue configuration when the dataset is still clarifying', async () => {
    vi.mocked(datasetSettingsApi.getDatasetSettings).mockResolvedValue({
      dataset: {
        ...editableDataset,
        configurator_state: 'clarifying',
        semantic_layer: {
          ...editableDataset.semantic_layer,
          semantic_validation: {
            status: 'blocked',
            findings: [
              {
                next_action: 'Approve a representative metric.',
              },
            ],
          },
        },
      },
      etag: '"v1:etag-1"',
    })

    renderDatasetSettingsPage('dataset-1', '#semantic')

    expect(
      await screen.findByRole('region', { name: 'Configuration incomplete' }),
    ).toBeInTheDocument()
    const continueLinks = screen.getAllByRole('link', { name: 'Continue configuration' })
    expect(continueLinks).toHaveLength(2)
    for (const link of continueLinks) {
      expect(link).toHaveAttribute('href', '/datasets/dataset-1/configure')
    }
    expect(screen.getByText(/Approve a representative metric/)).toBeInTheDocument()
  })

  it('hides the continue CTA from a viewer on an unfinished dataset', async () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue({
      hasCapability: () => false,
      hasAnyCapability: () => false,
    })
    vi.mocked(datasetSettingsApi.getDatasetSettings).mockResolvedValue({
      dataset: {
        ...editableDataset,
        configurator_state: 'clarifying',
        can_edit_semantic_layer: false,
      },
      etag: '"v1:etag-1"',
    })

    renderDatasetSettingsPage('dataset-1')

    expect(
      await screen.findByRole('region', { name: 'Configuration incomplete' }),
    ).toBeInTheDocument()
    expect(screen.getByText('Waiting on an admin to finish configuration.')).toBeInTheDocument()
    expect(
      screen.queryByRole('link', { name: 'Continue configuration' }),
    ).not.toBeInTheDocument()
  })

  it('renders the dataset breadcrumb on the settings header', async () => {
    renderDatasetSettingsPage()

    expect(await screen.findByText('orders')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'orders' })).not.toBeInTheDocument()
  })

  it('renders a read-only settings view for non-admin members', async () => {
    vi.mocked(datasetSettingsApi.getDatasetSettings).mockResolvedValue({
      dataset: {
        ...editableDataset,
        can_view_trace: false,
        can_edit_semantic_layer: false,
      },
      etag: '"v1:etag-1"',
    })

    renderDatasetSettingsPage('dataset-1', '#semantic')

    expect(await screen.findByText('Read-only')).toBeInTheDocument()
    expect(await screen.findByLabelText('Table purpose')).toBeDisabled()
    expect(screen.queryByRole('button', { name: /save semantic layer/i })).not.toBeInTheDocument()
  })

  it('renders the access tab with refresh state and capability flags', async () => {
    renderDatasetSettingsPage('dataset-1', '#access')

    // Wait for data to load
    await screen.findByText('sales.orders')

    expect(await screen.findByText('What you can do here')).toBeInTheDocument()
    // Automatic refresh shows as "Active" since dataset_refresh_paused is false
    expect(screen.getByText('Automatic refresh')).toBeInTheDocument()
    expect(screen.getByText(/Drift detection runs on schedule/)).toBeInTheDocument()
    // All three capabilities are granted
    expect(screen.getByText('View trace')).toBeInTheDocument()
    expect(screen.getByText('Edit semantic layer')).toBeInTheDocument()
  })

  // ??? UX-007 Slice C item 2: one load failure, one identity ???????????????

  describe('load-failure identity', () => {
    it('shows a calm no-access state when the dataset settings request returns 403', async () => {
      vi.mocked(datasetSettingsApi.getDatasetSettings).mockRejectedValueOnce(
        new datasetSettingsApi.DatasetSettingsApiError(
          403,
          'PermissionDenied',
          "You don't have access to this dataset.",
        ),
      )

      renderDatasetSettingsPage()

      expect(
        await screen.findByText("You don't have access to this dataset."),
      ).toBeInTheDocument()
      expect(screen.getByText('Ask an admin for access.')).toBeInTheDocument()
      // A 403 must NOT imply the dataset exists — that is the anti-enumeration
      // property the backend deliberately preserves by answering 403 (not 404)
      // to a member asking about a dataset that was never created.
      expect(screen.queryByText("We couldn't find that dataset")).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
    })

    it('shows a missing state with a route-policy destination and no retry on 404', async () => {
      vi.mocked(datasetSettingsApi.getDatasetSettings).mockRejectedValueOnce(
        new datasetSettingsApi.DatasetSettingsApiError(
          404,
          'HTTP_404',
          'Dataset not found for workspace',
        ),
      )

      renderDatasetSettingsPage()

      expect(await screen.findByText("We couldn't find that dataset")).toBeInTheDocument()
      expect(
        screen.getByText(
          'The link may be out of date, or it may belong to a different workspace.',
        ),
      ).toBeInTheDocument()
      expect(screen.getByRole('link', { name: 'Go to datasets' })).toHaveAttribute(
        'href',
        routePath('datasets'),
      )
      expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
    })

    it('drops the page chrome entirely on a load failure', async () => {
      vi.mocked(datasetSettingsApi.getDatasetSettings).mockRejectedValueOnce(
        new datasetSettingsApi.DatasetSettingsApiError(
          404,
          'HTTP_404',
          'Dataset not found for workspace',
        ),
      )

      renderDatasetSettingsPage()

      await screen.findByText("We couldn't find that dataset")
      expect(
        screen.queryByText(
          /Schema reference, semantic layer editor, and access configuration for this dataset/,
        ),
      ).not.toBeInTheDocument()
      expect(screen.queryByRole('heading', { name: 'sales.orders' })).not.toBeInTheDocument()
      expect(screen.queryByText('Schema v1')).not.toBeInTheDocument()
      expect(screen.queryByRole('tab', { name: /schema/i })).not.toBeInTheDocument()
    })

    it('shows a malformed-address state on 422', async () => {
      vi.mocked(datasetSettingsApi.getDatasetSettings).mockRejectedValueOnce(
        new datasetSettingsApi.DatasetSettingsApiError(
          422,
          'HTTP_422',
          'Input should be a valid UUID',
        ),
      )

      renderDatasetSettingsPage('not-a-uuid')

      expect(await screen.findByText("That isn't a dataset address")).toBeInTheDocument()
      expect(
        screen.getByText(
          'The id in this link is malformed. Check the link, or pick a dataset from the list.',
        ),
      ).toBeInTheDocument()
      expect(screen.getByRole('link', { name: 'Go to datasets' })).toHaveAttribute(
        'href',
        routePath('datasets'),
      )
      expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
    })

    it('shows an ended-session state on 401 and points at sign-in', async () => {
      vi.mocked(datasetSettingsApi.getDatasetSettings).mockRejectedValueOnce(
        new datasetSettingsApi.DatasetSettingsApiError(401, 'HTTP_401', 'Not authenticated'),
      )

      renderDatasetSettingsPage()

      expect(await screen.findByText('Your session has ended')).toBeInTheDocument()
      expect(screen.getByText('Sign in again to continue.')).toBeInTheDocument()
      expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute(
        'href',
        routePath('login'),
      )
      expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
    })

    it('offers a retry on 500 that issues a real second request', async () => {
      vi.mocked(datasetSettingsApi.getDatasetSettings).mockRejectedValueOnce(
        new datasetSettingsApi.DatasetSettingsApiError(
          500,
          'HTTP_500',
          'Request failed with status 500',
        ),
      )

      renderDatasetSettingsPage()

      expect(await screen.findByText("We couldn't load these settings")).toBeInTheDocument()
      expect(screen.getByText('Request failed with status 500')).toBeInTheDocument()
      expect(datasetSettingsApi.getDatasetSettings).toHaveBeenCalledTimes(1)

      await userEvent.click(screen.getByRole('button', { name: 'Retry' }))

      // A real new request, not a state reset: the second call resolves and
      // the loaded dataset replaces the panel.
      expect(await screen.findByText('sales.orders')).toBeInTheDocument()
      expect(datasetSettingsApi.getDatasetSettings).toHaveBeenCalledTimes(2)
      // —and a request for THIS dataset. A retry that re-fetched some other id
      // would still repaint the page and pass every assertion above.
      expect(datasetSettingsApi.getDatasetSettings).toHaveBeenLastCalledWith('dataset-1')
      expect(screen.queryByText("We couldn't load these settings")).not.toBeInTheDocument()
    })

    it('drops the failure panel for the whole in-flight window after Retry', async () => {
      // The bug this covers: `setIsLoading(true)` was deferred into the
      // `setTimeout` callback and `loadFailure` was never cleared when a
      // reload started, so `resolvedFailure` short-circuited on the stale
      // failure and Retry re-rendered a byte-identical panel with the button
      // still live — a dead button, and one more request pair per click.
      let resolveSecondLoad!: (value: LoadedSettings) => void
      const secondLoad = new Promise<LoadedSettings>((resolve) => {
        resolveSecondLoad = resolve
      })

      vi.mocked(datasetSettingsApi.getDatasetSettings)
        .mockRejectedValueOnce(
          new datasetSettingsApi.DatasetSettingsApiError(
            500,
            'HTTP_500',
            'Request failed with status 500',
          ),
        )
        .mockImplementationOnce(() => secondLoad)

      renderDatasetSettingsPage()

      expect(await screen.findByText("We couldn't load these settings")).toBeInTheDocument()

      await userEvent.click(screen.getByRole('button', { name: 'Retry' }))

      await waitFor(() => {
        expect(datasetSettingsApi.getDatasetSettings).toHaveBeenCalledTimes(2)
      })

      // The second request is in flight and deliberately unresolved. The page
      // must read as busy, not as failed: no failure panel, no live Retry.
      expect(
        screen.queryByText("We couldn't load these settings"),
      ).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
      expect(screen.getByText('Loading dataset settings...')).toBeInTheDocument()

      resolveSecondLoad({ dataset: editableDataset, etag: '"v1:etag-2"' })

      expect(await screen.findByText('sales.orders')).toBeInTheDocument()
    })

    it('treats a dropped network request as retryable, never as missing', async () => {
      vi.mocked(datasetSettingsApi.getDatasetSettings).mockRejectedValueOnce(
        new TypeError('Failed to fetch'),
      )

      renderDatasetSettingsPage()

      expect(await screen.findByText("We couldn't load these settings")).toBeInTheDocument()
      expect(screen.getByText('Failed to fetch')).toBeInTheDocument()
      expect(screen.queryByText("We couldn't find that dataset")).not.toBeInTheDocument()
    })
  })

  it('renders drift banner with correct color labels per change type', async () => {
    vi.mocked(datasetSettingsApi.getDrift).mockResolvedValue({
      additive: ['new_col'],
      modifying: ['amount'],
      destructive: ['legacy_col'],
      checked_at: '2026-05-18T10:00:00Z',
    })

    renderDatasetSettingsPage()

    expect(await screen.findByText('new_col')).toBeInTheDocument()
    expect(screen.getByText('amount')).toBeInTheDocument()
    expect(screen.getByText('legacy_col')).toBeInTheDocument()

    // Color labels
    expect(screen.getByText('Added')).toBeInTheDocument()
    expect(screen.getByText('Modified')).toBeInTheDocument()
    expect(screen.getByText('Removed')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /accept current schema/i })).toBeInTheDocument()
  })

  it('checks a restored source, keeps warnings on failure and explains the next step', async () => {
    const restored = {
      additive: ['clicks'], modifying: [], destructive: ['held'],
      checked_at: '2026-12-16T14:00:00Z',
    }
    const incomplete = { ...editableDataset, configurator_state: 'clarifying' }
    vi.mocked(datasetSettingsApi.getDatasetSettings).mockResolvedValue({
      dataset: incomplete, etag: '"v1:etag-1"',
    })
    vi.mocked(datasetSettingsApi.getDrift).mockResolvedValue({
      ...restored, additive: ['held'], destructive: ['clicks'],
    })
    vi.mocked(datasetSettingsApi.checkDrift)
      .mockRejectedValueOnce(new Error('Could not check the source.'))
      .mockResolvedValueOnce(restored)
    vi.mocked(datasetSettingsApi.acceptDrift)
      .mockRejectedValueOnce(new Error('A newer scan is available.'))
      .mockResolvedValueOnce(incomplete)
    renderDatasetSettingsPage()
    const check = await screen.findByRole('button', { name: 'Check for changes' })
    await userEvent.click(check)
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not check the source')
    expect(screen.getByText('held').closest('li')).toHaveTextContent('Added')
    await userEvent.click(check)
    await waitFor(() => expect(screen.getByText('held').closest('li')).toHaveTextContent('Removed'))
    const warning = screen.getByRole('region', { name: 'Schema drift' })
    expect(warning).toHaveTextContent(/refreshing.*doesn.t/i)
    expect(warning).toHaveTextContent('Continue configuration')
    const accept = screen.getByRole('button', { name: /accept current schema/i })
    await userEvent.click(accept)
    expect(await screen.findByRole('alert')).toHaveTextContent('A newer scan')
    expect(warning).toBeVisible()
    await userEvent.click(accept)
    expect(datasetSettingsApi.acceptDrift).toHaveBeenCalledWith('dataset-1', restored.checked_at)
    await waitFor(() => expect(warning).not.toBeInTheDocument())
    expect(screen.getByRole('link', { name: 'Continue configuration' })).toBeVisible()
  })

  it('keeps unsaved definitions when returning to the Schema tab', async () => {
    renderDatasetSettingsPage('dataset-1', '#semantic')
    const purpose = await screen.findByLabelText('Table purpose')
    await userEvent.type(purpose, ' draft')
    await userEvent.click(screen.getByRole('tab', { name: /^Schema/ }))
    expect(screen.getByRole('button', { name: 'Check for changes' })).toBeDisabled()
    await userEvent.click(screen.getByRole('tab', { name: /^Semantic layer/ }))
    expect(screen.getByLabelText('Table purpose')).toHaveValue('Sales orders draft')
  })

  it('accepting the current schema clears the drift banner', async () => {
    vi.mocked(datasetSettingsApi.getDrift).mockResolvedValue({
      additive: ['new_col'],
      modifying: [],
      destructive: [],
      checked_at: null,
    })

    renderDatasetSettingsPage()

    await userEvent.click(
      await screen.findByRole('button', { name: /accept current schema/i }),
    )

    await waitFor(() => {
      expect(datasetSettingsApi.acceptDrift).toHaveBeenCalledWith('dataset-1', null)
    })
    expect(screen.queryByText('new_col')).not.toBeInTheDocument()
  })

  it('dismissing a drift item removes it from the banner', async () => {
    vi.mocked(datasetSettingsApi.getDrift).mockResolvedValue({
      additive: [],
      modifying: [],
      destructive: ['legacy_col'],
      checked_at: null,
    })

    renderDatasetSettingsPage()

    const dismissBtn = await screen.findByRole('button', { name: /dismiss drift for legacy_col/i })
    await userEvent.click(dismissBtn)

    await waitFor(() => {
      expect(datasetSettingsApi.dismissDrift).toHaveBeenCalledWith(
        'dataset-1',
        'legacy_col',
        'destructive',
        null,
      )
    })

    await waitFor(() => {
      expect(screen.queryByText('legacy_col')).not.toBeInTheDocument()
    })
  })

  it('hides drift banner for non-admin members', async () => {
    vi.mocked(datasetSettingsApi.getDatasetSettings).mockResolvedValue({
      dataset: {
        ...editableDataset,
        can_view_trace: false,
        can_edit_semantic_layer: false,
      },
      etag: '"v1:etag-1"',
    })
    vi.mocked(datasetSettingsApi.getDrift).mockResolvedValue({
      additive: ['new_col'],
      modifying: ['amount'],
      destructive: ['legacy_col'],
      checked_at: '2026-05-18T10:00:00Z',
    })

    renderDatasetSettingsPage()

    expect(await screen.findByText('Read-only')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Check for changes' })).not.toBeInTheDocument()
    expect(screen.queryByText('new_col')).not.toBeInTheDocument()
  })

  it('offers reload and reapply after a stale semantic-layer conflict', async () => {
    vi.mocked(datasetSettingsApi.patchSemanticLayer)
      .mockRejectedValueOnce({
        status: 409,
        message: 'Semantic layer changed; reload and reapply your edits.',
      })
      .mockResolvedValueOnce({
        dataset: {
          ...editableDataset,
          semantic_layer: {
            ...editableDataset.semantic_layer,
            table: {
              purpose: 'Reapplied purpose',
              business_context:
                'Created when a customer completes checkout.',
            },
          },
        },
        etag: '"v1:etag-3"',
      })
    vi.mocked(datasetSettingsApi.getDatasetSettings)
      .mockResolvedValueOnce({
        dataset: editableDataset,
        etag: '"v1:etag-1"',
      })
      .mockResolvedValueOnce({
        dataset: editableDataset,
        etag: '"v1:etag-2"',
      })

    renderDatasetSettingsPage('dataset-1', '#semantic')

    const purposeInput = await screen.findByLabelText('Table purpose')
    await userEvent.clear(purposeInput)
    await userEvent.type(purposeInput, 'Reapplied purpose')
    await userEvent.click(screen.getByRole('button', { name: /save semantic layer/i }))

    expect(
      await screen.findByText('Semantic layer changed; reload and reapply your edits.'),
    ).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /reload and reapply/i }))

    await waitFor(() => {
      expect(datasetSettingsApi.patchSemanticLayer).toHaveBeenLastCalledWith(
        'dataset-1',
        {
          table: {
            purpose: 'Reapplied purpose',
            business_context: 'Created when a customer completes checkout.',
            grain: null,
            canonical_timestamp: null,
          },
          notes_for_insight_agent: null,
          columns: [
            {
              name: 'status',
              type: 'varchar',
              description: 'Order lifecycle state.',
              business_context: 'Used by support and fulfillment teams.',
              role: null,
              unit: null,
              currency: null,
              nullable_meaning: null,
              confidence: null,
              stats_source: null,
              synonyms: null,
            },
          ],
          metrics: [],
          glossary: {
            'net revenue': 'Revenue after refunds.',
          },
        },
        '"v1:etag-2"',
      )
    })
  })

  it('adds derived metrics to the semantic-layer patch', async () => {
    renderDatasetSettingsPage('dataset-1', '#semantic')

    await userEvent.click(
      await screen.findByRole('button', { name: 'Derived metrics' }),
    )
    await userEvent.click(screen.getByRole('button', { name: /add metric/i }))
    await userEvent.type(screen.getByLabelText('Metric name 1'), 'C2D')
    await userEvent.type(
      screen.getByLabelText('Metric expression 1'),
      'SUM(clicks)::numeric / NULLIF(SUM(ftds), 0)',
    )
    await userEvent.click(screen.getByRole('combobox', { name: 'Metric format 1' }))
    await userEvent.click(screen.getByRole('option', { name: 'ratio' }))

    await userEvent.click(screen.getByRole('button', { name: /save semantic layer/i }))

    await waitFor(() => {
      const call = vi.mocked(datasetSettingsApi.patchSemanticLayer).mock.calls[0]
      const patch = call[1] as Record<string, unknown>
      expect(patch.metrics).toEqual([
        {
          name: 'C2D',
          expression_sql: 'SUM(clicks)::numeric / NULLIF(SUM(ftds), 0)',
          format: 'ratio',
        },
      ])
    })
  })

  it('surfaces a backend error when a metric expression is rejected', async () => {
    const apiError = new (datasetSettingsApi.DatasetSettingsApiError as unknown as {
      new (status: number, code: string, message: string): InstanceType<
        typeof datasetSettingsApi.DatasetSettingsApiError
      >
    })(422, 'ValidationError', 'metric expression_sql must be a safe scalar SQL expression')
    vi.mocked(datasetSettingsApi.patchSemanticLayer).mockRejectedValueOnce(apiError)

    renderDatasetSettingsPage('dataset-1', '#semantic')

    await userEvent.click(
      await screen.findByRole('button', { name: 'Derived metrics' }),
    )
    await userEvent.click(screen.getByRole('button', { name: /add metric/i }))
    await userEvent.type(screen.getByLabelText('Metric name 1'), 'Bad metric')
    await userEvent.type(
      screen.getByLabelText('Metric expression 1'),
      '(SELECT COUNT(*) FROM users)',
    )

    await userEvent.click(screen.getByRole('button', { name: /save semantic layer/i }))

    await waitFor(() => {
      expect(
        screen.getByText(/safe scalar SQL expression/i),
      ).toBeVisible()
    })
  })

  // ??? UX-006 Slice C item 2: the header action is capability-derived ???????

  describe('header action (Open conversations / Open reports)', () => {
    it('offers "Open conversations" when chat_dataset is granted', async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue({
        hasCapability: (capability) => capability === 'chat_dataset' || capability === 'view_dataset',
        hasAnyCapability: () => true,
      })

      renderDatasetSettingsPage()

      const link = await screen.findByRole('link', { name: /open conversations/i })
      expect(link).toHaveAttribute('href', '/datasets/dataset-1/conversations')
    })

    it('falls back to "Open reports" — never Chat — when chat_dataset is absent but dashboard_view is granted', async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue({
        hasCapability: (capability) => capability === 'dashboard_view' || capability === 'view_dataset',
        hasAnyCapability: () => true,
      })

      renderDatasetSettingsPage()

      expect(await screen.findByRole('link', { name: /open reports/i })).toHaveAttribute(
        'href',
        '/datasets/dataset-1/reports',
      )
      expect(screen.queryByRole('link', { name: /open conversations/i })).not.toBeInTheDocument()
    })

    it('falls back to Dashboards when the workspace allows Chat but this dataset grant is view-only', async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue({
        hasCapability: (capability) =>
          capability === 'chat_dataset' ||
          capability === 'dashboard_view' ||
          capability === 'view_dataset',
        hasAnyCapability: () => true,
      })
      vi.mocked(datasetSettingsApi.getDatasetSettings).mockResolvedValue({
        dataset: { ...editableDataset, can_chat: false },
        etag: '"v1:etag-1"',
      })

      renderDatasetSettingsPage()

      expect(await screen.findByRole('link', { name: /open reports/i })).toHaveAttribute(
        'href',
        '/datasets/dataset-1/reports',
      )
      expect(screen.queryByRole('link', { name: /open conversations/i })).not.toBeInTheDocument()
    })

    it('shows no header action at all once every remaining candidate is Settings itself', async () => {
      vi.mocked(capabilityContext.useCapabilities).mockReturnValue({
        hasCapability: (capability) => capability === 'view_dataset',
        hasAnyCapability: () => true,
      })

      renderDatasetSettingsPage()

      await screen.findByRole('heading', { name: 'sales.orders' })
      expect(screen.queryByRole('link', { name: /open conversations/i })).not.toBeInTheDocument()
      expect(screen.queryByRole('link', { name: /open reports/i })).not.toBeInTheDocument()
    })
  })
})
