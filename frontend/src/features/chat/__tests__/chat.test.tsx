import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import { ChatPage } from '@/features/chat/ChatPage'
import * as chatApi from '@/features/chat/api'
import * as conversationsApi from '@/features/conversations/api'
import { AskBar } from '@/features/chat/components/AskBar'
import { MessageRenderer } from '@/features/chat/components/MessageRenderer'
import { Sources } from '@/features/chat/components/Sources'
import { SqlPane } from '@/features/chat/components/SqlPane'
import { StarterChips } from '@/features/chat/components/StarterChips'
import { ThinkingTrace } from '@/features/chat/components/ThinkingTrace'
import * as healthApi from '@/lib/api/health'
import type { SSEEvent } from '@/lib/sseClient'
import { useChatComposer } from '@/features/chat/composerContext'

const navigate = vi.fn()

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>(
    'react-router-dom',
  )
  return {
    ...actual,
    useNavigate: () => navigate,
  }
})

vi.mock('@/features/chat/api', async () => {
  const actual = await vi.importActual<typeof import('@/features/chat/api')>(
    '@/features/chat/api',
  )
  return {
    ...actual,
    createConversation: vi.fn(),
    getConversation: vi.fn(),
    postMessage: vi.fn(),
    chatSSEPath: vi.fn(),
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
  }
})

vi.mock('@/lib/api/health', () => ({
  getDegradedStatus: vi.fn(),
}))

vi.mock('@/features/feedback/FeedbackRow', () => ({
  FeedbackRow: ({ turnId }: { turnId: string }) => (
    <div data-testid="feedback-row">feedback:{turnId}</div>
  ),
}))

vi.mock('@/features/conversations/api', () => ({
  keepTurn: vi.fn(),
  getAppliedContext: vi.fn(),
  getConversationCanvas: vi.fn(),
}))

// ─── AskBar ──────────────────────────────────────────────────────────────────

describe('AskBar', () => {
  it('calls onSubmit with trimmed value when Send is clicked', async () => {
    const onSubmit = vi.fn()
    render(<AskBar onSubmit={onSubmit} isStreaming={false} />)

    await userEvent.type(screen.getByRole('textbox'), '  how many orders?  ')
    await userEvent.click(screen.getByRole('button', { name: /send/i }))

    expect(onSubmit).toHaveBeenCalledWith('how many orders?')
  })

  it('send button is disabled when the input is blank', () => {
    render(<AskBar onSubmit={vi.fn()} isStreaming={false} />)
    expect(screen.getByRole('button', { name: /send/i })).toBeDisabled()
  })

  it('send button is disabled while streaming', async () => {
    render(<AskBar onSubmit={vi.fn()} isStreaming={true} />)
    const btn = screen.getByRole('button', { name: /send/i })
    expect(btn).toBeDisabled()
  })

  it('submits on Enter and clears the input', async () => {
    const onSubmit = vi.fn()
    render(<AskBar onSubmit={onSubmit} isStreaming={false} />)

    const input = screen.getByRole('textbox')
    await userEvent.type(input, 'revenue last month{Enter}')

    expect(onSubmit).toHaveBeenCalledWith('revenue last month')
    expect(input).toHaveValue('')
  })

  it('applies a prefill signal and focuses the composer without submitting', async () => {
    const onSubmit = vi.fn()
    const { rerender } = render(
      <AskBar onSubmit={onSubmit} isStreaming={false} />,
    )

    const input = screen.getByRole('textbox')
    expect(input).not.toHaveFocus()

    rerender(
      <AskBar
        onSubmit={onSubmit}
        isStreaming={false}
        prefillRequest={{ text: 'Break revenue down by region.', nonce: 1 }}
      />,
    )

    expect(input).toHaveValue('Break revenue down by region.')
    expect(onSubmit).not.toHaveBeenCalled()
    await waitFor(() => expect(input).toHaveFocus())
  })
})

// ─── StarterChips ─────────────────────────────────────────────────────────────

describe('StarterChips', () => {
  it('renders a chip for each starter question', () => {
    const questions = ['How many orders?', 'Top 5 products?']
    render(<StarterChips questions={questions} onPick={vi.fn()} />)

    expect(screen.getByRole('button', { name: 'How many orders?' })).toHaveAttribute(
      'aria-label',
      'How many orders?',
    )
    expect(screen.getByRole('button', { name: 'Top 5 products?' })).toHaveAttribute(
      'aria-label',
      'Top 5 products?',
    )
  })

  it('calls onPick with the question text when a chip is clicked', async () => {
    const onPick = vi.fn()
    render(<StarterChips questions={['Top 5 products?']} onPick={onPick} />)

    await userEvent.click(screen.getByText('Top 5 products?'))
    expect(onPick).toHaveBeenCalledWith('Top 5 products?')
  })
})

// ─── ThinkingTrace ────────────────────────────────────────────────────────────

describe('ThinkingTrace', () => {
  it('shows pulsing loading indicator while streaming with no entries', () => {
    render(<ThinkingTrace entries={[]} streaming={true} />)
    expect(screen.getByTestId('thinking-pulse')).toBeInTheDocument()
  })

  it('renders each entry text while streaming', () => {
    const entries = [{ text: 'Identified fact_orders' }, { text: 'Generated SQL' }]
    render(<ThinkingTrace entries={entries} streaming={true} />)

    expect(screen.getByText('Identified fact_orders')).toBeInTheDocument()
    expect(screen.getByText('Generated SQL')).toBeInTheDocument()
  })

  it('collapses to a one-line summary when streaming is done', () => {
    const entries = [{ text: 'Entry 1' }, { text: 'Entry 2' }]
    render(<ThinkingTrace entries={entries} streaming={false} />)

    expect(screen.queryByTestId('thinking-pulse')).not.toBeInTheDocument()
    expect(screen.queryByText('Entry 1')).not.toBeInTheDocument()
    expect(screen.getByTestId('thinking-summary')).toBeInTheDocument()
  })

  it('renders nothing once done if the model emitted no reasoning', () => {
    const { container } = render(
      <ThinkingTrace entries={[]} streaming={false} summaryLabel="Thought for 55s" />,
    )
    expect(container).toBeEmptyDOMElement()
  })

  it('expands to show entries when the summary is clicked', async () => {
    const entries = [{ text: 'Entry 1' }]
    render(<ThinkingTrace entries={entries} streaming={false} />)

    await userEvent.click(screen.getByTestId('thinking-summary'))
    expect(screen.getByText('Entry 1')).toBeInTheDocument()
  })

  it('renders a rephrasing chip when the capped-loop hint has fired', () => {
    render(
      <ThinkingTrace
        entries={[
          {
            text: (
              'I’ve tried several cuts and the result is still empty. '
              + 'I should widen the lens or verify the filter instead of burning more queries.'
            ),
          },
        ]}
        streaming={false}
      />,
    )

    expect(screen.getByText('Agent suggested rephrasing')).toBeInTheDocument()
  })
})

// ─── SqlPane ──────────────────────────────────────────────────────────────────

describe('SqlPane', () => {
  const baseSql = {
    sql: 'SELECT count(*) FROM orders',
    purpose: 'count orders',
    rowCount: 1,
    durationMs: 84,
    rows: [{ count: 42 }],
  }

  it('is collapsed by default and reveals SQL when opened', async () => {
    render(<SqlPane {...baseSql} />)

    expect(screen.getByRole('button', { name: /show query/i })).toBeInTheDocument()
    expect(screen.queryByText('SELECT count(*) FROM orders')).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /show query/i }))

    expect(screen.getByText('SELECT count(*) FROM orders')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /copy sql/i })).toBeInTheDocument()
  })

  it('shows the row count and duration', () => {
    render(<SqlPane {...baseSql} />)
    expect(screen.getByText(/1 row/i)).toBeInTheDocument()
    expect(screen.getByText(/84\s*ms/i)).toBeInTheDocument()
  })

  it('shows the collapsed summary metadata', () => {
    render(<SqlPane {...baseSql} />)
    expect(screen.getByText(/84 ms/i)).toBeInTheDocument()
  })

  it('copies the SQL when the copy button is clicked', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.assign(navigator, {
      clipboard: { writeText },
    })

    render(<SqlPane {...baseSql} />)

    await userEvent.click(screen.getByRole('button', { name: /show query/i }))
    await userEvent.click(screen.getByRole('button', { name: /copy sql/i }))

    expect(writeText).toHaveBeenCalledWith('SELECT count(*) FROM orders')
  })

  it('caps the preview at 3 result rows once opened', async () => {
    const manyRows = [
      { val: 'a' }, { val: 'b' }, { val: 'c' }, { val: 'd' }, { val: 'e' },
    ]
    render(<SqlPane {...baseSql} rows={manyRows} rowCount={5} />)

    await userEvent.click(screen.getByRole('button', { name: /show query/i }))

    expect(screen.getAllByTestId('sql-result-row')).toHaveLength(3)
  })

  it('shows a failure summary and the error detail when the query failed', async () => {
    render(
      <SqlPane
        sql="SELECT ftd FROM operators"
        purpose="top operators"
        rowCount={0}
        durationMs={30}
        rows={[]}
        errorCode="CustomerDBQueryError"
        errorMessage="Customer database rejected the query. Re-check identifiers and simplify it."
      />,
    )

    expect(screen.getByText(/query failed/i)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /show query/i }))

    const alert = screen.getByTestId('sql-error')
    expect(alert).toHaveTextContent('CustomerDBQueryError')
    expect(alert).toHaveTextContent('Customer database rejected the query.')
  })
})

// ─── Sources ──────────────────────────────────────────────────────────────────

describe('Sources', () => {
  it('renders distinct source table pills derived from SQL', () => {
    render(
      <Sources
        queries={[
          { sql: 'SELECT * FROM fact_orders JOIN dim_customers ON fact_orders.customer_id = dim_customers.id' },
          { sql: 'SELECT * FROM fact_orders JOIN dim_regions ON dim_regions.id = fact_orders.region_id' },
        ]}
      />,
    )

    expect(screen.getByText('Sources')).toBeInTheDocument()
    expect(screen.getByText('fact_orders')).toBeInTheDocument()
    expect(screen.getByText('dim_customers')).toBeInTheDocument()
    expect(screen.getByText('dim_regions')).toBeInTheDocument()
    expect(screen.getAllByText('fact_orders')).toHaveLength(1)
  })

  it('renders nothing when queries do not reference tables', () => {
    const { container } = render(<Sources queries={[{ sql: 'SELECT 1' }]} />)
    expect(container).toBeEmptyDOMElement()
  })
})

// ─── MessageRenderer ──────────────────────────────────────────────────────────

