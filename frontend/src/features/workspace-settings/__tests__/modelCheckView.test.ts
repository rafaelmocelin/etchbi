import type { ModelCheckArm, ModelCheckCase, ModelCheckSummary } from '@/features/workspace-settings/api'
import {
  MODEL_CHECK_CAVEAT,
  MODEL_CHECK_CASE_COUNT,
  MODEL_CHECK_CASE_IDS,
  MODEL_CHECK_POLL_INTERVAL_MS,
  armView,
  caseProgress,
  caseRows,
  caseTitle,
  checkStateView,
  checkTypeLabel,
  confirmCopy,
  earlierChecks,
  formatCheckDate,
  formatCost,
  formatSeconds,
  historyRows,
  humanizeText,
  shouldPollCheck,
  totalCostText,
} from '@/features/workspace-settings/modelCheckView'

function summary(overrides: Partial<ModelCheckSummary> = {}): ModelCheckSummary {
  return {
    id: 'check-1',
    state: 'passed',
    model_id: 'openai/gpt-6.1-sol',
    config_fingerprint: 'fp-1',
    verdict: null,
    reason: null,
    passed: 8,
    runs: 8,
    total_cost: 0.42,
    median_seconds: 12.5,
    created_at: new Date(2026, 9, 31, 9, 5).toISOString(),
    started_at: null,
    finished_at: null,
    created_by_email: 'admin@acme.com',
    is_current_config: true,
    ...overrides,
  }
}

function arm(overrides: Partial<ModelCheckArm> = {}): ModelCheckArm {
  return {
    arm: 'etchbi',
    completed: true,
    passed_checks: [],
    failed_checks: [],
    answer_text: 'Revenue was 1,200.',
    seconds: 12.34,
    cost_usd: 0.05,
    error: null,
    ...overrides,
  }
}

function reportedCase(overrides: Partial<ModelCheckCase> = {}): ModelCheckCase {
  return {
    case: 'top10-sites-aug-revenue',
    failure: null,
    arms: {
      etchbi: arm({ arm: 'etchbi' }),
      control: arm({ arm: 'control', answer_text: 'Control answer.' }),
    },
    ...overrides,
  }
}

const NOW = new Date(2026, 9, 31, 18, 0)

describe('case titles and progress', () => {
  it('has eight ladder cases in order with readable titles', () => {
    expect(MODEL_CHECK_CASE_COUNT).toBe(8)
    expect(MODEL_CHECK_CASE_IDS[0]).toBe('s2d-by-squad-aug-overall')
    expect(MODEL_CHECK_CASE_IDS[7]).toBe('add-to-report-then-july')
    expect(caseTitle('s2d-by-squad-aug-overall')).toBe('August S2D by squad')
    expect(caseTitle('weekly-revenue-aug-total')).toBe('Weekly revenue, August total')
    expect(caseTitle('add-to-report-then-july')).toBe('Add to report, then July')
  })

  it('falls back to the id for an unknown case', () => {
    expect(caseTitle('some-new-case')).toBe('some-new-case')
  })

  it('counts progress as N of 8', () => {
    expect(caseProgress(0)).toBe('0 of 8')
    expect(caseProgress(3)).toBe('3 of 8')
  })
})

describe('check type labels', () => {
  it('maps each check type to its plain label', () => {
    expect(checkTypeLabel('result_matches_reference')).toBe('Numbers match')
    expect(checkTypeLabel('prose_values_present')).toBe('Key values in the text')
    expect(checkTypeLabel('prose_numbers_in_result')).toBe('Numbers come from the result')
    expect(checkTypeLabel('answered_without_question')).toBe('Answered without asking back')
    expect(checkTypeLabel('views_within_period')).toBe('Right period')
    expect(checkTypeLabel('headline_has_context')).toBe('Headline has context')
  })

  it('falls back to the raw id', () => {
    expect(checkTypeLabel('a_new_check')).toBe('a_new_check')
  })
})

describe('humanizeText', () => {
  it('replaces case ids with titles and check ids with labels', () => {
    expect(
      humanizeText('failed at s2d-by-squad-aug-overall: result_matches_reference'),
    ).toBe('failed at August S2D by squad: Numbers match')
  })

  it('leaves text without ids alone', () => {
    expect(humanizeText('wrong numbers')).toBe('wrong numbers')
  })
})

