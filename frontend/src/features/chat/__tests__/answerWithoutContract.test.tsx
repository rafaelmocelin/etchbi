import { render, screen, within } from '@testing-library/react'

import { MessageRenderer } from '@/features/chat/components/MessageRenderer'

vi.mock('@/features/conversations/api', () => ({
  keepTurn: vi.fn(),
  getAppliedContext: vi.fn().mockResolvedValue({
    conversation_id: 'conv-1',
    dataset_id: 'ds-1',
    selected: [],
    omitted_entry_ids: [],
    clarification: null,
  }),
  correctMemoryEntry: vi.fn(),
  forgetMemoryEntry: vi.fn(),
}))

const MARKDOWN = [
  '**Europe** led March revenue.',
  '',
  '| Region | Revenue |',
  '| --- | ---: |',
  '| Europe | $120 |',
  '| Asia | $80 |',
].join('\n')

const WIDGET = {
  widget: 'tabular',
  version: 1,
  eyebrow: 'Table',
  title: 'Revenue by region',
  columns: [
    { key: 'region', label: 'Region', type: 'string' },
    { key: 'revenue', label: 'Revenue', type: 'number' },
  ],
  rows: [
    { region: 'Europe', revenue: 120 },
    { region: 'Asia', revenue: 80 },
  ],
}

const query = (sql: string, designated?: boolean) => ({
  query_id: sql,
  sql,
  purpose: 'p',
  rowCount: 2,
  durationMs: 5,
  rows: [],
  designated,
})

describe('an Answer the model wrote, with no contract', () => {
  it('renders its markdown table and its one widget', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose={MARKDOWN}
        state="complete"
        widgets={[WIDGET]}
        conversationId="conv-1"
        turnId="turn-1"
        keepEligible
      />,
    )

    expect(screen.getByText('Revenue by region')).toBeInTheDocument()
    const tables = screen.getAllByRole('table')
    expect(tables.length).toBeGreaterThanOrEqual(2)
    expect(
      within(tables[0]).getByRole('columnheader', { name: 'Region' }),
    ).toBeInTheDocument()
  })

  it('shows Why this answer without an interpretation or metrics', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose="Revenue was $200."
        state="complete"
        conversationId="conv-1"
        turnId="turn-1"
        semanticLayerVersion="semantic-v1"
        queries={[query('SELECT SUM(revenue) FROM t', true)]}
      />,
    )

    expect(screen.getByText('Why this answer?')).toBeInTheDocument()
    expect(screen.getByText('SELECT SUM(revenue) FROM t')).toBeInTheDocument()
    expect(screen.getByText('semantic-v1')).toBeInTheDocument()
    expect(screen.queryByText(/Metrics:/)).not.toBeInTheDocument()
  })

  it('names the query the Answer stands behind, not the last one it ran', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose="Revenue was $200."
        state="complete"
        conversationId="conv-1"
        turnId="turn-1"
        queries={[
          query('SELECT 1 AS first_check'),
          query('SELECT region, revenue FROM t', true),
          query('SELECT 2 AS later_diagnostic'),
        ]}
      />,
    )

    const why = screen.getByText('Why this answer?').closest('details') as HTMLElement
    expect(within(why).getByText('SELECT region, revenue FROM t')).toBeInTheDocument()
    expect(within(why).queryByText('SELECT 2 AS later_diagnostic')).not.toBeInTheDocument()
  })
})