describe('MessageRenderer', () => {
  it('keeps the streaming header generic and renders the current trace step once', () => {
    render(
      <MessageRenderer
        who="assistant"
        state="streaming"
        thinkingStreaming
        timeline={[
          {
            id: 'work-1',
            label: 'Checking whether Q1 orders exist.',
            state: 'running',
          },
        ]}
      />,
    )

    expect(screen.getByText('Thinking…')).toBeInTheDocument()
    expect(screen.getAllByText('Checking whether Q1 orders exist.')).toHaveLength(1)
  })

  it('does not render a second thinking pulse while the first work step is still arriving', () => {
    render(
      <MessageRenderer
        who="assistant"
        state="streaming"
        thinkingStreaming
        timeline={[]}
      />,
    )

    expect(screen.getByText('Thinking…')).toBeInTheDocument()
    expect(screen.queryByTestId('agent-timeline-pulse')).not.toBeInTheDocument()
    expect(screen.queryByTestId('thinking-pulse')).not.toBeInTheDocument()
  })

  it('renders a user message right-aligned with warm-sand background', () => {
    render(<MessageRenderer who="user" text="How many orders?" />)
    const bubble = screen.getByTestId('user-bubble')
    expect(bubble).toHaveTextContent('How many orders?')
    expect(bubble).toHaveClass('cx-userbub')
  })

  it('renders assistant prose text', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose="Revenue increased last quarter."
        state="complete"
      />,
    )
    expect(screen.getByText('Revenue increased last quarter.')).toBeInTheDocument()
  })

  it('renders assistant prose as markdown', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose={'## Revenue\n\n**Up** 12% week over week.\n\n- ARR\n- Retention\n\n[Open dashboard](https://example.com)'}
        state="complete"
      />,
    )

    expect(screen.getByRole('heading', { name: 'Revenue' })).toBeInTheDocument()
    expect(screen.getByText('Up')).toContainHTML('strong')
    expect(screen.getByRole('list')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open dashboard' })).toHaveAttribute(
      'href',
      'https://example.com',
    )
    expect(screen.queryByText('## Revenue')).not.toBeInTheDocument()
  })

  it('does not promote a short bold answer into an oversized title', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose={'**Revenue increased 12%**\n\nRetention held steady.'}
        state="complete"
      />,
    )

    expect(
      screen.queryByRole('heading', { name: 'Revenue increased 12%' }),
    ).not.toBeInTheDocument()
    expect(screen.getByText('Revenue increased 12%')).toContainHTML('strong')
    expect(screen.queryByText('**Revenue increased 12%**')).not.toBeInTheDocument()
    expect(screen.getByText('Retention held steady.')).toBeInTheDocument()
  })

  it('draws a legacy widget after the takeaway without promoting it to a heading', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose="Nordics leads with 258 FTDs."
        state="complete"
        widgets={[
          {
            widget: 'ranked_breakdown',
            version: 1,
            eyebrow: 'Region',
            title: 'FTDs by region',
            x_label: 'FTDs',
            items: [
              { label: 'Nordics', value: 258 },
              { label: 'DACH', value: 200 },
            ],
          },
        ]}
      />,
    )

    expect(
      screen.queryByRole('heading', { name: 'Nordics leads with 258 FTDs.' }),
    ).not.toBeInTheDocument()
    const takeaway = screen.getByText('Nordics leads with 258 FTDs.')
    const widget = screen.getByText('FTDs by region')
    expect(takeaway.compareDocumentPosition(widget) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('renders assistant answers through the redesigned answer card hierarchy', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose={'## Revenue snapshot\n\nRevenue increased 12% week over week.'}
        state="complete"
        widgets={[
          {
            widget: 'single_number',
            version: 1,
            eyebrow: 'Revenue',
            label: 'Net revenue',
            value: '$12.4k',
          },
        ]}
        queries={[
          {
            query_id: 'query-1',
            sql: 'SELECT * FROM fact_orders JOIN dim_customers ON fact_orders.customer_id = dim_customers.id',
            purpose: 'inspect revenue',
            rowCount: 1,
            durationMs: 84,
            rows: [{ revenue: 12400 }],
          },
        ]}
      />,
    )

    const headline = screen.getByRole('heading', { name: 'Revenue snapshot' })
    const widget = screen.getByText('Net revenue')
    const body = screen.getByText('Revenue increased 12% week over week.')
    const source = screen.getByText('fact_orders')
    const sqlToggle = screen.getByRole('button', { name: /show query/i })

    expect(screen.queryByText("Claude's take")).not.toBeInTheDocument()
    expect(headline.compareDocumentPosition(body) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(body.compareDocumentPosition(widget) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(widget.compareDocumentPosition(source) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(source.compareDocumentPosition(sqlToggle) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.queryByText('✦')).not.toBeInTheDocument()
  })

  it('preserves additional assistant widgets after the lead widget', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose="Revenue improved."
        state="complete"
        widgets={[
          {
            widget: 'single_number',
            version: 1,
            eyebrow: 'Revenue',
            label: 'Net revenue',
            value: '$12.4k',
          },
          {
            widget: 'single_number',
            version: 1,
            eyebrow: 'Orders',
            label: 'Orders',
            value: '182',
          },
        ]}
      />,
    )

    expect(screen.getByText('Net revenue')).toBeInTheDocument()
    expect(screen.getByText('182')).toBeInTheDocument()
  })

  it('shows an incomplete pill when state is incomplete', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose="Partial answer."
        state="incomplete"
      />,
    )
    expect(screen.getByTestId('incomplete-pill')).toBeInTheDocument()
  })

  it('renders follow-up chips after the answer and calls back with the prefill text', async () => {
    const onSelectFollowUp = vi.fn()
    render(
      <MessageRenderer
        who="assistant"
        prose="Revenue increased."
        state="complete"
        followUps={[
          {
            label: 'Break that down by region',
            prefill: 'Break revenue growth down by region.',
          },
        ]}
        onSelectFollowUp={onSelectFollowUp}
      />,
    )

    const prose = screen.getByText('Revenue increased.')
    const chip = screen.getByRole('button', {
      name: 'Break that down by region',
    })
    expect(
      prose.compareDocumentPosition(chip) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()

    await userEvent.click(chip)
    expect(onSelectFollowUp).toHaveBeenCalledWith({
      label: 'Break that down by region',
      prefill: 'Break revenue growth down by region.',
    })
  })

  it('does not show the incomplete pill for complete turns', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose="Full answer."
        state="complete"
      />,
    )
    expect(screen.queryByTestId('incomplete-pill')).not.toBeInTheDocument()
  })

  it('renders feedback row for complete assistant turns', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose="Full answer."
        state="complete"
        canGiveFeedback
        turnId="turn-complete"
      />,
    )

    expect(screen.getByTestId('feedback-row')).toHaveTextContent(
      'feedback:turn-complete',
    )
  })

  it('renders feedback row for incomplete assistant turns', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose="Partial answer."
        state="incomplete"
        canGiveFeedback
        turnId="turn-incomplete"
      />,
    )

    expect(screen.getByTestId('feedback-row')).toHaveTextContent(
      'feedback:turn-incomplete',
    )
  })

  it('opens a failure popover with a trace link for incomplete turns', async () => {
    render(
      <MessageRenderer
        who="assistant"
        prose="Partial answer."
        state="incomplete"
        canViewTrace={true}
        conversationId="conv-1"
        turnId="turn-incomplete"
      />,
    )

    expect(screen.queryByRole('button', { name: /view trace/i })).not.toBeInTheDocument()

    await userEvent.click(screen.getByTestId('incomplete-pill'))

    expect(screen.getByText('Why did this fail?')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /view trace/i })).toBeInTheDocument()
  })

  it('marks an undone conversational edit without removing its receipt', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose="Renamed the report to Revenue snapshot."
        state="complete"
        undone
      />,
    )

    expect(
      screen.getByText('Renamed the report to Revenue snapshot.'),
    ).toBeInTheDocument()
    expect(screen.getByText('Undone')).toBeInTheDocument()
  })

  it('keeps a completed answer through Keep without placing it on a report', async () => {
    vi.mocked(conversationsApi.keepTurn).mockResolvedValue({
      report_id: null,
      tile_id: null,
      pin_id: 'pin-1',
      operation_id: null,
      title: 'Orders',
      created_report: false,
      run_continuation: false,
    })
    render(
      <MessageRenderer
        who="assistant"
        prose="There were 42 orders."
        state="complete"
        conversationId="conv-1"
        turnId="turn-1"
        canPin
        keepEligible
        widgets={[
          {
            widget: 'single_number',
            version: 1,
            eyebrow: 'Metric',
            label: 'Orders',
            value: '42',
          },
        ]}
      />,
    )

    await userEvent.click(screen.getByRole('button', { name: 'Keep this answer' }))
    await waitFor(() => {
      expect(conversationsApi.keepTurn).toHaveBeenCalledWith('conv-1', 'turn-1')
    })
    expect(screen.getByRole('button', { name: 'Kept' })).toBeDisabled()
    expect(screen.getByRole('status')).toHaveTextContent('Kept. Find it in Kept Answers.')
  })

  it('links the Kept notice to Kept Answers when rendered in a Dataset route', async () => {
    vi.mocked(conversationsApi.keepTurn).mockResolvedValue({
      report_id: null,
      tile_id: null,
      pin_id: 'pin-1',
      operation_id: null,
      title: 'Orders',
      created_report: false,
      run_continuation: false,
    })
    render(
      <MemoryRouter initialEntries={['/datasets/ds-1/chat/conv-1']}>
        <Routes>
          <Route
            path="/datasets/:datasetId/chat/:conversationId"
            element={
              <MessageRenderer
                who="assistant"
                prose="There were 42 orders."
                state="complete"
                conversationId="conv-1"
                turnId="turn-1"
                canPin
                keepEligible
              />
            }
          />
        </Routes>
      </MemoryRouter>,
    )

    await userEvent.click(screen.getByRole('button', { name: 'Keep this answer' }))
    expect(await screen.findByRole('link', { name: 'Kept Answers' })).toHaveAttribute(
      'href',
      '/datasets/ds-1/kept-answers?pin=pin-1',
    )
  })

  it('shows Add to report on a keep-eligible answer and sends its turn id', async () => {
    const onAddToReport = vi.fn()
    render(
      <MessageRenderer
        who="assistant"
        prose="There were 42 orders."
        state="complete"
        conversationId="conv-1"
        turnId="turn-1"
        keepEligible
        onAddToReport={onAddToReport}
      />,
    )

    await userEvent.click(screen.getByRole('button', { name: 'Add this answer to the report' }))
    expect(onAddToReport).toHaveBeenCalledWith({ turn_id: 'turn-1' })
  })

  it('hides Add to report when the answer is not keep-eligible and disables it while streaming', () => {
    const { rerender } = render(
      <MessageRenderer
        who="assistant"
        prose="There were 42 orders."
        state="complete"
        conversationId="conv-1"
        turnId="turn-1"
        onAddToReport={vi.fn()}
      />,
    )
    expect(screen.queryByRole('button', { name: 'Add this answer to the report' })).not.toBeInTheDocument()

    rerender(
      <MessageRenderer
        who="assistant"
        prose="There were 42 orders."
        state="complete"
        conversationId="conv-1"
        turnId="turn-1"
        keepEligible
        addToReportDisabled
        onAddToReport={vi.fn()}
      />,
    )
    expect(screen.getByRole('button', { name: 'Add this answer to the report' })).toBeDisabled()
  })

  it('does not enable Keep until eligibility says the save will succeed', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose="There were 42 orders."
        state="complete"
        conversationId="conv-1"
        turnId="turn-1"
        canPin
        widgets={[
          {
            widget: 'single_number',
            version: 1,
            eyebrow: 'Metric',
            label: 'Orders',
            value: '42',
          },
        ]}
      />,
    )

    expect(screen.getByRole('button', { name: 'Keep this answer' })).toBeDisabled()
  })
})

// ─── ChatPage ─────────────────────────────────────────────────────────────────

function renderChatPage(
  datasetId = 'ds-1',
  conversationId?: string,
  onTurnComplete?: () => void,
  undoneOperationIds?: ReadonlySet<string>,
  reportTitle?: string,
) {
  const path = conversationId
    ? `/datasets/${datasetId}/chat/${conversationId}`
    : `/datasets/${datasetId}/chat`
  const chatProps = { onTurnComplete, undoneOperationIds, reportTitle }
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route
          path="/datasets/:datasetId/chat"
          element={<ChatPage {...chatProps} />}
        />
        <Route
          path="/datasets/:datasetId/chat/:conversationId"
          element={<ChatPage {...chatProps} />}
        />
      </Routes>
    </MemoryRouter>,
  )
}

