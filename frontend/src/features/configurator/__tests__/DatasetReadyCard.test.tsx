import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import type { DatasetRecord } from '@/features/configurator/api'
import { DatasetReadyCard } from '@/features/configurator/components/DatasetReadyCard'

const QUESTIONS = [
  'How many signups were reported in the latest available month?',
  'How have weekly signup totals changed over the available reporting period?',
  'What is the daily trend in affiliate clicks?',
  'Which countries generated the most signups?',
  'How do clicks and signups compare across page categories?',
  'Which ten sites generated the most signups in the latest 30 days of data?',
  'Show recent manual entries with their sites, operators, clicks, and signups.',
]

function dataset(overrides: Partial<DatasetRecord> = {}): DatasetRecord {
  return {
    id: 'dataset-1',
    workspace_id: 'workspace-1',
    connection_id: 'connection-1',
    schema_name: 'gold',
    table_name: 'daily_kpis',
    kind: 'table',
    profiling: {},
    semantic_layer: {
      table: {
        purpose: 'Affiliate-performance reporting by date and site.',
        grain: 'One row per date and site.',
        canonical_timestamp: 'date',
        default_filters: [
          { sql: "period = 'daily'", rationale: 'Administrator confirmed Daily-only reporting.' },
          { sql: "status <> 'hidden'" },
        ],
      },
      columns: [
        { name: 'clicks', role: 'measure' },
        { name: 'signups', role: 'measure' },
        { name: 'site', role: 'dimension' },
        { name: 'region', role: 'dimension' },
      ],
    },
    quality_score: null,
    starter_questions: QUESTIONS,
    schema_version: 'v1',
    configurator_state: 'ready',
    ...overrides,
  }
}

function renderCard(
  summary: DatasetRecord = dataset(),
  options: { datasetId?: string; openQuestions?: string[]; connectionName?: string } = {},
) {
  return render(
    <MemoryRouter>
      <DatasetReadyCard
        datasetId={options.datasetId ?? 'dataset-1'}
        summary={summary}
        openQuestionsAtFinalize={options.openQuestions ?? []}
        connectionName={options.connectionName}
      />
    </MemoryRouter>,
  )
}

describe('DatasetReadyCard', () => {
  it.each([
    ['empty', []],
    ['one', QUESTIONS.slice(0, 1)],
    ['three', QUESTIONS.slice(0, 3)],
    ['seven', QUESTIONS],
  ])('renders the %s starter-question state', (_label, questions) => {
    renderCard(dataset({ starter_questions: questions }))

    expect(screen.getByRole('heading', { name: 'Dataset ready', level: 1 })).toBeInTheDocument()
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1)

    if (questions.length === 0) {
      expect(
        screen.queryByRole('heading', { name: 'Start with a question' }),
      ).not.toBeInTheDocument()
      expect(screen.queryByText(/more questions/)).not.toBeInTheDocument()
      expect(screen.getByRole('link', { name: /Start asking questions/ })).toHaveAttribute(
        'href',
        '/datasets/dataset-1/conversations',
      )
    } else {
      const shown = questions.length > 3 ? 3 : questions.length
      for (const question of questions.slice(0, shown)) {
        expect(screen.getByRole('link', { name: question })).toBeInTheDocument()
      }
      expect(
        document
          .querySelector('.cf-ready__section .cf-ready__questions')
          ?.querySelectorAll('a[href*="?q="]'),
      ).toHaveLength(shown)
      if (questions.length > 3) {
        expect(screen.getByText('Show 4 more questions')).toBeInTheDocument()
      } else {
        expect(screen.queryByText(/more questions/)).not.toBeInTheDocument()
      }
    }
  })

  it('uses typed routes and percent-encodes a Unicode question without sending it', () => {
    const question = 'Show clicks for 東京 & “new” users?'
    renderCard(dataset({ starter_questions: [question] }), { datasetId: 'dataset/with space' })

    expect(screen.getByRole('link', { name: question })).toHaveAttribute(
      'href',
      '/datasets/dataset%2Fwith%20space/conversations?q=Show%20clicks%20for%20%E6%9D%B1%E4%BA%AC%20%26%20%E2%80%9Cnew%E2%80%9D%20users%3F',
    )
  })

  it('reveals the remaining questions with a native disclosure', () => {
    renderCard(dataset({ starter_questions: QUESTIONS }))

    const disclosure = screen.getByText('Show 4 more questions').closest('details')
    expect(disclosure).not.toBeNull()
    expect(disclosure).not.toHaveAttribute('open')
    fireEvent.click(screen.getByText('Show 4 more questions'))
    expect(disclosure).toHaveAttribute('open')
    expect(
      within(disclosure as HTMLElement).getByRole('link', { name: QUESTIONS[6] }),
    ).toBeInTheDocument()
  })

  it('keeps assumptions and unanswered notes visible with a settings route', () => {
    renderCard(
      dataset({
        semantic_layer: {
          assumptions: ['Table is empty pending tonight’s load.'],
          table: { purpose: 'Current reporting view.' },
        },
        starter_questions: [],
      }),
      { openQuestions: ['What timezone should reporting use?'] },
    )

    expect(screen.getByRole('heading', { name: '2 setup notes to review' })).toBeInTheDocument()
    expect(screen.getAllByRole('listitem')[0]).toHaveTextContent(
      'Table is empty pending tonight’s load.',
    )
    expect(screen.getAllByRole('listitem')[1]).toHaveTextContent(
      'What timezone should reporting use?',
    )
    expect(screen.getByRole('link', { name: 'Review these notes' })).toHaveAttribute(
      'href',
      '/datasets/dataset-1/settings',
    )
  })

  it('uses neutral purpose fallback and reports a missing timestamp without inventing grain', () => {
    renderCard(
      dataset({
        semantic_layer: { columns: [{ name: 'id', role: 'dimension' }] },
        starter_questions: [],
      }),
    )

    expect(
      screen.getByText('Your table is configured. You can now ask questions in plain language.'),
    ).toBeInTheDocument()
    expect(screen.getByText(/No reporting date configured/)).toBeInTheDocument()
    expect(screen.getAllByRole('link', { name: 'Review dataset setup' })[0]).toHaveAttribute(
      'href',
      '/datasets/dataset-1/settings',
    )
    fireEvent.click(screen.getByText('Dataset details'))
    expect(screen.getAllByText('gold.daily_kpis')).toHaveLength(2)
    expect(screen.queryByText('Each row represents')).not.toBeInTheDocument()
  })

  it('shows stored filter rationale and SQL fallback, and complete technical fields', () => {
    renderCard(dataset(), { connectionName: 'Warehouse source' })

    expect(screen.getByText('Administrator confirmed Daily-only reporting.')).toBeInTheDocument()
    expect(screen.getByText('Default filter')).toBeInTheDocument()
    expect(screen.getByText("status <> 'hidden'")).toBeInTheDocument()
    const details = screen.getByText('Dataset details').closest('details')
    expect(details).not.toBeNull()
    fireEvent.click(screen.getByText('Dataset details'))
    expect(within(details as HTMLElement).getByText('Warehouse source')).toBeInTheDocument()
    expect(
      within(details as HTMLElement).getByText('One row per date and site.'),
    ).toBeInTheDocument()
    expect(within(details as HTMLElement).getByText('clicks')).toBeInTheDocument()
    expect(within(details as HTMLElement).getByText('signups')).toBeInTheDocument()
    expect(within(details as HTMLElement).getByText('site')).toBeInTheDocument()
    expect(within(details as HTMLElement).getByText('region')).toBeInTheDocument()
  })
})
