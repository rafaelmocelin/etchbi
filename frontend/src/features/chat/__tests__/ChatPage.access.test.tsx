import { CapabilityProvider } from '@/lib/CapabilityContext'
import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import { ChatPage } from '@/features/chat/ChatPage'
import * as chatApi from '@/features/chat/api'
import * as dashboardsApi from '@/features/dashboards/api'
import * as healthApi from '@/lib/api/health'

vi.mock('@/features/chat/api', async () => {
  const actual = await vi.importActual<typeof import('@/features/chat/api')>(
    '@/features/chat/api',
  )
  return {
    ...actual,
    createConversation: vi.fn(),
    getConversation: vi.fn(),
    postMessage: vi.fn(),
    getDataset: vi.fn(),
    listConversations: vi.fn(),
    softDeleteConversation: vi.fn(),
    restoreConversation: vi.fn(),
  }
})

vi.mock('@/features/dashboards/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/dashboards/api')>()
  return {
    ...actual,
    getDashboard: vi.fn(),
    saveTurnToTile: vi.fn(),
  }
})

vi.mock('@/lib/api/health', () => ({
  getDegradedStatus: vi.fn(),
}))

function renderChatPage(initialEntry: string, routePath: string, capabilities: string[] = []) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path={routePath} element={(
          <CapabilityProvider session={{ capabilities }}><ChatPage /></CapabilityProvider>
        )} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('ChatPage no-access states', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(chatApi.listConversations).mockResolvedValue([])
    vi.mocked(healthApi.getDegradedStatus).mockResolvedValue({
      degraded: false,
      reason: null,
      failure_rate: {
        degraded: false,
        reason: null,
        attempt_count: 0,
        failure_count: 0,
      },
      authoring_pool: {
        degraded: false,
        availability: 'unknown',
        reason: null,
        pools: [],
      },
    })
    vi.mocked(dashboardsApi.getDashboard).mockResolvedValue(undefined as never)
  })

  it('does not invite a question while permissions and model setup are unknown', async () => {
    vi.mocked(chatApi.getDataset).mockReturnValue(new Promise(() => {}))
    renderChatPage('/datasets/ds-1/chat', '/datasets/:datasetId/chat')
    expect(await screen.findByText('Loading dataset…')).toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: 'Ask a question' })).not.toBeInTheDocument()
    expect(screen.queryByText(/Ask anything about/)).not.toBeInTheDocument()
  })

  it('shows a calm no-access state when dataset bootstrap returns 403', async () => {
    vi.mocked(chatApi.getDataset).mockRejectedValue(
      new chatApi.ChatApiError(
        403,
        'PermissionDenied',
        "You don't have access to this dataset.",
      ),
    )

    renderChatPage('/datasets/ds-1/chat', '/datasets/:datasetId/chat')

    expect(
      await screen.findByText("You don't have access to this dataset."),
    ).toBeInTheDocument()
    expect(screen.getByText('Ask an admin for access.')).toBeInTheDocument()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  })

  // UX-006 Slice C.2 — `chat_dataset` is a Workspace capability, but asking a
  // question additionally needs the per-Dataset CHAT grant. Listing this
  // Dataset's conversations only needs the VIEW grant, so a member holding
  // `can_view` legitimately loads this page and must not be shown a composer
  // whose every submission the server will reject.
  describe('without the per-Dataset chat grant', () => {
    beforeEach(() => {
      vi.mocked(chatApi.getDataset).mockResolvedValue({
        id: 'ds-1',
        table_name: 'Orders',
        starter_questions: ['How many orders shipped last week?'],
        semantic_layer: {},
        profiling: {},
        schema_version: 'v1',
        can_view_trace: false,
        can_edit_semantic_layer: false,
        can_chat: false,
        can_manage_access: false,
        can_pin: false,
        dataset_refresh_paused: false,
      } as Awaited<ReturnType<typeof chatApi.getDataset>>)
      vi.mocked(chatApi.listConversations).mockResolvedValue([
        {
          id: 'conv-1',
          dataset_id: 'ds-1',
          title: 'Weekly shipments',
          created_at: '2026-01-01T00:00:00Z',
          soft_deleted_at: null,
        } as never,
      ])
    })

    it('replaces the composer with a named read-only notice', async () => {
      renderChatPage('/datasets/ds-1/chat', '/datasets/:datasetId/chat')

      expect(await screen.findByText(/read this dataset's conversations/i)).toBeInTheDocument()
      // The rail's search box is a textbox too — only the composer (the
      // affordance that would actually post) is withheld.
      expect(screen.queryByRole('textbox', { name: 'Ask a question' })).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /^send$/i })).not.toBeInTheDocument()
      // The read the server does grant is preserved. The row button's
      // accessible name also carries its date meta text now that the whole
      // row (not just the title) is the click target.
      expect(screen.getByRole('button', { name: /Weekly shipments/ })).toBeInTheDocument()
    })

    it('does not invite a question it cannot accept in the empty-state hero', async () => {
      renderChatPage('/datasets/ds-1/chat', '/datasets/:datasetId/chat')

      await screen.findByText(/read this dataset's conversations/i)
      expect(screen.queryByText('Ask about your data')).not.toBeInTheDocument()
      expect(
        screen.queryByText(/start with a question or pick one below/i),
      ).not.toBeInTheDocument()
      expect(screen.getByText(/pick a conversation from the history/i)).toBeInTheDocument()
    })

    it('offers this dataset dashboards as the safe next destination', async () => {
      renderChatPage('/datasets/ds-1/chat', '/datasets/:datasetId/chat')

      const link = await screen.findByRole('link', { name: /reports/i })
      expect(link).toHaveAttribute('href', '/datasets/ds-1/reports')
    })

    it('withholds every affordance that would post to a chat endpoint', async () => {
      renderChatPage('/datasets/ds-1/chat', '/datasets/:datasetId/chat')

      await screen.findByText(/read this dataset's conversations/i)

      expect(
        screen.queryByRole('button', { name: /new conversation/i }),
      ).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /^delete$/i })).not.toBeInTheDocument()
      expect(
        screen.queryByRole('button', { name: /how many orders shipped last week/i }),
      ).not.toBeInTheDocument()
      expect(chatApi.createConversation).not.toHaveBeenCalled()
      expect(chatApi.postMessage).not.toHaveBeenCalled()
    })
  })

  it('shows the same no-access state when conversation read returns 403', async () => {
    vi.mocked(chatApi.getDataset).mockResolvedValue({
      id: 'ds-1',
      table_name: 'Orders',
      starter_questions: [],
      semantic_layer: {},
      profiling: {},
      schema_version: 'v1',
      can_view_trace: false,
      can_edit_semantic_layer: false,
      can_chat: true,
      can_manage_access: false,
      can_pin: false,
      dataset_refresh_paused: false,
    } as Awaited<ReturnType<typeof chatApi.getDataset>>)
    vi.mocked(chatApi.getConversation).mockRejectedValue(
      new chatApi.ChatApiError(
        403,
        'PermissionDenied',
        "You don't have access to this dataset.",
      ),
    )

    renderChatPage('/datasets/ds-1/chat/conv-1', '/datasets/:datasetId/chat/:conversationId')

    expect(
      await screen.findByText("You don't have access to this dataset."),
    ).toBeInTheDocument()
    expect(screen.getByText('Ask an admin for access.')).toBeInTheDocument()
  })

  it.each([
    ['workspace', true, 'Set up a model in Workspace settings'],
    ['workspace', false, 'Ask a workspace admin to set up a model.'],
    ['installation', true, 'Ask the installation administrator to set up a model.'],
  ] as const)('supports reading without a model (%s, admin %s)', async (setup, admin, message) => {
    vi.mocked(chatApi.getDataset).mockResolvedValue({
      id: 'ds-1', table_name: 'orders', display_name: 'Orders', engine: 'file',
      model_setup: setup, starter_questions: ['Total sales?'], semantic_layer: {}, profiling: {},
      schema_version: 'v1', can_view_trace: false, can_edit_semantic_layer: admin,
      can_chat: true, can_manage_access: admin, can_pin: true, dataset_refresh_paused: false,
    })
    renderChatPage('/datasets/ds-1/chat', '/datasets/:datasetId/chat', admin ? ['manage_workspace'] : [])
    expect(await screen.findByText('Chat needs a model')).toBeInTheDocument()
    expect(screen.getByText(message)).toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: 'Ask a question' })).not.toBeInTheDocument()
    expect(screen.queryByText('Total sales?')).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open reports' })).toHaveAttribute('href', '/datasets/ds-1/reports')
    expect(!!screen.queryByRole('link', { name: /Workspace settings/ })).toBe(setup === 'workspace' && admin)
  })

  it('hides the composer when ordinary analysis is blocked', async () => {
    vi.mocked(chatApi.getDataset).mockResolvedValue({
      id: 'ds-1',
      table_name: 'Orders',
      starter_questions: ['Revenue this month?'],
      semantic_layer: {},
      profiling: {},
      schema_version: 'v1',
      can_view_trace: false,
      can_edit_semantic_layer: false,
      can_chat: true,
      can_manage_access: false,
      can_pin: true,
      dataset_refresh_paused: false,
      analysis_readiness: {
        decision: 'block',
        kind: 'empty',
        message:
          'This Dataset has no semantic layer yet. Finish configuration before analysis.',
        next_actions: ['Open the Configurator and complete critical facts.'],
        test_mode: false,
      },
    } as Awaited<ReturnType<typeof chatApi.getDataset>>)

    renderChatPage('/datasets/ds-1/chat', '/datasets/:datasetId/chat')

    expect(await screen.findByRole('alert')).toHaveTextContent(
      /no semantic layer yet/i,
    )
    expect(screen.queryByRole('textbox', { name: 'Ask a question' })).not.toBeInTheDocument()
    expect(screen.queryByText(/Ask anything about/i)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'New conversation' })).not.toBeInTheDocument()
    expect(screen.getByText('Analysis is not available yet')).toBeInTheDocument()
    expect(
      screen.getByText('Open the Configurator and complete critical facts.'),
    ).toBeInTheDocument()
  })

  it('labels admin test analysis and keeps the composer', async () => {
    vi.mocked(chatApi.getDataset).mockResolvedValue({
      id: 'ds-1',
      table_name: 'Orders',
      starter_questions: ['Revenue this month?'],
      semantic_layer: {},
      profiling: {},
      schema_version: 'v1',
      can_view_trace: true,
      can_edit_semantic_layer: true,
      can_chat: true,
      can_manage_access: true,
      can_pin: true,
      dataset_refresh_paused: false,
      analysis_readiness: {
        decision: 'allow_admin_test',
        kind: 'blocked',
        message:
          'This Dataset is not ready for analysis until configuration is finished.',
        next_actions: ['Confirm timezone.'],
        test_mode: true,
      },
    } as Awaited<ReturnType<typeof chatApi.getDataset>>)

    renderChatPage('/datasets/ds-1/chat', '/datasets/:datasetId/chat')

    expect(await screen.findByText(/labeled test analysis/i)).toBeInTheDocument()
    expect(screen.getByText('Confirm timezone.')).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Ask a question' })).toBeInTheDocument()
  })
})
