import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { TraceModal } from '@/features/trace/TraceModal'
import * as traceApi from '@/features/trace/api'

vi.mock('@/features/trace/api', () => ({
  getTrace: vi.fn(),
}))

describe('TraceModal', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(traceApi.getTrace).mockResolvedValue({
      turn_id: 'turn-1',
      state: 'complete',
      thinking_trace: [{ text: 'I checked weekly revenue.' }],
      sql_runs: [
        {
          sql: 'SELECT week, revenue FROM weekly_revenue',
          purpose: 'Inspect weekly revenue',
          duration_ms: 142,
          row_count: 2,
          result_sample: [{ week: '2026-04-27', revenue: 1344 }],
        },
      ],
      llm_calls: [
        {
          turn_id: 'turn-user-1',
          purpose: 'answer_question',
          model_id: 'anthropic.claude-sonnet-4-6',
          skill_role: 'analytics-viz',
          skill_version: '1',
          tokens: {
            input: 4523,
            output: 287,
            cache_read: 4100,
            cache_write: 0,
          },
          cost_usd_estimated: '0.012300',
          usage_unknown: false,
          started_at: '2026-05-01T12:00:00Z',
          completed_at: '2026-05-01T12:00:02Z',
          context_manifest: {
            policy_version: 'quality-v1',
            estimated_tokens: 812,
            sections: [
              {
                name: 'dataset_knowledge',
                status: 'included',
                source_type: 'semantic_layer',
                source_id: 'dataset-1',
                source_version: 'semantic-v1',
                estimated_chars: 2240,
                estimated_tokens: 560,
                cacheable: true,
                omission_reason: null,
                truncation_reason: null,
                selected_ids: ['metric.revenue'],
                omitted_ids: [],
              },
            ],
          },
          context_policy_version: 'quality-v1',
        },
      ],
      widget_spec: {
        widget: 'time_trend',
        version: 1,
        title: 'Revenue by week',
      },
      semantic_layer_version: 'semantic-v1',
      context_policy_version: 'quality-v1',
      feedback: {
        aggregate: {
          positive: 1,
          negative: 1,
        },
        entries: [
          {
            submitted_by: 'user-1',
            rating: -1,
            reason_code: 'wrong_number',
            comment: 'This does not match the dashboard.',
            submitted_at: '2026-05-01T12:01:00Z',
          },
        ],
      },
    })
  })

  it('loads and renders the trace sections when opened', async () => {
    render(<TraceModal conversationId="conv-1" turnId="turn-1" />)

    await userEvent.click(screen.getByRole('button', { name: /view trace/i }))

    await waitFor(() => expect(traceApi.getTrace).toHaveBeenCalledWith('conv-1', 'turn-1'))
    expect(await screen.findByText('Progress')).toBeInTheDocument()
    expect(screen.getByText('I checked weekly revenue.')).toBeInTheDocument()
    expect(screen.getByText('SELECT week, revenue FROM weekly_revenue')).toBeInTheDocument()
    expect(screen.getByText('anthropic.claude-sonnet-4-6')).toBeInTheDocument()
    expect(screen.getByText('analytics-viz@1')).toBeInTheDocument()
    expect(screen.getByText(/812 estimated tokens/)).toBeInTheDocument()
    expect(screen.getByText(/0\.012300/)).toBeInTheDocument()
    expect(screen.getByText(/"title":\s*"Revenue by week"/)).toBeInTheDocument()
    expect(screen.getByText('Feedback')).toBeInTheDocument()
    expect(screen.getByText('1 positive')).toBeInTheDocument()
    expect(screen.getByText('1 negative')).toBeInTheDocument()
    expect(screen.getByText(/This does not match the dashboard\./)).toBeInTheDocument()
  })

  it('lists the errors sent back to the model apart from the narration', async () => {
    const trace = await traceApi.getTrace('conv-1', 'turn-1')
    trace.thinking_trace = [
      { text: 'I checked weekly revenue.', timeline_seq: 0 },
      {
        tool_error: {
          tool: 'submit_report',
          error: 'The report was not saved. Fix these and call submit_report again.',
          input: '{"period": {"kind": "month"}}',
        },
        timeline_seq: 1,
      },
    ]
    vi.mocked(traceApi.getTrace).mockResolvedValue(trace)

    render(<TraceModal conversationId="conv-1" turnId="turn-1" />)
    await userEvent.click(screen.getByRole('button', { name: /view trace/i }))

    expect(await screen.findByText('Errors returned to the model')).toBeInTheDocument()
    expect(screen.getByText('submit_report')).toBeInTheDocument()
    expect(screen.getByText(/The report was not saved\./)).toBeInTheDocument()
    expect(screen.getByText('{"period": {"kind": "month"}}')).toBeInTheDocument()
    expect(screen.getAllByRole('listitem').map((item) => item.textContent)).toContain(
      'I checked weekly revenue.',
    )
  })

  it('shows no error section when the model got no errors back', async () => {
    render(<TraceModal conversationId="conv-1" turnId="turn-1" />)
    await userEvent.click(screen.getByRole('button', { name: /view trace/i }))

    expect(await screen.findByText('Progress')).toBeInTheDocument()
    expect(screen.queryByText('Errors returned to the model')).not.toBeInTheDocument()
  })

  it('labels cost and tokens unknown when the provider did not report usage', async () => {
    const trace = await traceApi.getTrace('conv-1', 'turn-1')
    trace.llm_calls[0].usage_unknown = true
    vi.mocked(traceApi.getTrace).mockResolvedValue(trace)

    render(<TraceModal conversationId="conv-1" turnId="turn-1" />)
    await userEvent.click(screen.getByRole('button', { name: /view trace/i }))

    expect(await screen.findByText('Cost: Unknown')).toBeInTheDocument()
    expect(screen.getByText('Input tokens: Unknown')).toBeInTheDocument()
  })

  it('shows loading state before trace is fetched', async () => {
    let resolveTrace!: (value: traceApi.TraceRecord) => void
    vi.mocked(traceApi.getTrace).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveTrace = resolve
        }),
    )

    render(<TraceModal conversationId="conv-1" turnId="turn-1" />)

    await userEvent.click(screen.getByRole('button', { name: /view trace/i }))

    expect(screen.getByText('Loading trace…')).toBeInTheDocument()

    // Resolve so later tests aren't blocked.
    resolveTrace({
      turn_id: 't',
      state: 'complete',
      thinking_trace: [],
      sql_runs: [],
      llm_calls: [],
      widget_spec: null,
      semantic_layer_version: null,
      context_policy_version: null,
      feedback: {
        aggregate: { positive: 0, negative: 0 },
        entries: null,
      },
    })
  })

  it('shows error message when trace fetch fails', async () => {
    vi.mocked(traceApi.getTrace).mockRejectedValue(new Error('Network error'))

    render(<TraceModal conversationId="conv-1" turnId="turn-1" />)

    await userEvent.click(screen.getByRole('button', { name: /view trace/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Network error')
  })

  it('shows admin-only message when detailed feedback entries are hidden', async () => {
    vi.mocked(traceApi.getTrace).mockResolvedValue({
      turn_id: 'turn-1',
      state: 'complete',
      thinking_trace: [],
      sql_runs: [],
      llm_calls: [],
      widget_spec: null,
      semantic_layer_version: null,
      context_policy_version: null,
      feedback: {
        aggregate: {
          positive: 2,
          negative: 0,
        },
        entries: null,
      },
    })

    render(<TraceModal conversationId="conv-1" turnId="turn-1" />)

    await userEvent.click(screen.getByRole('button', { name: /view trace/i }))

    expect(await screen.findByText('2 positive')).toBeInTheDocument()
    expect(
      screen.getByText('Detailed feedback is restricted to workspace admins.'),
    ).toBeInTheDocument()
    expect(screen.queryByText(/legacy turn/i)).not.toBeInTheDocument()
  })

  it('renders the failure section and scrolls to it for incomplete traces', async () => {
    const originalScrollIntoView = HTMLElement.prototype.scrollIntoView
    const scrollIntoView = vi.fn()
    HTMLElement.prototype.scrollIntoView = scrollIntoView
    vi.mocked(traceApi.getTrace).mockResolvedValue({
      turn_id: 'turn-1',
      state: 'incomplete',
      thinking_trace: [{ text: 'I hit the query limit before I could finish.' }],
      sql_runs: [],
      llm_calls: [],
      widget_spec: null,
      semantic_layer_version: null,
      context_policy_version: null,
      feedback: {
        aggregate: {
          positive: 0,
          negative: 0,
        },
        entries: null,
      },
    })

    try {
      render(<TraceModal conversationId="conv-1" turnId="turn-1" initialSection="error" />)

      await userEvent.click(screen.getByRole('button', { name: /view trace/i }))

      expect(await screen.findByText('Why did this fail?')).toBeInTheDocument()
      await waitFor(() => expect(scrollIntoView).toHaveBeenCalled())
    } finally {
      HTMLElement.prototype.scrollIntoView = originalScrollIntoView
    }
  })

  it('renders full call timing and turn-time accounting line', async () => {
    const trace = await traceApi.getTrace('conv-1', 'turn-1')
    trace.time_accounting = {
      span_ms: 2500,
      model_ms: 1800,
      sql_ms: 400,
      unexplained_ms: 300,
      calls_recorded: 1,
      calls_missing_timing: 0,
    }
    trace.llm_calls[0].first_content_ms = 450
    trace.llm_calls[0].first_byte_ms = 120
    trace.llm_calls[0].reasoning_tokens = 64
    trace.llm_calls[0].reasoning_effort = 'high'
    vi.mocked(traceApi.getTrace).mockResolvedValue(trace)

    render(<TraceModal conversationId="conv-1" turnId="turn-1" />)
    await userEvent.click(screen.getByRole('button', { name: /view trace/i }))

    expect(
      await screen.findByText('Turn time: model 1800 ms · SQL 400 ms · unexplained 300 ms'),
    ).toBeInTheDocument()
    expect(
      screen.getByText(
        'First token 450 ms · first byte 120 ms · reasoning tokens 64 · effort high',
      ),
    ).toBeInTheDocument()
  })

  it('renders Not recorded for null or missing timing values', async () => {
    const trace = await traceApi.getTrace('conv-1', 'turn-1')
    trace.llm_calls[0].first_content_ms = null
    trace.llm_calls[0].first_byte_ms = null
    trace.llm_calls[0].reasoning_tokens = null
    trace.llm_calls[0].reasoning_effort = null
    vi.mocked(traceApi.getTrace).mockResolvedValue(trace)

    render(<TraceModal conversationId="conv-1" turnId="turn-1" />)
    await userEvent.click(screen.getByRole('button', { name: /view trace/i }))

    expect(
      await screen.findByText(
        'First token Not recorded · first byte Not recorded · reasoning tokens Not recorded · effort Not recorded',
      ),
    ).toBeInTheDocument()
  })

  it('renders sent-back issues for repair_required planner tool calls', async () => {
    const trace = await traceApi.getTrace('conv-1', 'turn-1')
    trace.llm_calls[0].tool_metadata = [
      {
        tool_use_id: 'tool-call-1',
        name: 'propose_report',
        outcome: {
          status: 'repair_required',
          issues: [
            { path: 'fields[0].measure', code: 'unknown_measure' },
            { path: '', code: 'missing_tiles' },
            { path: 'scope', problem: 'Legacy problem' },
          ],
        },
      },
    ]
    vi.mocked(traceApi.getTrace).mockResolvedValue(trace)

    render(<TraceModal conversationId="conv-1" turnId="turn-1" />)
    await userEvent.click(screen.getByRole('button', { name: /view trace/i }))

    expect(
      await screen.findByText(
        "Sent back: fields[0].measure: Unknown measure",
      ),
    ).toBeInTheDocument()
    expect(screen.getByText('Sent back: Missing tiles')).toBeInTheDocument()
    expect(screen.getByText('Sent back: scope: Legacy problem')).toBeInTheDocument()
  })
})

describe('TraceModal for an Answer the model wrote', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(traceApi.getTrace).mockResolvedValue({
      turn_id: 'turn-1',
      state: 'complete',
      thinking_trace: [],
      sql_runs: [
        {
          sql: 'SELECT 1 AS check_one',
          purpose: 'explore',
          duration_ms: 3,
          row_count: 1,
          result_sample: [{ check_one: 1 }],
        },
        {
          sql: 'SELECT region, revenue FROM t',
          purpose: 'answer',
          duration_ms: 9,
          row_count: 2,
          result_sample: [{ region: 'Europe', revenue: 120 }],
          designated: true,
        },
      ],
      llm_calls: [],
      widget_spec: null,
      semantic_layer_version: 'semantic-v1',
      context_policy_version: 'answer-v1',
      feedback: { aggregate: { positive: 0, negative: 0 }, entries: null },
    })
  })

  it('has no empty contract sections, names the answer query and shows the context', async () => {
    render(<TraceModal conversationId="conv-1" turnId="turn-1" />)
    await userEvent.click(screen.getByRole('button', { name: /view trace/i }))

    expect(await screen.findByText('Queries')).toBeInTheDocument()
    expect(screen.queryByText('Analysis contract')).not.toBeInTheDocument()
    expect(screen.queryByText('Contract validation')).not.toBeInTheDocument()
    expect(screen.getByText(/The query behind the answer/)).toBeInTheDocument()
    expect(screen.getByText('Semantic version: semantic-v1')).toBeInTheDocument()
    expect(screen.getByText('Context policy: answer-v1')).toBeInTheDocument()
  })
})
