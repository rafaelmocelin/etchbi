import { act, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'

import { ConversationWorkspace } from '../ConversationWorkspace'
import * as conversationApi from '../api'

vi.mock('@/lib/auth', () => ({
  getActiveWorkspaceId: () => 'workspace-1',
}))

vi.mock('@/features/chat/ChatPage', () => ({
  ChatPage: ({
    onTurnComplete,
    reportTitle,
  }: {
    onTurnComplete?: () => void
    reportTitle?: string | null
  }) => (
    <div>
      <button type="button" onClick={() => onTurnComplete?.()}>
        Complete report turn
      </button>
      <span data-testid="report-title">{reportTitle}</span>
    </div>
  ),
}))

vi.mock('../ReportCanvas', () => ({
  ReportCanvas: ({
    reportId,
    onManagePublication,
    onOpenPublish,
    onOpenView,
    onAskAboutTile,
  }: {
    reportId: string
    onManagePublication?: () => void
    onOpenPublish?: () => void
    onOpenView?: (view: 'published' | 'draft') => void
    onAskAboutTile?: (tileId: string, title: string) => void
  }) => (
    <div data-testid="report-canvas">
      {reportId}
      <button type="button" onClick={() => onAskAboutTile?.('view-1', 'Revenue')}>Ask about tile</button>
      <button type="button" onClick={onManagePublication}>Manage</button>
      <button type="button" onClick={onOpenPublish}>
        Trigger publish
      </button>
      <button type="button" onClick={() => onOpenView?.('published')}>
        Trigger view
      </button>
    </div>
  ),
}))

function ReportPageProbe() {
  const location = useLocation()
  return <output data-testid="report-page-probe">{`${location.pathname}${location.search}`}</output>
}

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>()
  return {
    ...actual,
    getConversationCanvas: vi.fn(),
  }
})

const canvas = {
  report_id: 'report-1',
  title: 'August sign-ups',
  visibility: 'private',
}

function renderWorkspace(path = '/datasets/dataset-1/chat/conversation-1', openReport = false) {
  return render(
    <MemoryRouter initialEntries={[{ pathname: path, state: { openReport } }]}>
      <Routes>
        <Route path="/datasets/:datasetId/chat/:conversationId" element={<ConversationWorkspace />} />
        <Route
          path="/datasets/:datasetId/conversations/:conversationId"
          element={<ConversationWorkspace />}
        />
        <Route path="/datasets/:datasetId/reports/:dashboardId" element={<ReportPageProbe />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('ConversationWorkspace', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(conversationApi.getConversationCanvas).mockResolvedValue(null)
  })

  it('opens a Report link on its canvas, keeps both panes mounted and switches back to ask', async () => {
    vi.mocked(conversationApi.getConversationCanvas).mockResolvedValue(canvas)
    renderWorkspace('/datasets/dataset-1/conversations/conversation-1', true)
    const report = await screen.findByRole('button', { name: 'Report' })
    const conversation = screen.getByRole('button', { name: 'Conversation' })
    const original = screen.getByTestId('report-canvas')
    expect(report).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(conversation)
    expect(conversation).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(report)
    expect(screen.getByTestId('report-canvas')).toBe(original)
    fireEvent.click(screen.getByText('Ask about tile'))
    expect(conversation).toHaveAttribute('aria-pressed', 'true')
    expect(conversationApi.getConversationCanvas).toHaveBeenCalledTimes(1)
  })

  it('keeps a direct conversation link on the conversation even with a Report', async () => {
    vi.mocked(conversationApi.getConversationCanvas).mockResolvedValue(canvas)
    renderWorkspace()
    expect(await screen.findByRole('button', { name: 'Conversation' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('opens the canvas when a turn builds the conversation’s report', async () => {
    vi.mocked(conversationApi.getConversationCanvas)
      .mockResolvedValueOnce(null)
      .mockResolvedValue(canvas)

    renderWorkspace()
    await act(async () => undefined)
    expect(screen.queryByTestId('report-canvas')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Complete report turn' }))
    await act(async () => undefined)

    expect(conversationApi.getConversationCanvas).toHaveBeenCalledTimes(2)
    expect(screen.getByTestId('report-canvas')).toHaveTextContent('report-1')
    expect(screen.getByTestId('report-title')).toHaveTextContent('August sign-ups')
  })

  it('keeps the canvas it has when a turn’s re-read of it fails', async () => {
    vi.mocked(conversationApi.getConversationCanvas)
      .mockResolvedValueOnce(canvas)
      .mockRejectedValueOnce(new Error('transient read failure'))

    renderWorkspace()
    await act(async () => undefined)
    expect(screen.getByTestId('report-canvas')).toHaveTextContent('report-1')

    fireEvent.click(screen.getByRole('button', { name: 'Complete report turn' }))
    await act(async () => undefined)

    expect(screen.getByTestId('report-canvas')).toHaveTextContent('report-1')
  })

  it('passes the opened report title to the conversation header', async () => {
    vi.mocked(conversationApi.getConversationCanvas).mockResolvedValue({
      report_id: 'report-1',
      title: 'Quarterly revenue',
      visibility: 'private',
    })

    renderWorkspace('/datasets/dataset-1/conversations/conversation-1')
    await act(async () => undefined)

    expect(screen.getByTestId('report-title')).toHaveTextContent('Quarterly revenue')
    expect(screen.getByTestId('report-canvas')).toHaveTextContent('report-1')
  })

  it('navigates to the report page with ?publish=1 when the canvas asks to publish', async () => {
    vi.mocked(conversationApi.getConversationCanvas).mockResolvedValue(canvas)

    renderWorkspace()
    await act(async () => undefined)
    expect(screen.getByTestId('report-canvas')).toHaveTextContent('report-1')

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Trigger publish' }))
    })

    expect(screen.getByTestId('report-page-probe')).toHaveTextContent(
      '/datasets/dataset-1/reports/report-1?publish=1',
    )
  })

  it('opens refresh and history on a stable management route', async () => {
    vi.mocked(conversationApi.getConversationCanvas).mockResolvedValue(canvas)
    renderWorkspace()
    fireEvent.click(await screen.findByRole('button', { name: 'Manage' }))
    expect(await screen.findByTestId('report-page-probe')).toHaveTextContent(
      '/datasets/dataset-1/reports/report-1?manage=1',
    )
  })

  it('navigates to the report page reader view when the canvas asks to view', async () => {
    vi.mocked(conversationApi.getConversationCanvas).mockResolvedValue(canvas)

    renderWorkspace()
    await act(async () => undefined)
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Trigger view' }))
    })

    expect(screen.getByTestId('report-page-probe')).toHaveTextContent(
      '/datasets/dataset-1/reports/report-1?view=published',
    )
  })
})