describe('checkStateView', () => {
  it('is idle with no check, inviting a first run', () => {
    expect(checkStateView(null)).toEqual({
      state: 'idle',
      headline: 'Not tested yet',
      tone: 'muted',
      detail: expect.any(String),
    })
  })

  it('shows queued and running', () => {
    expect(checkStateView(summary({ state: 'queued' }))).toMatchObject({
      state: 'queued',
      headline: 'Queued',
      tone: 'muted',
    })
    expect(checkStateView(summary({ state: 'running' }), 2)).toMatchObject({
      state: 'running',
      headline: 'Running',
      detail: 'Case 3 of 8: Top 10 sites, August revenue.',
    })
  })

  it('says finishing up once every case has reported', () => {
    expect(checkStateView(summary({ state: 'running' }), 8).detail).toBe('Finishing up.')
  })

  it('shows passed as a positive model check', () => {
    expect(checkStateView(summary({ state: 'passed' }))).toEqual({
      state: 'passed',
      headline: 'Passed model check',
      tone: 'positive',
      detail: null,
    })
  })

  it('turns a failed verdict into its text with the case title in place of the id', () => {
    const view = checkStateView(
      summary({
        state: 'failed',
        verdict: 'failed at s2d-by-squad-aug-overall: wrong numbers',
      }),
    )
    expect(view).toMatchObject({
      state: 'failed',
      headline: 'Failed at August S2D by squad: wrong numbers',
      tone: 'negative',
    })
  })

  it('falls back to a generic failed headline without a verdict', () => {
    expect(checkStateView(summary({ state: 'failed', verdict: null }))).toMatchObject({
      headline: 'Failed model check',
      tone: 'negative',
    })
  })

  it('shows the reason for an error', () => {
    expect(checkStateView(summary({ state: 'error', reason: 'Worker lost the job.' }))).toMatchObject({
      headline: 'Model check error',
      tone: 'negative',
      detail: 'Worker lost the job.',
    })
  })

  it('gives a generic error detail when there is no reason', () => {
    expect(checkStateView(summary({ state: 'error', reason: null })).detail).toBe(
      'The check stopped with an error.',
    )
  })

  it('shows the reason for a cancelled check', () => {
    expect(
      checkStateView(summary({ state: 'cancelled', reason: 'Cancelled by admin@acme.com.' })),
    ).toMatchObject({
      headline: 'Model check cancelled',
      tone: 'muted',
      detail: 'Cancelled by admin@acme.com.',
    })
  })
})

describe('shouldPollCheck', () => {
  it('polls only while queued or running', () => {
    expect(shouldPollCheck('queued')).toBe(true)
    expect(shouldPollCheck('running')).toBe(true)
    expect(shouldPollCheck('passed')).toBe(false)
    expect(shouldPollCheck('failed')).toBe(false)
    expect(shouldPollCheck('error')).toBe(false)
    expect(shouldPollCheck('cancelled')).toBe(false)
    expect(shouldPollCheck(undefined)).toBe(false)
    expect(shouldPollCheck(null)).toBe(false)
  })

  it('polls every three seconds', () => {
    expect(MODEL_CHECK_POLL_INTERVAL_MS).toBe(3000)
  })
})

describe('confirmCopy', () => {
  it('states the minutes and the estimated cost', () => {
    expect(confirmCopy({ minutes: 8, cost_usd: 0.42 })).toBe(
      'About 8 minutes. Estimated cost $0.42, charged by your provider.',
    )
  })

  it('says the cost is unknown when there is no price', () => {
    expect(confirmCopy({ minutes: 8, cost_usd: null })).toBe(
      'About 8 minutes. Cost unknown for this model.',
    )
  })

  it('uses the singular for one minute', () => {
    expect(confirmCopy({ minutes: 1, cost_usd: 0.001 })).toBe(
      'About 1 minute. Estimated cost under $0.01, charged by your provider.',
    )
  })
})

describe('formatting', () => {
  it('formats cost', () => {
    expect(formatCost(0)).toBe('$0.00')
    expect(formatCost(0.004)).toBe('under $0.01')
    expect(formatCost(1.5)).toBe('$1.50')
    expect(formatCost(null)).toBe('—')
  })

  it('formats seconds under and over a minute', () => {
    expect(formatSeconds(12.34)).toBe('12.3 s')
    expect(formatSeconds(125)).toBe('2 min 5 s')
    expect(formatSeconds(null)).toBe('—')
  })

  it('formats the total cost line', () => {
    expect(totalCostText(0.42)).toBe('Total cost $0.42.')
    expect(totalCostText(null)).toBe('Total cost unknown for this model.')
  })

  it('formats a check date as today or with the day', () => {
    expect(formatCheckDate(new Date(2026, 9, 31, 9, 5).toISOString(), NOW)).toMatch(/^Today, 9:05/)
    expect(formatCheckDate(new Date(2026, 9, 3, 9, 5).toISOString(), NOW)).toMatch(
      /^Oct 3, 2026, 9:05/,
    )
  })
})

