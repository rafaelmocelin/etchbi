import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { PublicWorkTimeline } from '../PublicWorkTimeline'
import { finishAgentTimeline, reduceAgentTimeline } from '../agentTimeline'
import { storedPublicTimeline } from '../storedTimeline'

describe('agent timeline', () => {
  it('keeps query lifecycle metadata attached to its narration step in event order', () => {
    let steps = reduceAgentTimeline([], {
      event: 'thinking_trace_entry',
      text: 'Checking regional performance.',
    })
    steps = reduceAgentTimeline(steps, {
      event: 'query_started',
      query_id: 'q-1',
      sql: 'SELECT region, SUM(revenue) FROM orders GROUP BY region',
      purpose: 'compare regions',
    })
    steps = reduceAgentTimeline(steps, {
      event: 'query_completed',
      query_id: 'q-1',
      row_count: 4,
      duration_ms: 87,
      result_sample: [{ region: 'North', revenue: 1200 }],
    })
    steps = reduceAgentTimeline(steps, {
      event: 'thinking_trace_entry',
      text: 'Validating the strongest segment.',
    })

    expect(steps.map((step) => step.label)).toEqual([
      'Checking regional performance.',
      'Validating the strongest segment.',
    ])
    expect(steps[0]).toMatchObject({
      state: 'done',
      query: {
        queryId: 'q-1',
        state: 'done',
        rowCount: 4,
        durationMs: 87,
      },
    })
    expect(steps[1].state).toBe('running')
  })

  it('renders completed SQL and result metadata inline under the matching work step', async () => {
    const steps = finishAgentTimeline([
      {
        id: 'work-1',
        label: 'Checking regional performance.',
        state: 'done',
        query: {
          queryId: 'q-1',
          sql: 'SELECT region, SUM(revenue) FROM orders GROUP BY region',
          purpose: 'compare regions',
          state: 'done',
          rowCount: 4,
          durationMs: 87,
          rows: [{ region: 'North', revenue: 1200 }],
        },
      },
    ])

    render(<PublicWorkTimeline steps={steps} streaming={false} />)
    await userEvent.click(screen.getByTestId('agent-timeline-summary'))

    const step = screen.getByTestId('agent-timeline-step-work-1')
    expect(step).toHaveTextContent('Checking regional performance.')
    expect(step).toHaveTextContent('87 ms')
    expect(step).toHaveTextContent('4 rows')

    await userEvent.click(screen.getByRole('button', { name: /show query/i }))
    expect(step).toHaveTextContent(
      'SELECT region, SUM(revenue) FROM orders GROUP BY region',
    )
    expect(step).toHaveTextContent('North')
  })

  it('keeps failed query diagnostics on the same step without dropping later work', () => {
    let steps = reduceAgentTimeline([], {
      event: 'thinking_trace_entry',
      text: 'Trying the requested breakdown.',
    })
    steps = reduceAgentTimeline(steps, {
      event: 'query_started',
      query_id: 'q-bad',
      sql: 'SELECT missing_measure FROM orders',
      purpose: 'requested breakdown',
    })
    steps = reduceAgentTimeline(steps, {
      event: 'query_failed',
      query_id: 'q-bad',
      duration_ms: 19,
      error_code: 'COLUMN_NOT_FOUND',
      message: 'The requested column was not found.',
    })
    steps = reduceAgentTimeline(steps, {
      event: 'thinking_trace_entry',
      text: 'Resolving the measure from the semantic layer.',
    })

    expect(steps).toHaveLength(2)
    expect(steps[0]).toMatchObject({
      state: 'failed',
      query: {
        state: 'failed',
        errorCode: 'COLUMN_NOT_FOUND',
        errorMessage: 'The requested column was not found.',
      },
    })
    expect(steps[1].label).toBe('Resolving the measure from the semantic layer.')
  })
})

describe('streamed narration deltas', () => {
  it('grows one step instead of one step per token', () => {
    // Regression: the model's own sentence arrived as token deltas and each
    // became its own step, rendering as mid-word fragments ("Pull" / "ing
    // revenue by region") and reporting "42 work steps" for a one-query answer.
    let steps = reduceAgentTimeline([], {
      event: 'thinking_trace_entry',
      text: 'Pull',
      delta: true,
    })
    for (const text of ['ing revenue', ' by region', ' now.']) {
      steps = reduceAgentTimeline(steps, {
        event: 'thinking_trace_entry',
        text,
        delta: true,
      })
    }

    expect(steps).toHaveLength(1)
    expect(steps[0].label).toBe('Pulling revenue by region now.')
  })

  it('starts a new step when a complete entry follows a streamed block', () => {
    let steps = reduceAgentTimeline([], {
      event: 'thinking_trace_entry',
      text: 'Checking columns.',
      delta: true,
    })
    steps = reduceAgentTimeline(steps, {
      event: 'thinking_trace_entry',
      text: 'Curated status',
    })

    expect(steps.map((step) => step.label)).toEqual([
      'Checking columns.',
      'Curated status',
    ])
    // The streamed block is closed, so a later delta must not reopen it.
    steps = reduceAgentTimeline(steps, {
      event: 'thinking_trace_entry',
      text: 'Next thought',
      delta: true,
    })
    expect(steps).toHaveLength(3)
  })

  it('does not merge consecutive complete entries', () => {
    let steps = reduceAgentTimeline([], {
      event: 'thinking_trace_entry',
      text: 'First',
    })
    steps = reduceAgentTimeline(steps, {
      event: 'thinking_trace_entry',
      text: 'Second',
    })

    expect(steps.map((step) => step.label)).toEqual(['First', 'Second'])
  })

  it('closes the streamed block when a query starts', () => {
    let steps = reduceAgentTimeline([], {
      event: 'thinking_trace_entry',
      text: 'Aggregating by region.',
      delta: true,
    })
    steps = reduceAgentTimeline(steps, {
      event: 'query_started',
      query_id: 'q1',
      sql: 'SELECT 1',
      purpose: 'Revenue by region',
    })
    steps = reduceAgentTimeline(steps, {
      event: 'thinking_trace_entry',
      text: 'Now the totals',
      delta: true,
    })

    expect(steps).toHaveLength(2)
    expect(steps[0].query?.queryId).toBe('q1')
    expect(steps[1].label).toBe('Now the totals')
  })
})

describe('storedPublicTimeline', () => {
  it('marks query as failed when errorCode is present even without errorMessage', () => {
    const steps = storedPublicTimeline('test', [], [
      {
        query_id: 'q-code-only',
        sql: 'SELECT 1',
        purpose: 'Test query',
        timeline_seq: 1,
        error_code: 'TIMEOUT',
      },
    ])
    expect(steps).toHaveLength(1)
    expect(steps[0].state).toBe('failed')
    expect(steps[0].query?.state).toBe('failed')
    expect(steps[0].query?.errorCode).toBe('TIMEOUT')
  })

  it('skips an error the model got back, which has no text', () => {
    const steps = storedPublicTimeline(
      'turn-1',
      [
        { text: 'I checked weekly revenue.', timeline_seq: 0 },
        {
          tool_error: { tool: 'submit_report', error: 'Not saved.', input: '{}' },
          timeline_seq: 1,
        },
      ],
      [],
    )

    expect(steps.map((step) => step.label)).toEqual(['I checked weekly revenue.'])
  })
})