describe('ChatPage', () => {
  afterEach(() => {
    vi.unstubAllEnvs()
  })

  beforeEach(() => {
    vi.resetAllMocks()
    vi.stubEnv(
      'VITE_BOOTSTRAP_WORKSPACE_ID',
      '11111111-1111-1111-1111-111111111111',
    )
    vi.mocked(chatApi.getDataset).mockResolvedValue({
      id: 'ds-1',
      table_name: 'Orders',
      starter_questions: ['Top products?', 'Revenue this month?'],
      semantic_layer: {},
      profiling: {},
      schema_version: 'v1',
      can_view_trace: false,
      can_edit_semantic_layer: false,
      can_chat: true,
      dataset_refresh_paused: false,
    } as Parameters<typeof chatApi.getDataset>[0] extends string ? Awaited<ReturnType<typeof chatApi.getDataset>> : never)
    vi.mocked(chatApi.listConversations).mockResolvedValue([])
    vi.mocked(chatApi.getConversation).mockResolvedValue({
      id: 'conv-route',
      title: 'Revenue by week',
      created_at: '2026-05-12T14:00:00Z',
      soft_deleted_at: null,
      turns: [],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>)
    vi.mocked(chatApi.chatSSEPath).mockReturnValue('/api/chat/stream')
    vi.mocked(chatApi.createConversation).mockResolvedValue({ id: 'conv-1' })
    vi.mocked(chatApi.postMessage).mockReturnValue({ close: vi.fn() })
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
  })

  it('renders schema-version pill on the dataset header', async () => {
    renderChatPage()
    await waitFor(() => {
      expect(screen.getByText('Schema v1')).toBeInTheDocument()
    })
  })

  it('renders the dataset breadcrumb for chat routes', async () => {
    renderChatPage()

    const breadcrumb = await screen.findByRole('navigation', { name: 'Breadcrumbs' })
    expect(within(breadcrumb).getByText('Orders')).toBeInTheDocument()
    expect(within(breadcrumb).queryByRole('link', { name: 'Orders' })).not.toBeInTheDocument()
  })

  it('opens a selected conversation through its typed, encoded destination', async () => {
    vi.mocked(chatApi.listConversations).mockResolvedValue([
      {
        id: 'conv/next',
        title: 'Next conversation',
        created_at: '2026-05-12T14:00:00Z',
        soft_deleted_at: null,
      },
    ])

    renderChatPage()

    await userEvent.click(await screen.findByRole('button', { name: /Next conversation/ }))

    expect(navigate).toHaveBeenCalledWith('/datasets/ds-1/conversations/conv%2Fnext')
  })

  it('returns to the typed Chat root after deleting the selected conversation', async () => {
    vi.mocked(chatApi.listConversations).mockResolvedValue([
      {
        id: 'conv-route',
        title: 'Revenue by week',
        created_at: '2026-05-12T14:00:00Z',
        soft_deleted_at: null,
      },
    ])

    renderChatPage('ds-1', 'conv-route')

    await userEvent.click(await screen.findByLabelText('Conversation actions'))
    await userEvent.click(screen.getByRole('menuitem', { name: 'Move to Trash' }))

    await waitFor(() => expect(chatApi.softDeleteConversation).toHaveBeenCalledWith('conv-route'))
    expect(navigate).toHaveBeenCalledWith('/datasets/ds-1/conversations')
  })

  it('starts a new conversation at the typed Chat root', async () => {
    renderChatPage('ds-1', 'conv-route')

    await userEvent.click(
      await screen.findByRole('button', { name: /new conversation/i }),
    )

    expect(navigate).toHaveBeenCalledWith('/datasets/ds-1/conversations')
  })

  it('names the audience before someone asks a Dataset question', async () => {
    renderChatPage()
    expect(await screen.findByRole('textbox', { name: 'Ask a question' })).toHaveAccessibleDescription(
      'Admins and Members with access to this dataset can read this conversation.',
    )
  })

  it('distinguishes Report editors from readers of the publication', async () => {
    renderChatPage('ds-1', 'conv-route', undefined, undefined, 'August review')
    expect(await screen.findByRole('textbox', { name: 'Ask a question' })).toHaveAccessibleDescription(
      'Only report editors, including admins, can read this conversation.',
    )
  })

  it('shows starter chips from the dataset on empty state', async () => {
    renderChatPage()
    await waitFor(() => {
      expect(screen.getByText('Top products?')).toBeInTheDocument()
    })
    expect(screen.getByText('Revenue this month?')).toBeInTheDocument()
  })

  it('renders the degradation banner when health reports degraded status', async () => {
    vi.mocked(healthApi.getDegradedStatus).mockResolvedValue({
      degraded: true,
      reason: 'Failure rate is 33% across 6 recent attempts.',
      failure_rate: {
        degraded: true,
        reason: 'Failure rate is 33% across 6 recent attempts.',
        attempt_count: 6,
        failure_count: 2,
      },
      authoring_pool: {
        degraded: false,
        availability: 'unknown',
        reason: null,
        pools: [],
      },
    })

    renderChatPage()

    expect(await screen.findByRole('status')).toHaveTextContent(
      'Failure rate is 33% across 6 recent attempts.',
    )
  })

  it('polls degraded health every 30 seconds while chat is mounted', async () => {
    const intervalId = 4242
    const setIntervalSpy = vi
      .spyOn(window, 'setInterval')
      .mockImplementation(((handler: TimerHandler) => {
        if (typeof handler === 'function') {
          handler()
        }
        return intervalId
      }) as unknown as typeof window.setInterval)
    const clearIntervalSpy = vi.spyOn(window, 'clearInterval')

    try {
      const view = renderChatPage()

      await waitFor(() => expect(healthApi.getDegradedStatus).toHaveBeenCalledTimes(2))
      expect(setIntervalSpy).toHaveBeenCalledWith(expect.any(Function), 30_000)
      view.unmount()
      expect(clearIntervalSpy).toHaveBeenCalledWith(intervalId)
    } finally {
      setIntervalSpy.mockRestore()
      clearIntervalSpy.mockRestore()
    }
  })

  it('submitting a question opens an SSE stream', async () => {
    renderChatPage()
    await waitFor(() => screen.getByText('Top products?'))

    await userEvent.type(screen.getByRole('textbox', { name: 'Ask a question' }), 'How many orders?')
    await userEvent.click(screen.getByRole('button', { name: /send/i }))

    await waitFor(() => expect(chatApi.createConversation).toHaveBeenCalled())
    expect(chatApi.postMessage).toHaveBeenCalledWith(
      'ds-1',
      'conv-1',
      'How many orders?',
      expect.any(Function),
      expect.any(Function),
      undefined,
      undefined,
      expect.any(String),
      expect.any(Function),
    )
  })

  it('tells the workspace the created conversation id so the canvas can open', async () => {
    const onConversationReady = vi.fn()
    render(
      <MemoryRouter initialEntries={['/datasets/ds-1/chat']}>
        <Routes>
          <Route
            path="/datasets/:datasetId/chat"
            element={<ChatPage onConversationReady={onConversationReady} />}
          />
        </Routes>
      </MemoryRouter>,
    )
    await waitFor(() => screen.getByText('Top products?'))

    await userEvent.type(screen.getByRole('textbox', { name: 'Ask a question' }), 'How many orders?')
    await userEvent.click(screen.getByRole('button', { name: /send/i }))

    await waitFor(() => expect(onConversationReady).toHaveBeenCalledWith('conv-1'))
  })

  it('replaces the collection URL with the new conversation URL after the first send', async () => {
    render(
      <MemoryRouter initialEntries={['/datasets/ds-1/chat']}>
        <Routes>
          <Route path="/datasets/:datasetId/chat" element={<ChatPage />} />
          <Route path="/datasets/:datasetId/chat/:conversationId" element={<ChatPage />} />
        </Routes>
      </MemoryRouter>,
    )
    await waitFor(() => screen.getByText('Top products?'))

    await userEvent.type(screen.getByRole('textbox', { name: 'Ask a question' }), 'How many orders?')
    await userEvent.click(screen.getByRole('button', { name: /send/i }))

    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith('/datasets/ds-1/conversations/conv-1', {
        replace: true,
      }),
    )
  })

  it('does not navigate again when a question is sent into an already-routed conversation', async () => {
    renderChatPage('ds-1', 'conv-route')
    await waitFor(() => screen.getByText('Top products?'))

    await userEvent.type(screen.getByRole('textbox', { name: 'Ask a question' }), 'How many orders?')
    await userEvent.click(screen.getByRole('button', { name: /send/i }))

    await waitFor(() => expect(chatApi.postMessage).toHaveBeenCalled())
    expect(navigate).not.toHaveBeenCalled()
  })

  it('posts to the route conversation when the URL names one', async () => {
    renderChatPage('ds-1', 'conv-route')
    await waitFor(() => screen.getByText('Top products?'))

    await userEvent.type(screen.getByRole('textbox', { name: 'Ask a question' }), 'How many orders?')
    await userEvent.click(screen.getByRole('button', { name: /send/i }))

    await waitFor(() => expect(chatApi.postMessage).toHaveBeenCalled())
    expect(chatApi.createConversation).not.toHaveBeenCalled()
    expect(chatApi.postMessage).toHaveBeenCalledWith(
      'ds-1',
      'conv-route',
      'How many orders?',
      expect.any(Function),
      expect.any(Function),
      undefined,
      undefined,
      expect.any(String),
      expect.any(Function),
    )
  })

  function mockAnswer(canChat: boolean) {
    vi.mocked(chatApi.getDataset).mockResolvedValue({
      id: 'ds-1',
      table_name: 'Orders',
      starter_questions: [],
      semantic_layer: {},
      profiling: {},
      schema_version: 'v1',
      can_view_trace: false,
      can_edit_semantic_layer: false,
      can_chat: canChat,
      can_manage_access: false,
      can_pin: true,
      dataset_refresh_paused: false,
    } as Awaited<ReturnType<typeof chatApi.getDataset>>)
    vi.mocked(chatApi.getConversation).mockResolvedValue({
      id: 'conv-route',
      title: 'Revenue',
      created_at: '2026-05-12T14:00:00Z',
      soft_deleted_at: null,
      turns: [
        {
          id: 'turn-user',
          role: 'user',
          content: 'What was total revenue last 30 days?',
          sql_runs: [],
          widget_spec: null,
          thinking_trace: [],
          follow_ups: [],
          state: 'complete',
        },
        {
          id: 'turn-answer',
          role: 'assistant',
          content: 'Revenue was $4.42M.',
          sql_runs: [],
          widget_spec: {
            widget: 'single_number',
            version: 1,
            eyebrow: 'Revenue',
            label: 'Total revenue',
            value: '$4.42M',
          },
          thinking_trace: [],
          follow_ups: [
            { label: 'Show the trend', prefill: 'Show the last 30 day trend' },
          ],
          state: 'complete',
          keep_eligible: true,
        },
      ],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>)
  }

  it('allows reading and copying without offering actions that require Chat', async () => {
    mockAnswer(false)
    renderChatPage('ds-1', 'conv-route')
    const thread = await screen.findByTestId('chat-thread')
    expect(await within(thread).findByText('What was total revenue last 30 days?')).toBeInTheDocument()
    expect(await screen.findByText(/read this dataset's conversations/i)).toBeInTheDocument()
    expect(within(thread).getByRole('button', { name: 'Copy' })).toBeInTheDocument()
    expect(screen.queryByTestId('feedback-row')).not.toBeInTheDocument()
    for (const name of ['Keep this answer', 'Add this answer to the report', 'Show the trend']) {
      expect(within(thread).queryByRole('button', { name })).not.toBeInTheDocument()
    }
  })

  it('keeps an answer without opening a report or posting anything', async () => {
    mockAnswer(true)
    vi.mocked(conversationsApi.keepTurn).mockResolvedValue({
      report_id: null,
      tile_id: null,
      pin_id: 'pin-1',
      operation_id: null,
      title: 'Total revenue',
      created_report: false,
      run_continuation: false,
    })

    renderChatPage('ds-1', 'conv-route')

    const thread = await screen.findByTestId('chat-thread')
    expect(within(thread).getByText('What was total revenue last 30 days?')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Keep this answer' }))

    await waitFor(() => expect(conversationsApi.keepTurn).toHaveBeenCalled())
    expect(chatApi.postMessage).not.toHaveBeenCalled()
    expect(within(thread).getByRole('button', { name: 'Show the trend' })).toBeInTheDocument()
  })

  it('Add to report sends a chat message carrying the answer turn id', async () => {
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
      can_pin: true,
      dataset_refresh_paused: false,
    } as Awaited<ReturnType<typeof chatApi.getDataset>>)
    vi.mocked(chatApi.getConversation).mockResolvedValue({
      id: 'conv-route',
      title: 'Revenue',
      created_at: '2026-05-12T14:00:00Z',
      soft_deleted_at: null,
      turns: [
        {
          id: 'turn-user',
          role: 'user',
          content: 'What was total revenue last 30 days?',
          sql_runs: [],
          widget_spec: null,
          thinking_trace: [],
          follow_ups: [],
          state: 'complete',
        },
        {
          id: 'turn-answer',
          role: 'assistant',
          content: 'Revenue was $4.42M.',
          sql_runs: [],
          widget_spec: {
            widget: 'single_number',
            version: 1,
            eyebrow: 'Revenue',
            label: 'Total revenue',
            value: '$4.42M',
          },
          thinking_trace: [],
          follow_ups: [
            { label: 'Show the trend', prefill: 'Show the last 30 day trend' },
          ],
          state: 'complete',
          keep_eligible: true,
        },
      ],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>)
    renderChatPage('ds-1', 'conv-route')

    const thread = await screen.findByTestId('chat-thread')
    expect(within(thread).getByText('What was total revenue last 30 days?')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Add this answer to the report' }))

    await waitFor(() => expect(chatApi.postMessage).toHaveBeenCalled())
    expect(chatApi.postMessage).toHaveBeenCalledWith(
      'ds-1',
      'conv-route',
      'Add this answer to the report',
      expect.any(Function),
      expect.any(Function),
      undefined,
      { turn_id: 'turn-answer' },
      expect.any(String),
      expect.any(Function),
    )
    expect(conversationsApi.keepTurn).not.toHaveBeenCalled()
  })

  it('Keep and Add to report on a supporting visual name the visual', async () => {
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
      can_pin: true,
      dataset_refresh_paused: false,
    } as Awaited<ReturnType<typeof chatApi.getDataset>>)
    const kpi = (label: string) => ({
      widget: 'single_number',
      version: 1,
      eyebrow: 'Revenue',
      label,
      value: '$4.42M',
    })
    vi.mocked(chatApi.getConversation).mockResolvedValue({
      id: 'conv-route',
      title: 'Revenue',
      created_at: '2026-05-12T14:00:00Z',
      soft_deleted_at: null,
      turns: [
        {
          id: 'turn-user',
          role: 'user',
          content: 'How is revenue?',
          sql_runs: [],
          widget_spec: null,
          thinking_trace: [],
          follow_ups: [],
          state: 'complete',
        },
        {
          id: 'turn-answer',
          role: 'assistant',
          content: 'Revenue was $4.42M.\n\n[[visual:answer]]\n\nBy region.\n\n[[visual:regions]]',
          sql_runs: [],
          widget_spec: kpi('Total revenue'),
          visuals: [
            {
              id: 'answer',
              title: 'Total revenue',
              sql: 'SELECT 1',
              chart: {},
              query_id: 'q1',
              widget_spec: kpi('Total revenue'),
            },
            {
              id: 'regions',
              title: 'Revenue by region',
              sql: 'SELECT 2',
              chart: {},
              query_id: 'q2',
              widget_spec: kpi('Revenue by region'),
            },
          ],
          thinking_trace: [],
          follow_ups: [],
          state: 'complete',
          keep_eligible: true,
          visual_keep: {
            answer: { eligible: true, reason: null },
            regions: { eligible: true, reason: null },
          },
        },
      ],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>)
    vi.mocked(conversationsApi.keepTurn).mockResolvedValue({
      report_id: null,
      tile_id: null,
      pin_id: 'pin-2',
      operation_id: null,
      title: 'Revenue by region',
      created_report: false,
      run_continuation: false,
    })
    renderChatPage('ds-1', 'conv-route')

    await screen.findByTestId('chat-thread')
    await userEvent.click(
      await screen.findByRole('button', { name: 'Actions for Revenue by region' }),
    )
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Keep this visual' }))
    await waitFor(() =>
      expect(conversationsApi.keepTurn).toHaveBeenCalledWith(
        'conv-route',
        'turn-answer',
        { scope: 'visual', visualId: 'regions' },
      ),
    )

    await userEvent.click(screen.getByRole('button', { name: 'Actions for Revenue by region' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Add this visual to report' }))
    await waitFor(() => expect(chatApi.postMessage).toHaveBeenCalled())
    expect(chatApi.postMessage).toHaveBeenCalledWith(
      'ds-1',
      'conv-route',
      'Add this visual to the report',
      expect.any(Function),
      expect.any(Function),
      undefined,
      { turn_id: 'turn-answer', scope: 'visual', visual_id: 'regions' },
      expect.any(String),
      expect.any(Function),
    )
  })

  it('gives the composer artifact action a sender for pin add-to-report messages', async () => {
    render(
      <MemoryRouter initialEntries={['/datasets/ds-1/chat/conv-route']}>
        <Routes>
          <Route
            path="/datasets/:datasetId/chat/:conversationId"
            element={
              <ChatPage
                artifactAction={<PickKeptAnswer />}
              />
            }
          />
        </Routes>
      </MemoryRouter>,
    )

    await userEvent.click(await screen.findByRole('button', { name: 'Pick kept answer' }))

    await waitFor(() => expect(chatApi.postMessage).toHaveBeenCalled())
    expect(chatApi.postMessage).toHaveBeenCalledWith(
      'ds-1',
      'conv-route',
      'Add \u201cRevenue\u201d to the report',
      expect.any(Function),
      expect.any(Function),
      undefined,
      { pin_id: 'pin-9' },
      expect.any(String),
      expect.any(Function),
    )
  })

  it('enables Keep from the done event without waiting for a conversation reload', async () => {
    vi.mocked(chatApi.getDataset).mockResolvedValue({
      id: 'ds-1',
      table_name: 'Orders',
      starter_questions: ['Top products?'],
      semantic_layer: {},
      profiling: {},
      schema_version: 'v1',
      can_view_trace: false,
      can_edit_semantic_layer: false,
      can_chat: true,
      can_manage_access: false,
      can_pin: true,
      dataset_refresh_paused: false,
    } as Awaited<ReturnType<typeof chatApi.getDataset>>)
    let capturedOnEvent: ((e: SSEEvent) => void) | null = null
    vi.mocked(chatApi.postMessage).mockImplementation(
      (_datasetId, _conversationId, _text, onEvent) => {
        capturedOnEvent = onEvent
        return { close: vi.fn() }
      },
    )

    renderChatPage('ds-1', 'conv-route')
    await waitFor(() => screen.getByText('Top products?'))
    await userEvent.type(
      screen.getByRole('textbox', { name: 'Ask a question' }),
      'what is the last 30 day conversion rate?',
    )
    await userEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(capturedOnEvent).not.toBeNull())

    const conversationLoadsBeforeDone = vi.mocked(chatApi.getConversation).mock.calls.length
    act(() => {
      capturedOnEvent!({
        event: 'prose_chunk',
        markdown: 'Conversion was 0.33%.',
      })
      capturedOnEvent!({
        event: 'widget',
        spec: {
          widget: 'single_number',
          version: 1,
          eyebrow: 'Metric',
          label: 'Conversion rate',
          value: '0.33%',
        },
      })
      capturedOnEvent!({
        event: 'done',
        turn_id: 'turn-keep',
        state: 'complete',
        keep_eligible: true,
      })
    })

    const keep = screen.getByRole('button', { name: 'Keep this answer' })
    expect(keep).toBeEnabled()
    expect(keep).not.toHaveAttribute('title')
    expect(vi.mocked(chatApi.getConversation).mock.calls.length).toBe(
      conversationLoadsBeforeDone,
    )
  })

  it('draws a reloaded answer visual once, in the place its text puts it', async () => {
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
      can_pin: true,
      dataset_refresh_paused: false,
    } as Awaited<ReturnType<typeof chatApi.getDataset>>)
    const spec = (label: string) => ({
      widget: 'single_number',
      version: 1,
      eyebrow: 'Revenue',
      label,
      value: '$4.42M',
    })
    vi.mocked(chatApi.getConversation).mockResolvedValue({
      id: 'conv-route',
      title: 'Revenue',
      created_at: '2026-05-12T14:00:00Z',
      soft_deleted_at: null,
      turns: [
        {
          id: 'turn-answer',
          role: 'assistant',
          content: 'Revenue was $4.42M.\n\n[[visual:answer]]\n\nIt grew.\n\n[[visual:trend]]',
          sql_runs: [],
          widget_spec: spec('Answer visual'),
          visuals: [
            { id: 'answer', title: 'Revenue', query_id: 'q1', widget_spec: spec('Answer visual') },
            { id: 'trend', title: 'Trend', query_id: 'q2', widget_spec: spec('Trend visual') },
          ],
          thinking_trace: [],
          follow_ups: [],
          state: 'complete',
        },
      ],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>)

    renderChatPage('ds-1', 'conv-route')

    const thread = await screen.findByTestId('chat-thread')
    await within(thread).findByText('Answer visual')
    expect(within(thread).getAllByText('Answer visual')).toHaveLength(1)
    const text = within(thread).getByText('It grew.')
    const answer = within(thread).getByText('Answer visual')
    const trend = within(thread).getByText('Trend visual')
    expect(answer.compareDocumentPosition(text) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(text.compareDocumentPosition(trend) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('draws a streamed visual by its id, in place', async () => {
    vi.mocked(chatApi.getDataset).mockResolvedValue({
      id: 'ds-1',
      table_name: 'Orders',
      starter_questions: ['Top products?'],
      semantic_layer: {},
      profiling: {},
      schema_version: 'v1',
      can_view_trace: false,
      can_edit_semantic_layer: false,
      can_chat: true,
      can_manage_access: false,
      can_pin: true,
      dataset_refresh_paused: false,
    } as Awaited<ReturnType<typeof chatApi.getDataset>>)
    let capturedOnEvent: ((e: SSEEvent) => void) | null = null
    vi.mocked(chatApi.postMessage).mockImplementation(
      (_datasetId, _conversationId, _text, onEvent) => {
        capturedOnEvent = onEvent
        return { close: vi.fn() }
      },
    )

    renderChatPage('ds-1', 'conv-route')
    await waitFor(() => screen.getByText('Top products?'))
    await userEvent.type(
      screen.getByRole('textbox', { name: 'Ask a question' }),
      'what is the last 30 day conversion rate?',
    )
    await userEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(capturedOnEvent).not.toBeNull())

    act(() => {
      capturedOnEvent!({
        event: 'prose_chunk',
        markdown: 'Conversion was 0.33%.\n\n[[visual:answer]]\n\nIt was flat.',
      })
      capturedOnEvent!({
        event: 'widget',
        visual_id: 'answer',
        spec: {
          widget: 'single_number',
          version: 1,
          eyebrow: 'Metric',
          label: 'Conversion rate',
          value: '0.33%',
        },
      })
    })

    const finding = screen.getByText('Conversion was 0.33%.')
    const visual = screen.getByText('Conversion rate')
    const rest = screen.getByText('It was flat.')
    expect(finding.compareDocumentPosition(visual) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(visual.compareDocumentPosition(rest) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.queryByText(/\[\[visual:/)).not.toBeInTheDocument()
  })

  it('leaves Keep off when done says the save would not succeed', async () => {
    vi.mocked(chatApi.getDataset).mockResolvedValue({
      id: 'ds-1',
      table_name: 'Orders',
      starter_questions: ['Top products?'],
      semantic_layer: {},
      profiling: {},
      schema_version: 'v1',
      can_view_trace: false,
      can_edit_semantic_layer: false,
      can_chat: true,
      can_manage_access: false,
      can_pin: true,
      dataset_refresh_paused: false,
    } as Awaited<ReturnType<typeof chatApi.getDataset>>)
    let capturedOnEvent: ((e: SSEEvent) => void) | null = null
    vi.mocked(chatApi.postMessage).mockImplementation(
      (_datasetId, _conversationId, _text, onEvent) => {
        capturedOnEvent = onEvent
        return { close: vi.fn() }
      },
    )

    renderChatPage('ds-1', 'conv-route')
    await waitFor(() => screen.getByText('Top products?'))
    await userEvent.type(
      screen.getByRole('textbox', { name: 'Ask a question' }),
      'what is the latest conversion rate?',
    )
    await userEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(capturedOnEvent).not.toBeNull())

    act(() => {
      capturedOnEvent!({
        event: 'prose_chunk',
        markdown: 'Conversion was 0.36%.',
      })
      capturedOnEvent!({
        event: 'done',
        turn_id: 'turn-keep',
        state: 'complete',
        keep_eligible: false,
        keep_ineligible_reason:
          "Keeping this would rebuild a different numeric claim than the answer on screen.",
      })
    })

    const keep = screen.getByRole('button', { name: 'Keep this answer' })
    expect(keep).toBeDisabled()
    expect(keep).toHaveAttribute(
      'title',
      "Keeping this would rebuild a different numeric claim than the answer on screen.",
    )
  })

  it('applies Keep eligibility from GET when done omitted it', async () => {
    vi.mocked(chatApi.getDataset).mockResolvedValue({
      id: 'ds-1',
      table_name: 'Orders',
      starter_questions: ['Top products?'],
      semantic_layer: {},
      profiling: {},
      schema_version: 'v1',
      can_view_trace: false,
      can_edit_semantic_layer: false,
      can_chat: true,
      can_manage_access: false,
      can_pin: true,
      dataset_refresh_paused: false,
    } as Awaited<ReturnType<typeof chatApi.getDataset>>)
    let includeKeep = false
    vi.mocked(chatApi.getConversation).mockImplementation(async () => ({
      id: 'conv-route',
      title: 'Revenue',
      created_at: '2026-05-12T14:00:00Z',
      soft_deleted_at: null,
      turns: includeKeep
        ? [
            {
              id: 'turn-keep',
              role: 'assistant' as const,
              content: 'Conversion was 0.33%.',
              sql_runs: [],
              widget_spec: {
                widget: 'single_number',
                version: 1,
                value: '0.33%',
              },
              thinking_trace: [],
              follow_ups: [],
              state: 'complete' as const,
              keep_eligible: true,
            },
          ]
        : [],
    }))
    let capturedOnEvent: ((e: SSEEvent) => void) | null = null
    vi.mocked(chatApi.postMessage).mockImplementation(
      (_datasetId, _conversationId, _text, onEvent) => {
        capturedOnEvent = onEvent
        return { close: vi.fn() }
      },
    )

    renderChatPage('ds-1', 'conv-route')
    await waitFor(() => screen.getByText('Top products?'))
    await userEvent.type(
      screen.getByRole('textbox', { name: 'Ask a question' }),
      'what is the last 30 day conversion rate?',
    )
    await userEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(capturedOnEvent).not.toBeNull())

    includeKeep = true
    act(() => {
      capturedOnEvent!({
        event: 'prose_chunk',
        markdown: 'Conversion was 0.33%.',
      })
      capturedOnEvent!({
        event: 'done',
        turn_id: 'turn-keep',
        state: 'complete',
      })
    })

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Keep this answer' })).toBeEnabled()
    })
  })

  it('loads routed conversation history into the message renderer', async () => {
    vi.mocked(chatApi.getConversation).mockResolvedValue({
      id: 'conv-route',
      title: 'Revenue by week',
      created_at: '2026-05-12T14:00:00Z',
      soft_deleted_at: null,
      turns: [
        {
          id: 'turn-1',
          role: 'user',
          content: 'How did revenue trend last month?',
          sql_runs: [],
          widget_spec: null,
          thinking_trace: [],
          follow_ups: [],
          state: 'complete',
        },
        {
          id: 'turn-2',
          role: 'assistant',
          content: 'Revenue accelerated in the final week.',
          sql_runs: [],
          widget_spec: null,
          thinking_trace: [],
          follow_ups: [
            {
              label: 'Break that down by region',
              prefill: 'Break revenue down by region.',
            },
          ],
          state: 'complete',
        },
      ],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>)

    renderChatPage('ds-1', 'conv-route')

    const thread = await screen.findByTestId('chat-thread')
    expect(within(thread).getByText('How did revenue trend last month?')).toBeInTheDocument()
    expect(within(thread).getByText('Revenue accelerated in the final week.')).toBeInTheDocument()
    expect(
      within(thread).getByRole('button', { name: 'Break that down by region' }),
    ).toBeInTheDocument()
    expect(screen.getByText('Schema v1')).toBeInTheDocument()
  })

  it('hydrates complete and per-visual Keep state independently from persisted turn fields', async () => {
    vi.mocked(chatApi.getDataset).mockResolvedValue({
      id: 'ds-1', table_name: 'Orders', starter_questions: [], semantic_layer: {}, profiling: {},
      schema_version: 'v1', can_view_trace: false, can_edit_semantic_layer: false,
      can_chat: true, can_manage_access: false, can_pin: true, dataset_refresh_paused: false,
    } as Awaited<ReturnType<typeof chatApi.getDataset>>)
    const widget = (label: string) => ({
      widget: 'single_number', version: 1, eyebrow: 'Revenue', label, value: '$100',
    })
    vi.mocked(chatApi.getConversation).mockResolvedValue({
      id: 'conv-route', title: 'Revenue', created_at: '2026-05-12T14:00:00Z', soft_deleted_at: null,
      turns: [{
        id: 'turn-kept', role: 'assistant',
        content: '[[visual:answer]]\n\n[[visual:regions]]', sql_runs: [],
        widget_spec: widget('Revenue'),
        visuals: [
          { id: 'answer', title: 'Revenue', query_id: 'q1', widget_spec: widget('Revenue') },
          { id: 'regions', title: 'Revenue by region', query_id: 'q2', widget_spec: widget('By region') },
        ],
        thinking_trace: [], follow_ups: [], state: 'complete', keep_eligible: true,
        visual_keep: {
          answer: { eligible: true, reason: null },
          regions: { eligible: true, reason: null },
        },
        kept_answer_id: null,
        kept_visual_ids: ['answer'],
      }],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>)

    renderChatPage('ds-1', 'conv-route')
    expect(await screen.findByRole('button', { name: 'Keep answer · 2 visuals' })).toBeEnabled()
    await userEvent.click(screen.getByRole('button', { name: 'Actions for Revenue' }))
    expect(await screen.findByRole('menuitem', { name: 'Kept' })).toHaveAttribute('data-disabled')
    await userEvent.keyboard('{Escape}')
    await userEvent.click(screen.getByRole('button', { name: 'Actions for Revenue by region' }))
    expect(await screen.findByRole('menuitem', { name: 'Keep this visual' })).toBeEnabled()
  })

  it('hydrates a saved-answer group id and links its notice with the group id', async () => {
    vi.mocked(chatApi.getDataset).mockResolvedValue({
      id: 'ds-1', table_name: 'Orders', starter_questions: [], semantic_layer: {}, profiling: {},
      schema_version: 'v1', can_view_trace: false, can_edit_semantic_layer: false,
      can_chat: true, can_manage_access: false, can_pin: true, dataset_refresh_paused: false,
    } as Awaited<ReturnType<typeof chatApi.getDataset>>)
    const widget = { widget: 'single_number', version: 1, eyebrow: 'Revenue', label: 'Revenue', value: '$100' }
    vi.mocked(chatApi.getConversation).mockResolvedValue({
      id: 'conv-route', title: 'Revenue', created_at: '2026-05-12T14:00:00Z', soft_deleted_at: null,
      turns: [{
        id: 'turn-group', role: 'assistant', content: '[[visual:answer]]\n\n[[visual:regions]]',
        sql_runs: [], widget_spec: widget,
        visuals: [
          { id: 'answer', title: 'Revenue', query_id: 'q1', widget_spec: widget },
          { id: 'regions', title: 'By region', query_id: 'q2', widget_spec: { ...widget, label: 'By region' } },
        ],
        thinking_trace: [], follow_ups: [], state: 'complete', keep_eligible: true,
        visual_keep: {
          answer: { eligible: true, reason: null },
          regions: { eligible: true, reason: null },
        },
        kept_answer_id: 'group-1', kept_visual_ids: [],
      }],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>)

    renderChatPage('ds-1', 'conv-route')
    expect(await screen.findByRole('button', { name: 'Kept' })).toBeDisabled()
    expect(screen.getByRole('status')).toHaveTextContent('Answer kept · 2 visuals')
    expect(screen.getByRole('link', { name: 'Kept Answers' })).toHaveAttribute(
      'href', '/datasets/ds-1/kept-answers?answer=group-1',
    )
  })

  it('hydrates a persisted streaming turn as pending and replaces it when polling sees terminal state', async () => {
    const pendingConversation = {
      id: 'conv-route',
      title: 'Revenue by week',
      created_at: '2026-05-12T14:00:00Z',
      soft_deleted_at: null,
      turns: [
        {
          id: 'turn-user', role: 'user', content: 'How did revenue trend?',
          created_at: new Date().toISOString(),
          sql_runs: [], widget_spec: null, thinking_trace: [], follow_ups: [], state: 'complete',
        },
        {
          id: 'turn-answer', role: 'assistant', content: 'Checking the data…',
          created_at: new Date().toISOString(),
          sql_runs: [], widget_spec: null, thinking_trace: [], follow_ups: [], state: 'streaming',
        },
      ],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>
    const completeConversation = {
      ...pendingConversation,
      turns: pendingConversation.turns.map((turn) =>
        turn.role === 'assistant'
          ? { ...turn, content: 'Revenue rose through the month.', state: 'complete' as const, operation_ids: ['operation-1'] }
          : turn,
      ),
    }
    let resolveStatus!: (value: typeof completeConversation) => void
    const statusRequest = new Promise<typeof completeConversation>((resolve) => {
      resolveStatus = resolve
    })
    const onTurnComplete = vi.fn()
    vi.mocked(chatApi.getConversation)
      .mockResolvedValueOnce(pendingConversation)
      .mockReturnValueOnce(statusRequest)

    renderChatPage('ds-1', 'conv-route', onTurnComplete)

    expect(await screen.findByTestId('pending-answer-status')).toHaveTextContent(
      'Checking whether this Answer finished',
    )
    expect(screen.getByRole('button', { name: /send/i })).toBeDisabled()
    await act(async () => resolveStatus(completeConversation))

    expect(await screen.findByText('Revenue rose through the month.')).toBeInTheDocument()
    expect(screen.queryByTestId('pending-answer-status')).not.toBeInTheDocument()
    expect(onTurnComplete).toHaveBeenCalledTimes(1)
  })

  it('hydrates the stored Answer when a replayed done event has no streamed content', async () => {
    let onEvent: ((event: SSEEvent) => void) | undefined
    vi.mocked(chatApi.postMessage).mockImplementation(
      (_datasetId, _conversationId, _text, handler) => {
        onEvent = handler
        return { close: vi.fn() }
      },
    )
    const widget = {
      widget: 'single_number',
      version: 1,
      eyebrow: 'Metric',
      label: 'Revenue',
      value: '123',
    }
    vi.mocked(chatApi.getConversation)
      .mockResolvedValueOnce({
        id: 'conv-route', title: 'Revenue', created_at: '2026-05-12T14:00:00Z',
        soft_deleted_at: null, turns: [],
      } as Awaited<ReturnType<typeof chatApi.getConversation>>)
      .mockResolvedValueOnce({
        id: 'conv-route', title: 'Revenue', created_at: '2026-05-12T14:00:00Z',
        soft_deleted_at: null,
        turns: [{
          id: 'turn-replayed', role: 'assistant', content: 'Recovered full answer.',
          created_at: new Date().toISOString(),
          sql_runs: [{
            query_id: 'query-replayed', sql: 'SELECT 123 AS revenue', purpose: 'Answer',
            row_count: 1, duration_ms: 4, result_sample: [{ revenue: 123 }], designated: true,
          }],
          widget_spec: widget,
          visuals: [{ id: 'answer', sql: 'SELECT 123 AS revenue', query_id: 'query-replayed', widget_spec: widget }],
          thinking_trace: [], follow_ups: [], state: 'complete', operation_ids: ['operation-replayed'],
        }],
      } as Awaited<ReturnType<typeof chatApi.getConversation>>)

    renderChatPage('ds-1', 'conv-route')
    await screen.findByText('Top products?')
    await userEvent.type(screen.getByRole('textbox', { name: 'Ask a question' }), 'show revenue')
    await userEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(onEvent).toBeDefined())

    act(() => onEvent?.({ event: 'done', turn_id: 'turn-replayed', state: 'complete', operation_ids: ['operation-replayed'] }))

    expect(await screen.findByText('Recovered full answer.')).toBeInTheDocument()
    expect(await screen.findByText('Revenue')).toBeInTheDocument()
    expect(screen.getByText('SELECT 123 AS revenue')).toBeInTheDocument()
  })

  it('offers a manual status reload after the bounded pending window', async () => {
    const pendingConversation = {
      id: 'conv-route',
      title: 'Revenue by week',
      created_at: '2026-05-12T14:00:00Z',
      soft_deleted_at: null,
      turns: [
        {
          id: 'turn-user', role: 'user', content: 'How did revenue trend?',
          sql_runs: [], widget_spec: null, thinking_trace: [], follow_ups: [], state: 'complete',
        },
        {
          id: 'turn-answer', role: 'assistant', content: null,
          created_at: '2000-01-01T00:00:00Z',
          sql_runs: [], widget_spec: null, thinking_trace: [], follow_ups: [], state: 'streaming',
        },
      ],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>
    const completeConversation = {
      ...pendingConversation,
      turns: pendingConversation.turns.map((turn) =>
        turn.role === 'assistant'
          ? { ...turn, content: 'Revenue rose through the month.', state: 'complete' as const }
          : turn,
      ),
    }
    vi.mocked(chatApi.getConversation)
      .mockResolvedValueOnce(pendingConversation)
      .mockResolvedValueOnce(pendingConversation)
      .mockResolvedValueOnce(completeConversation)

    renderChatPage('ds-1', 'conv-route')

    expect(await screen.findByTestId('pending-answer-status')).toHaveTextContent(
      'This Answer is taking longer than expected. Its status is still unknown.',
    )
    fireEvent.click(screen.getByRole('button', { name: 'Reload status' }))
    await waitFor(() => expect(chatApi.getConversation).toHaveBeenCalledTimes(3))
    expect(await screen.findByText('Revenue rose through the month.')).toBeInTheDocument()
  })

  it('shows an explicit retry choice for a historical trailing user turn without autosending it', async () => {
    vi.mocked(chatApi.getConversation).mockResolvedValue({
      id: 'conv-route',
      title: 'Interrupted question',
      created_at: '2026-05-12T14:00:00Z',
      soft_deleted_at: null,
      turns: [
        {
          id: 'turn-user', role: 'user', content: 'Show revenue by region.',
          sql_runs: [], widget_spec: null, thinking_trace: [], follow_ups: [], state: 'complete',
        },
      ],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>)

    renderChatPage('ds-1', 'conv-route')

    expect(await screen.findByTestId('interrupted-question-recovery')).toHaveTextContent(
      'This question has no saved Answer.',
    )
    expect(chatApi.postMessage).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Use this question again' }))
    expect(await screen.findByRole('textbox', { name: 'Ask a question' })).toHaveValue(
      'Show revenue by region.',
    )
    expect(chatApi.postMessage).not.toHaveBeenCalled()
  })

  it('keeps a recent trailing user turn pending until its persisted assistant row appears', async () => {
    const createdAt = new Date().toISOString()
    const trailingUser = {
      id: 'conv-route',
      title: 'Revenue by week',
      created_at: createdAt,
      soft_deleted_at: null,
      turns: [
        {
          id: 'turn-user', role: 'user', content: 'How did revenue trend?', created_at: createdAt,
          sql_runs: [], widget_spec: null, thinking_trace: [], follow_ups: [], state: 'complete',
        },
      ],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>
    const persistedPending = {
      ...trailingUser,
      turns: [
        ...trailingUser.turns,
        {
          id: 'turn-answer', role: 'assistant', content: 'Checking the data…', created_at: createdAt,
          sql_runs: [], widget_spec: null, thinking_trace: [], follow_ups: [], state: 'streaming',
        },
      ],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>
    const completed = {
      ...persistedPending,
      turns: persistedPending.turns.map((turn) =>
        turn.role === 'assistant'
          ? { ...turn, content: 'Revenue rose through the month.', state: 'complete' as const }
          : turn,
      ),
    }
    vi.mocked(chatApi.getConversation)
      .mockResolvedValueOnce(trailingUser)
      .mockResolvedValueOnce(persistedPending)
      .mockResolvedValueOnce(completed)

    renderChatPage('ds-1', 'conv-route')

    expect(await screen.findByTestId('pending-answer-status')).toHaveTextContent(
      'Checking whether this Answer finished',
    )
    expect(screen.queryByTestId('interrupted-question-recovery')).not.toBeInTheDocument()
    expect(await screen.findByText('Revenue rose through the month.')).toBeInTheDocument()
  })

  it('offers explicit reuse after status reload confirms an old trailing question has no Answer', async () => {
    const createdAt = new Date(Date.now() - 179_500).toISOString()
    vi.mocked(chatApi.getConversation).mockResolvedValue({
      id: 'conv-route',
      title: 'Interrupted question',
      created_at: createdAt,
      soft_deleted_at: null,
      turns: [
        {
          id: 'turn-user', role: 'user', content: 'Show revenue by region.', created_at: createdAt,
          sql_runs: [], widget_spec: null, thinking_trace: [], follow_ups: [], state: 'complete',
        },
      ],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>)

    renderChatPage('ds-1', 'conv-route')

    expect(await screen.findByTestId('pending-answer-status')).toHaveTextContent(
      'Checking whether this Answer finished',
    )
    await waitFor(() =>
      expect(screen.getByTestId('pending-answer-status')).toHaveTextContent(
        'This Answer is taking longer than expected. Its status is still unknown.',
      ),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Reload status' }))
    expect(await screen.findByTestId('interrupted-question-recovery')).toHaveTextContent(
      'This question has no saved Answer.',
    )
    expect(chatApi.postMessage).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Use this question again' }))
    expect(await screen.findByRole('textbox', { name: 'Ask a question' })).toHaveValue(
      'Show revenue by region.',
    )
  })

  it('does not let an older completed Answer satisfy a newly pending question', async () => {
    let onDisconnect: (() => void) | undefined
    vi.mocked(chatApi.postMessage).mockImplementation(
      (_datasetId, _conversationId, _text, _onEvent, onTransportError) => {
        onDisconnect = onTransportError
        return { close: vi.fn() }
      },
    )
    vi.mocked(chatApi.getConversation).mockResolvedValue({
      id: 'conv-1',
      title: 'Prior answer',
      created_at: '2026-05-12T14:00:00Z',
      soft_deleted_at: null,
      turns: [
        {
          id: 'turn-old-user', role: 'user', content: 'inspect current revenue',
          created_at: new Date().toISOString(), sql_runs: [], widget_spec: null,
          thinking_trace: [], follow_ups: [], state: 'complete',
        },
        {
          id: 'turn-old-answer', role: 'assistant', content: 'Sales were $10 million.',
          created_at: new Date().toISOString(), sql_runs: [], widget_spec: null,
          thinking_trace: [], follow_ups: [], state: 'complete',
        },
      ],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>)

    const onTurnComplete = vi.fn()
    renderChatPage('ds-1', 'conv-1', onTurnComplete)
    await screen.findByText('Sales were $10 million.')
    await userEvent.type(screen.getByRole('textbox', { name: 'Ask a question' }), 'inspect current revenue')
    await userEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(onDisconnect).toBeDefined())
    act(() => onDisconnect!())

    expect(await screen.findByTestId('pending-answer-status')).toHaveTextContent(
      'Checking whether this Answer finished',
    )
    expect(within(screen.getByTestId('chat-thread')).getAllByText('inspect current revenue')).toHaveLength(2)
    expect(screen.getByText('Sales were $10 million.')).toBeInTheDocument()
    expect(onTurnComplete).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: /send/i })).toBeDisabled()
  })

  it('reconstructs persisted trace and multi-query order from explicit timeline metadata', async () => {
    vi.mocked(chatApi.getConversation).mockResolvedValue({
      id: 'conv-route',
      title: 'Multi-query analysis',
      created_at: '2026-05-12T14:00:00Z',
      soft_deleted_at: null,
      turns: [
        {
          id: 'turn-user',
          role: 'user',
          content: 'Compare the regional trend.',
          sql_runs: [],
          widget_spec: null,
          thinking_trace: [],
          follow_ups: [],
          state: 'complete',
        },
        {
          id: 'turn-assistant',
          role: 'assistant',
          content: 'North leads the trend.',
          thinking_trace: [
            { text: 'Trace one.', timeline_seq: 0 },
            { text: 'Trace two.', timeline_seq: 3 },
          ],
          sql_runs: [
            {
              query_id: 'q1',
              sql: 'SELECT 1',
              purpose: 'First query',
              timeline_seq: 1,
              trace_timeline_seq: 0,
            },
            {
              query_id: 'q2',
              sql: 'SELECT 2',
              purpose: 'Second query',
              timeline_seq: 2,
              trace_timeline_seq: 0,
            },
            {
              query_id: 'q3',
              sql: 'SELECT 3',
              purpose: 'Third query',
              timeline_seq: 4,
              trace_timeline_seq: 3,
            },
          ],
          widget_spec: null,
          follow_ups: [],
          state: 'complete',
        },
      ],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>)

    renderChatPage('ds-1', 'conv-route')
    await screen.findByText('North leads the trend.')
    await userEvent.click(screen.getByTestId('agent-timeline-summary'))

    const firstNarration = screen.getByTestId(
      'agent-timeline-step-turn-assistant-narration-0',
    )
    const secondNarration = screen.getByTestId(
      'agent-timeline-step-turn-assistant-narration-3',
    )
    const additionalQuery = screen.getByTestId(
      'agent-timeline-step-turn-assistant-query-work-2',
    )
    expect(within(firstNarration).getByText('Trace one.')).toBeInTheDocument()
    expect(within(secondNarration).getByText('Trace two.')).toBeInTheDocument()
    expect(within(firstNarration).getByRole('button', { name: /show query/i }))
      .toBeInTheDocument()
    expect(additionalQuery).toHaveTextContent('Second query')
    expect(within(secondNarration).getByRole('button', { name: /show query/i }))
      .toBeInTheDocument()
    expect(
      firstNarration.compareDocumentPosition(additionalQuery) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
    expect(
      additionalQuery.compareDocumentPosition(secondNarration) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
    expect(screen.getAllByRole('button', { name: /show query/i })).toHaveLength(3)
  })

  it('keeps tool-only and legacy persisted queries standalone', async () => {
    vi.mocked(chatApi.getConversation).mockResolvedValue({
      id: 'conv-route',
      title: 'Mixed timeline analysis',
      created_at: '2026-05-12T14:00:00Z',
      soft_deleted_at: null,
      turns: [
        {
          id: 'turn-assistant',
          role: 'assistant',
          content: 'Analysis complete.',
          thinking_trace: [
            { text: 'Sequenced trace.', timeline_seq: 1 },
            { text: 'Legacy trace.' },
          ],
          sql_runs: [
            {
              query_id: 'tool-query',
              sql: 'SELECT current_date',
              purpose: 'Tool-only query',
              timeline_seq: 0,
              trace_timeline_seq: null,
            },
            {
              query_id: 'attached-query',
              sql: 'SELECT region FROM orders',
              purpose: 'Attached query',
              timeline_seq: 2,
              trace_timeline_seq: 1,
            },
            {
              query_id: 'legacy-query',
              sql: 'SELECT legacy_value',
              purpose: 'Legacy query',
              trace_timeline_seq: 1,
            },
          ],
          widget_spec: null,
          follow_ups: [],
          state: 'complete',
        },
      ],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>)

    renderChatPage('ds-1', 'conv-route')
    await screen.findByText('Analysis complete.')
    await userEvent.click(screen.getByTestId('agent-timeline-summary'))

    const toolStep = screen.getByTestId(
      'agent-timeline-step-turn-assistant-query-work-0',
    )
    const sequencedTrace = screen.getByTestId(
      'agent-timeline-step-turn-assistant-narration-1',
    )
    const legacyTrace = screen.getByTestId(
      'agent-timeline-step-turn-assistant-legacy-narration-1',
    )
    const legacyQuery = screen.getByTestId(
      'agent-timeline-step-turn-assistant-legacy-query-work-2',
    )

    expect(toolStep).toHaveTextContent('Tool-only query')
    expect(within(sequencedTrace).getByRole('button', { name: /show query/i }))
      .toBeInTheDocument()
    expect(within(legacyTrace).queryByRole('button', { name: /show query/i }))
      .not.toBeInTheDocument()
    expect(legacyQuery).toHaveTextContent('Legacy query')
  })

  it('keeps a loaded conversation in the canonical workspace without a legacy creation action', async () => {
    vi.mocked(chatApi.getConversation).mockResolvedValue({
      id: 'conv-route',
      title: 'Revenue by week',
      created_at: '2026-05-12T14:00:00Z',
      soft_deleted_at: null,
      turns: [
        {
          id: 'turn-1',
          role: 'user',
          content: 'How did revenue trend last month?',
          sql_runs: [],
          widget_spec: null,
          thinking_trace: [],
          follow_ups: [],
          state: 'complete',
        },
        {
          id: 'turn-2',
          role: 'assistant',
          content: 'Revenue accelerated in the final week.',
          sql_runs: [],
          widget_spec: null,
          thinking_trace: [],
          follow_ups: [],
          state: 'complete',
        },
      ],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>)

    renderChatPage('ds-1', 'conv-route')

    await screen.findByText('Revenue accelerated in the final week.')
    expect(screen.queryByRole('button', { name: 'Save as dashboard' })).not.toBeInTheDocument()
  })

  it('renders streamed SQL metadata and result samples', async () => {
    let capturedOnEvent: ((e: SSEEvent) => void) | null = null
    vi.mocked(chatApi.postMessage).mockImplementation(
      (_datasetId, _conversationId, _text, onEvent) => {
        capturedOnEvent = onEvent
        return { close: vi.fn() }
      },
    )

    renderChatPage()
    await waitFor(() => screen.getByText('Top products?'))

    await userEvent.type(screen.getByRole('textbox', { name: 'Ask a question' }), 'show revenue')
    await userEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(capturedOnEvent).not.toBeNull())

    act(() => {
      capturedOnEvent!({
        event: 'query_started',
        query_id: 'query-1',
        sql: 'SELECT revenue FROM daily_revenue',
        purpose: 'inspect revenue',
      })
      capturedOnEvent!({
        event: 'query_completed',
        query_id: 'query-1',
        row_count: 1,
        duration_ms: 12,
        result_sample: [{ revenue: 123 }],
      })
    })

    await userEvent.click(screen.getByRole('button', { name: /show query/i }))

    expect(screen.getByText('SELECT revenue FROM daily_revenue')).toBeInTheDocument()
    expect(screen.getByText('123')).toBeInTheDocument()
  })

  it('keeps a disconnected turn pending and checks its persisted state', async () => {
    let capturedOnEvent: ((event: SSEEvent) => void) | null = null
    let capturedOnDisconnect: (() => void) | undefined
    const close = vi.fn()
    vi.mocked(chatApi.postMessage).mockImplementation(
      (_datasetId, _conversationId, _text, onEvent, onTransportError) => {
        capturedOnEvent = onEvent
        capturedOnDisconnect = onTransportError
        return { close }
      },
    )

    renderChatPage()
    await screen.findByText('Top products?')
    await userEvent.type(screen.getByRole('textbox', { name: 'Ask a question' }), 'inspect revenue')
    await userEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(capturedOnDisconnect).toBeDefined())

    act(() => {
      capturedOnEvent!({ event: 'thinking_trace_entry', text: 'Checking revenue.' })
      capturedOnEvent!({
        event: 'query_started',
        query_id: 'q-disconnected',
        sql: 'SELECT revenue FROM orders',
        purpose: 'inspect revenue',
      })
      capturedOnDisconnect!()
    })

    expect(await screen.findByTestId('pending-answer-status')).toHaveTextContent(
      'Checking whether this Answer finished',
    )
    expect(screen.getByRole('button', { name: /send/i })).toBeDisabled()
    expect(screen.queryByTestId('incomplete-pill')).not.toBeInTheDocument()
    expect(chatApi.getConversation).toHaveBeenCalledWith('conv-1')
  })

  it('labels closing the live stream as continuing in the background', async () => {
    const close = vi.fn()
    vi.mocked(chatApi.postMessage).mockReturnValue({ close })
    renderChatPage()
    await screen.findByText('Top products?')
    await userEvent.type(screen.getByRole('textbox', { name: 'Ask a question' }), 'inspect revenue')
    await userEvent.click(screen.getByRole('button', { name: /send/i }))

    const continueButton = await screen.findByRole('button', { name: 'Continue in background' })
    await userEvent.click(continueButton)

    expect(close).toHaveBeenCalledOnce()
    expect(await screen.findByTestId('pending-answer-status')).toHaveTextContent(
      'Checking whether this Answer finished',
    )
    expect(screen.queryByTestId('incomplete-pill')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /send/i })).toBeDisabled()
  })

  // UX-016 follow-on defect (P2): the SSE registry (frontend/src/lib/sseClient.ts)
  // only removes an entry on `.close()`. Unlike the `done`/`error` handlers a
  // few lines up, the transport-error path used to update UI state and stop,
  // never closing the client — leaking one registry entry per failed message
  // for the tab's lifetime, so a later session-recovery abort would try to
  // abort long-dead clients forever.
  it('closes the SSE client on a transport error so it does not leak in the registry', async () => {
    let capturedOnDisconnect: (() => void) | undefined
    const close = vi.fn()
    vi.mocked(chatApi.postMessage).mockImplementation(
      (_datasetId, _conversationId, _text, _onEvent, onTransportError) => {
        capturedOnDisconnect = onTransportError
        return { close }
      },
    )

    renderChatPage()
    await screen.findByText('Top products?')
    await userEvent.type(screen.getByRole('textbox', { name: 'Ask a question' }), 'inspect revenue')
    await userEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(capturedOnDisconnect).toBeDefined())

    expect(close).not.toHaveBeenCalled()

    act(() => {
      capturedOnDisconnect!()
    })

    expect(close).toHaveBeenCalledTimes(1)
  })

  it('shows HTTP setup rejection and releases the pending state instead of offering socket retry', async () => {
    let rejectHttp: ((status: number, detail: string | null) => void) | undefined
    vi.mocked(chatApi.postMessage).mockImplementation((_ds, _conversation, _text, _event, _transport, _selected, _add, _id, onHttpError) => {
      rejectHttp = onHttpError
      return { close: vi.fn() }
    })
    renderChatPage()
    const input = await screen.findByPlaceholderText('Ask anything about your data…')
    await userEvent.type(input, 'Show revenue')
    await userEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(rejectHttp).toBeTypeOf('function'))
    act(() => rejectHttp?.(409, 'Reopen this conversation before continuing it.'))
    expect(await screen.findByText('Reopen this conversation before continuing it.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retry exact request' })).not.toBeInTheDocument()
    expect(screen.queryByTestId('pending-answer-status')).not.toBeInTheDocument()
    await userEvent.type(input, 'A new question')
    expect(screen.getByRole('button', { name: /send/i })).not.toBeDisabled()
  })

  it('retries the identical chat submission without appending another UI turn', async () => {
    const transportErrors: Array<(() => void) | undefined> = []
    vi.mocked(chatApi.postMessage).mockImplementation(
      (_datasetId, _conversationId, _text, _onEvent, onTransportError) => {
        transportErrors.push(onTransportError)
        return { close: vi.fn() }
      },
    )
    vi.mocked(chatApi.getConversation).mockResolvedValue({
      id: 'conv-route', title: 'Revenue', created_at: '2026-05-12T14:00:00Z',
      soft_deleted_at: null,
      turns: [{
        id: 'turn-source', role: 'assistant', content: 'There were 42 orders.',
        sql_runs: [], widget_spec: null, visuals: null, thinking_trace: [],
        follow_ups: [], state: 'complete', keep_eligible: true,
      }],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>)

    renderChatPage('ds-1', 'conv-route')
    await screen.findByText('There were 42 orders.')
    await userEvent.click(
      screen.getByRole('button', { name: 'Add this answer to the report' }),
    )
    await waitFor(() => expect(chatApi.postMessage).toHaveBeenCalledTimes(1))
    const original = vi.mocked(chatApi.postMessage).mock.calls[0]

    act(() => transportErrors[0]?.())
    await userEvent.click(
      await screen.findByRole('button', { name: 'Retry exact request' }),
    )

    await waitFor(() => expect(chatApi.postMessage).toHaveBeenCalledTimes(2))
    const retried = vi.mocked(chatApi.postMessage).mock.calls[1]
    expect(retried.slice(0, 3)).toEqual(original.slice(0, 3))
    expect(retried[5]).toEqual(original[5])
    expect(retried[6]).toEqual(original[6])
    expect(retried[7]).toBe(original[7])
    expect(retried[6]).toEqual({ turn_id: 'turn-source' })
    expect(screen.getAllByTestId('user-bubble')).toHaveLength(1)
    expect(screen.getByTestId('user-bubble')).toHaveTextContent(
      'Add this answer to the report',
    )
  })

  it('notifies the conversation workspace when a streamed turn completes', async () => {
    let capturedOnEvent: ((e: SSEEvent) => void) | null = null
    const onTurnComplete = vi.fn()
    vi.mocked(chatApi.postMessage).mockImplementation(
      (_datasetId, _conversationId, _text, onEvent) => {
        capturedOnEvent = onEvent
        return { close: vi.fn() }
      },
    )

    renderChatPage('ds-1', 'conv-route', onTurnComplete)
    await screen.findByText('Top products?')
    await userEvent.type(screen.getByRole('textbox', { name: 'Ask a question' }), 'rename a view')
    await userEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(capturedOnEvent).not.toBeNull())

    act(() => {
      capturedOnEvent!({ event: 'done', turn_id: 'turn-1', state: 'complete' })
    })

    expect(onTurnComplete).toHaveBeenCalledTimes(1)
  })

  it('renders an inline error banner on error event (no crash)', async () => {
    let capturedOnEvent: ((e: SSEEvent) => void) | null = null
    vi.mocked(chatApi.postMessage).mockImplementation(
      (_datasetId, _conversationId, _text, onEvent) => {
        capturedOnEvent = onEvent
        return { close: vi.fn() }
      },
    )

    renderChatPage()
    await waitFor(() => screen.getByText('Top products?'))

    await userEvent.type(screen.getByRole('textbox', { name: 'Ask a question' }), 'crash me')
    await userEvent.click(screen.getByRole('button', { name: /send/i }))

    await waitFor(() => expect(capturedOnEvent).not.toBeNull())

    act(() => {
      capturedOnEvent!({
        event: 'error',
        code: 'AGENT_FAILED',
        message: 'Something went wrong.',
        surface: 'inline',
      })
    })

    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('Something went wrong.'),
    )
  })

  it('shows the view trace button only after an admin assistant turn is finalized', async () => {
    let capturedOnEvent: ((e: SSEEvent) => void) | null = null
    vi.mocked(chatApi.getDataset).mockResolvedValue({
      id: 'ds-1',
      table_name: 'Orders',
      starter_questions: ['Top products?'],
      semantic_layer: {},
      profiling: {},
      schema_version: 'v1',
      can_view_trace: true,
      can_edit_semantic_layer: true,
      can_chat: true,
      can_manage_access: false,
      can_pin: true,
      dataset_refresh_paused: false,
    } as Awaited<ReturnType<typeof chatApi.getDataset>>)
    vi.mocked(chatApi.postMessage).mockImplementation(
      (_datasetId, _conversationId, _text, onEvent) => {
        capturedOnEvent = onEvent
        return { close: vi.fn() }
      },
    )

    renderChatPage()
    await waitFor(() => screen.getByText('Top products?'))

    await userEvent.type(screen.getByRole('textbox', { name: 'Ask a question' }), 'show revenue')
    await userEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(capturedOnEvent).not.toBeNull())

    expect(screen.queryByRole('button', { name: /view trace/i })).not.toBeInTheDocument()

    act(() => {
      capturedOnEvent!({
        event: 'prose_chunk',
        markdown: 'Revenue accelerated in the final week.',
      })
      capturedOnEvent!({
        event: 'done',
        turn_id: 'turn-1',
        state: 'complete',
      })
    })

    expect(screen.getByRole('button', { name: /view trace/i })).toBeInTheDocument()
  })

  it('stores streamed follow-ups on the active assistant turn and prefills the composer when selected', async () => {
    let capturedOnEvent: ((e: SSEEvent) => void) | null = null
    vi.mocked(chatApi.postMessage).mockImplementation(
      (_datasetId, _conversationId, _text, onEvent) => {
        capturedOnEvent = onEvent
        return { close: vi.fn() }
      },
    )

    renderChatPage()
    await waitFor(() => screen.getByText('Top products?'))

    const composer = screen.getByRole('textbox', { name: 'Ask a question' })
    await userEvent.type(composer, 'show revenue')
    await userEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(capturedOnEvent).not.toBeNull())

    act(() => {
      capturedOnEvent!({
        event: 'prose_chunk',
        markdown: 'Revenue increased 12%.',
      })
      capturedOnEvent!({
        event: 'follow_ups',
        items: [
          {
            label: 'Break that down by region',
            prefill: 'Break revenue growth down by region.',
          },
        ],
      })
    })

    const chip = screen.getByRole('button', {
      name: 'Break that down by region',
    })
    await userEvent.click(chip)

    expect(composer).toHaveValue('Break revenue growth down by region.')
    expect(composer).toHaveFocus()
    expect(chatApi.postMessage).toHaveBeenCalledTimes(1)
  })

  it('marks only the turn linked to an undone canvas operation', async () => {
    let capturedOnEvent: ((e: SSEEvent) => void) | null = null
    vi.mocked(chatApi.postMessage).mockImplementation(
      (_datasetId, _conversationId, _text, onEvent) => {
        capturedOnEvent = onEvent
        return { close: vi.fn() }
      },
    )

    renderChatPage('ds-1', undefined, undefined, new Set(['operation-1']))
    await waitFor(() => screen.getByText('Top products?'))
    await userEvent.type(
      screen.getByRole('textbox', { name: 'Ask a question' }),
      'Rename the report to Revenue snapshot',
    )
    await userEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(capturedOnEvent).not.toBeNull())

    act(() => {
      capturedOnEvent!({
        event: 'prose_chunk',
        markdown: 'Renamed the report to Revenue snapshot.',
      })
      capturedOnEvent!({
        event: 'dashboard_op_applied',
        op: 'report_edited',
        operation_id: 'operation-1',
        undoable: true,
        summary: 'Renamed report to Revenue snapshot.',
      })
      capturedOnEvent!({ event: 'done', turn_id: 'turn-1', state: 'complete' })
    })

    expect(screen.getByText('Renamed the report to Revenue snapshot.')).toBeInTheDocument()
    expect(screen.getByText('Undone')).toBeInTheDocument()
    // `done` fires an un-awaited `loadConversations()` refresh. Let it
    // settle before the test ends, or its resolution lands on the next
    // test's freshly rendered ChatPage instead and that test's own
    // `findByText` starves waiting for content that already rendered.
    await waitFor(() => expect(chatApi.listConversations).toHaveBeenCalled())
  })

  it('hydrates a successful canvas tool receipt from done without an applied event', async () => {
    let capturedOnEvent: ((e: SSEEvent) => void) | null = null
    vi.mocked(chatApi.postMessage).mockImplementation(
      (_datasetId, _conversationId, _text, onEvent) => {
        capturedOnEvent = onEvent
        return { close: vi.fn() }
      },
    )

    renderChatPage('ds-1', undefined, undefined, new Set(['operation-edit']))
    await waitFor(() => screen.getByText('Top products?'))
    await userEvent.type(
      screen.getByRole('textbox', { name: 'Ask a question' }),
      'Rename the report to Revenue snapshot',
    )
    await userEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(capturedOnEvent).not.toBeNull())

    act(() => {
      capturedOnEvent!({
        event: 'prose_chunk',
        markdown: 'Renamed the report to Revenue snapshot.',
      })
      capturedOnEvent!({
        event: 'done',
        turn_id: 'turn-rename',
        state: 'complete',
        operation_ids: ['operation-edit'],
      })
    })

    expect(screen.getByText('Renamed the report to Revenue snapshot.')).toBeInTheDocument()
    expect(screen.getByText('Undone')).toBeInTheDocument()
    await waitFor(() => expect(chatApi.listConversations).toHaveBeenCalled())
  })

  it('marks a rehydrated turn undone from its persisted operation ids after a reload', async () => {
    // A page reload rebuilds `turns` entirely from `getConversation` — none
    // of the in-memory SSE-observed state above survives it. The marker can
    // only survive a reload if the stored turn itself says which operation
    // it applied (`operation_ids`) and the workspace still knows that
    // operation was undone (`undone_operation_ids` on Conversation detail),
    // independently of the canvas's recent operation-history page.
    vi.mocked(chatApi.getConversation).mockResolvedValue({
      id: 'conv-route',
      title: 'Revenue snapshot',
      created_at: '2026-05-12T14:00:00Z',
      soft_deleted_at: null,
      undone_operation_ids: ['operation-1'],
      turns: [
        {
          id: 'turn-user',
          role: 'user',
          content: 'Rename the report to Revenue snapshot',
          sql_runs: [],
          widget_spec: null,
          thinking_trace: [],
          follow_ups: [],
          state: 'complete',
        },
        {
          id: 'turn-rename',
          role: 'assistant',
          content: 'Renamed the report to Revenue snapshot.',
          sql_runs: [],
          widget_spec: null,
          thinking_trace: [],
          follow_ups: [],
          state: 'complete',
          operation_ids: ['operation-1'],
        },
        {
          id: 'turn-undo',
          role: 'assistant',
          content: 'Undid: Renamed the report to Revenue snapshot.',
          sql_runs: [],
          widget_spec: null,
          thinking_trace: [],
          follow_ups: [],
          state: 'complete',
          operation_ids: [],
        },
      ],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>)

    renderChatPage('ds-1', 'conv-route')

    await waitFor(() => {
      expect(
        screen.getByText('Renamed the report to Revenue snapshot.'),
      ).toBeInTheDocument()
      expect(screen.getAllByText('Undone')).toHaveLength(1)
      expect(
        screen.getByText('Undid: Renamed the report to Revenue snapshot.'),
      ).toBeInTheDocument()
    })
  })

  it('leaves a rehydrated turn unmarked when its operation was not undone', async () => {
    vi.mocked(chatApi.getConversation).mockResolvedValue({
      id: 'conv-route',
      title: 'Revenue snapshot',
      created_at: '2026-05-12T14:00:00Z',
      soft_deleted_at: null,
      turns: [
        {
          id: 'turn-rename',
          role: 'assistant',
          content: 'Renamed the report to Revenue snapshot.',
          sql_runs: [],
          widget_spec: null,
          thinking_trace: [],
          follow_ups: [],
          state: 'complete',
          operation_ids: ['operation-1'],
        },
      ],
    } as Awaited<ReturnType<typeof chatApi.getConversation>>)

    renderChatPage('ds-1', 'conv-route')

    await waitFor(() => {
      expect(
        screen.getByText('Renamed the report to Revenue snapshot.'),
      ).toBeInTheDocument()
    })
    expect(screen.queryByText('Undone')).not.toBeInTheDocument()
  })

  it('renders a failed query in the trace and still shows the recovered answer', async () => {
    let capturedOnEvent: ((e: SSEEvent) => void) | null = null
    vi.mocked(chatApi.postMessage).mockImplementation(
      (_datasetId, _conversationId, _text, onEvent) => {
        capturedOnEvent = onEvent
        return { close: vi.fn() }
      },
    )

    renderChatPage()
    await waitFor(() => screen.getByText('Top products?'))

    await userEvent.type(screen.getByRole('textbox', { name: 'Ask a question' }), 'show top operators')
    await userEvent.click(screen.getByRole('button', { name: /send/i }))
    await waitFor(() => expect(capturedOnEvent).not.toBeNull())

    act(() => {
      // First query fails…
      capturedOnEvent!({
        event: 'query_started',
        query_id: 'q-bad',
        sql: 'SELECT ftd FROM operators',
        purpose: 'top operators',
      })
      capturedOnEvent!({
        event: 'query_failed',
        query_id: 'q-bad',
        duration_ms: 18,
        error_code: 'CustomerDBQueryError',
        message: 'Customer database rejected the query.',
      })
      // …the model self-corrects and the turn completes.
      capturedOnEvent!({
        event: 'query_started',
        query_id: 'q-good',
        sql: 'SELECT ftds FROM operators',
        purpose: 'top operators',
      })
      capturedOnEvent!({
        event: 'query_completed',
        query_id: 'q-good',
        row_count: 1,
        duration_ms: 22,
        result_sample: [{ ftds: 42 }],
      })
      capturedOnEvent!({
        event: 'prose_chunk',
        markdown: 'Here are the top operators.',
      })
      capturedOnEvent!({ event: 'done', turn_id: 'turn-1', state: 'complete' })
    })

    // The failed attempt is visible in the trace…
    await userEvent.click(screen.getByTestId('agent-timeline-summary'))
    expect(screen.getByText(/query failed/i)).toBeInTheDocument()
    // …and the recovered answer renders.
    expect(screen.getByText('Here are the top operators.')).toBeInTheDocument()
  })

  // Cycle 11 — pill row removed
  it('does not render the legacy pill row (Pins, Dashboards, Widget catalog, Jobs) in the chat header', async () => {
    renderChatPage()
    await screen.findByText('Top products?')
    expect(screen.queryByRole('link', { name: /widget catalog/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /^jobs$/i })).not.toBeInTheDocument()
  })

  // Configurator redesign — "Try asking" starter-question links land on
  // /datasets/{id}/chat?q=<question>; the composer should pick it up without
  // auto-sending, and leave the URL param alone.
  it('prefills the composer from a `q` search param without sending', async () => {
    render(
      <MemoryRouter initialEntries={['/datasets/ds-1/chat?q=How%20many%20orders%3F']}>
        <Routes>
          <Route element={<ChatPage />} path="/datasets/:datasetId/chat" />
        </Routes>
      </MemoryRouter>,
    )

    await waitFor(() => screen.getByText('Top products?'))

    const composer = screen.getByRole('textbox', { name: 'Ask a question' })
    await waitFor(() => expect(composer).toHaveValue('How many orders?'))
    expect(chatApi.postMessage).not.toHaveBeenCalled()
  })
})

/** A composer chip that sends a pin add-to-report message through the chat. */
function PickKeptAnswer() {
  const composer = useChatComposer()
  return (
    <button
      type="button"
      onClick={() =>
        composer?.sendAddToReport('Add \u201cRevenue\u201d to the report', { pin_id: 'pin-9' })
      }
    >
      Pick kept answer
    </button>
  )
}