describe('armView and case rows', () => {
  it('reads a passing arm as passed', () => {
    expect(armView(arm())).toMatchObject({
      label: 'EtchBI',
      result: 'Passed',
      tone: 'positive',
      failedChecks: [],
      seconds: '12.3 s',
      cost: '$0.05',
      answer: 'Revenue was 1,200.',
    })
  })

  it('names the failed checks by label', () => {
    expect(
      armView(arm({ arm: 'control', failed_checks: ['result_matches_reference', 'views_within_period'] })),
    ).toMatchObject({
      label: 'Control',
      result: 'Failed',
      tone: 'negative',
      failedChecks: ['Numbers match', 'Right period'],
    })
  })

  it('reads an arm with an error as an error and a missing arm as not run', () => {
    expect(armView(arm({ error: 'Timed out' }))).toMatchObject({ result: 'Error', tone: 'negative' })
    expect(armView(arm({ completed: false }))).toMatchObject({ result: 'Not run', tone: 'muted' })
  })

  it('returns one row per ladder case in order, with pending rows for cases not yet reported', () => {
    const rows = caseRows({ state: 'running', cases: [reportedCase({ case: 'top10-sites-aug-revenue' })] })
    expect(rows).toHaveLength(8)
    expect(rows.map((row) => row.id)).toEqual([...MODEL_CHECK_CASE_IDS])
    expect(rows[0]).toMatchObject({ status: 'pending', statusLabel: 'Not run', etchbi: null })
    expect(rows[1]).toMatchObject({ status: 'running' })
  })

  it('marks a failed case with its humanized failure and arm views', () => {
    const rows = caseRows({
      state: 'failed',
      cases: [
        reportedCase({
          case: 'weekly-revenue-aug-total',
          failure: 'result_matches_reference',
          arms: {
            etchbi: arm({ failed_checks: ['result_matches_reference'] }),
            control: arm({ arm: 'control' }),
          },
        }),
      ],
    })
    const row = rows.find((entry) => entry.id === 'weekly-revenue-aug-total')
    expect(row).toMatchObject({
      status: 'failed',
      statusLabel: 'Failed',
      tone: 'negative',
      failure: 'Numbers match',
    })
    expect(row?.etchbi).toMatchObject({ result: 'Failed', failedChecks: ['Numbers match'] })
    expect(row?.control).toMatchObject({ result: 'Passed' })
    expect(rows.find((entry) => entry.id === 'top10-sites-aug-revenue')?.status).toBe('pending')
  })

  it('flags a case whose EtchBI run failed a check without ending the run', () => {
    const rows = caseRows({
      state: 'running',
      cases: [
        reportedCase({
          case: 's2d-by-squad-aug-overall',
          arms: {
            etchbi: arm({ failed_checks: ['prose_values_present'] }),
            control: arm({ arm: 'control' }),
          },
        }),
      ],
    })
    expect(rows[0]).toMatchObject({ status: 'flagged', statusLabel: 'A check failed', tone: 'warning' })
  })

  it('marks a case with no failure as passed', () => {
    const rows = caseRows({ state: 'passed', cases: [reportedCase({ case: 's2d-by-squad-aug-overall' })] })
    expect(rows[0]).toMatchObject({ status: 'passed', statusLabel: 'Passed', tone: 'positive', failure: null })
  })
})

describe('history', () => {
  it('excludes the latest check from the earlier list', () => {
    const checks = [summary({ id: 'newest' }), summary({ id: 'older' })]
    expect(earlierChecks(checks).map((check) => check.id)).toEqual(['older'])
    expect(earlierChecks([summary({ id: 'only' })])).toEqual([])
  })

  it('builds date, model, verdict and cost rows', () => {
    const rows = historyRows(
      [
        summary({ id: 'a', state: 'passed', total_cost: 0.42 }),
        summary({
          id: 'b',
          state: 'failed',
          verdict: 'failed at c2d-by-region-ex-brazil: wrong numbers',
          model_id: 'gpt-6.1',
          total_cost: null,
          is_current_config: false,
        }),
      ],
      NOW,
    )
    expect(rows[0]).toMatchObject({
      id: 'a',
      model: 'openai/gpt-6.1-sol',
      verdict: 'Passed model check',
      cost: '$0.42',
      earlierModel: false,
    })
    expect(rows[0].date).toMatch(/^Today, 9:05/)
    expect(rows[1]).toMatchObject({
      id: 'b',
      model: 'gpt-6.1',
      verdict: 'Failed at C2D by region, excluding Brazil: wrong numbers',
      cost: '—',
      earlierModel: true,
    })
  })
})

describe('caveat', () => {
  it('is the plain automatic-check caveat', () => {
    expect(MODEL_CHECK_CAVEAT).toBe(
      "Automatic checks don't recompute ratios or counts and can miss wrong interpretations. Read the answers before relying on this model.",
    )
  })
})
