import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import { ChatPage } from '@/features/chat/ChatPage'
import * as chatApi from '@/features/chat/api'
import * as healthApi from '@/lib/api/health'

vi.mock('@/features/chat/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/chat/api')>()
  return {
    ...actual,
    getConversation: vi.fn(),
    getDataset: vi.fn(),
    listConversations: vi.fn(),
  }
})

vi.mock('@/lib/api/health', () => ({ getDegradedStatus: vi.fn() }))
vi.mock('@/features/feedback/FeedbackRow', () => ({ FeedbackRow: () => null }))

it('opens a historical seeded conversation without the retired tile-chat banner', async () => {
  vi.mocked(chatApi.getDataset).mockResolvedValue({
    id: 'ds-1', table_name: 'Orders', starter_questions: [], semantic_layer: {},
    profiling: {}, schema_version: 'v1', can_view_trace: false,
    can_edit_semantic_layer: false, can_chat: true,
    can_manage_access: false, can_pin: false, dataset_refresh_paused: false,
  } as Awaited<ReturnType<typeof chatApi.getDataset>>)
  vi.mocked(chatApi.listConversations).mockResolvedValue([])
  vi.mocked(chatApi.getConversation).mockResolvedValue({
    id: 'conv-seeded', title: 'Revenue by month', created_at: '2026-05-12T14:00:00Z',
    soft_deleted_at: null,
    turns: [{
      id: 'turn-1', role: 'assistant', content: 'Revenue climbed.',
      sql_runs: [], widget_spec: null, seeded_from_pin_id: 'pin-1',
      seeded_mode: 'open', thinking_trace: [], follow_ups: [], state: 'complete',
    }],
  } as Awaited<ReturnType<typeof chatApi.getConversation>>)
  vi.mocked(healthApi.getDegradedStatus).mockResolvedValue({
    degraded: false, reason: null,
    failure_rate: { degraded: false, reason: null, attempt_count: 0, failure_count: 0 },
    authoring_pool: { degraded: false, availability: 'unknown', reason: null, pools: [] },
  })

  render(
    <MemoryRouter initialEntries={[
      '/datasets/ds-1/conversations/conv-seeded?seeded_dashboard_id=dash-1&seeded_tile_id=pin-1',
    ]}>
      <Routes>
        <Route path="/datasets/:datasetId/conversations/:conversationId" element={<ChatPage />} />
      </Routes>
    </MemoryRouter>,
  )

  expect(await screen.findByText('Revenue climbed.')).toBeInTheDocument()
  expect(screen.queryByText('Seeded from dashboard')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Push to dashboard' })).not.toBeInTheDocument()
})
