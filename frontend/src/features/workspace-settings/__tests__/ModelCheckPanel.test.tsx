import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { ModelCheckPanel } from '@/features/workspace-settings/ModelCheckPanel'
import * as workspaceSettingsApi from '@/features/workspace-settings/api'

vi.mock('@/features/workspace-settings/api', async () => {
  const actual = await vi.importActual<
    typeof import('@/features/workspace-settings/api')
  >('@/features/workspace-settings/api')

  return {
    ...actual,
    listModelChecks: vi.fn(),
    getModelCheck: vi.fn(),
    getModelCheckEstimate: vi.fn(),
    startModelCheck: vi.fn(),
    cancelModelCheck: vi.fn(),
  }
})

type Summary = workspaceSettingsApi.ModelCheckSummary
type Detail = workspaceSettingsApi.ModelCheckDetail

function summary(overrides: Partial<Summary> = {}): Summary {
  return {
    id: 'check-new',
    state: 'queued',
    model_id: 'openai/gpt-6.1-sol',
    config_fingerprint: 'fp-1',
    verdict: null,
    reason: null,
    passed: 0,
    runs: 0,
    total_cost: null,
    median_seconds: null,
    created_at: new Date().toISOString(),
    started_at: null,
    finished_at: null,
    created_by_email: 'admin@acme.com',
    is_current_config: true,
    ...overrides,
  }
}

function detail(overrides: Partial<Detail> = {}): Detail {
  return { ...summary(), cases: [], ...overrides }
}

function reportedCase(caseId: string, failure: string | null, answer: string) {
  return {
    case: caseId,
    failure,
    arms: {
      etchbi: {
        arm: 'etchbi' as const,
        completed: true,
        passed_checks: failure ? [] : ['result_matches_reference'],
        failed_checks: failure ? [failure] : [],
        answer_text: answer,
        seconds: 12.3,
        cost_usd: 0.05,
        error: null,
      },
      control: {
        arm: 'control' as const,
        completed: true,
        passed_checks: ['result_matches_reference'],
        failed_checks: [],
        answer_text: 'Control answer text.',
        seconds: 9.8,
        cost_usd: 0.04,
        error: null,
      },
    },
  }
}

function estimate(overrides: Partial<workspaceSettingsApi.ModelCheckEstimate> = {}) {
  return { cost_usd: 0.42, minutes: 8, model_id: 'openai/gpt-6.1-sol', ...overrides }
}

function apiError(status: number, message: string) {
  return new workspaceSettingsApi.WorkspaceSettingsApiError(status, `HTTP_${status}`, message)
}

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

/** Lets the mocked requests and the effects they trigger settle under fake timers. */
async function settle() {
  await advance(0)
  await advance(0)
  await advance(0)
}

describe('ModelCheckPanel', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(workspaceSettingsApi.listModelChecks).mockResolvedValue([])
    vi.mocked(workspaceSettingsApi.getModelCheck).mockResolvedValue(detail())
    vi.mocked(workspaceSettingsApi.getModelCheckEstimate).mockResolvedValue(estimate())
    vi.mocked(workspaceSettingsApi.startModelCheck).mockResolvedValue(summary())
    vi.mocked(workspaceSettingsApi.cancelModelCheck).mockResolvedValue(
      summary({ state: 'cancelled', reason: 'Cancelled by admin@acme.com.' }),
    )
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('shows the idle state and the test button when no check has run', async () => {
    render(<ModelCheckPanel onCheckFinished={vi.fn()} />)

    expect(await screen.findByText('Not tested yet')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Test this model' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Cancel check' })).not.toBeInTheDocument()
    expect(workspaceSettingsApi.getModelCheck).not.toHaveBeenCalled()
  })

  it('opens the confirm dialog with the estimate before anything starts', async () => {
    const user = userEvent.setup()
    render(<ModelCheckPanel onCheckFinished={vi.fn()} />)

    await user.click(await screen.findByRole('button', { name: 'Test this model' }))

    const dialog = await screen.findByRole('dialog')
    expect(
      within(dialog).getByText('About 8 minutes. Estimated cost $0.42, charged by your provider.'),
    ).toBeInTheDocument()
    expect(within(dialog).getByText('openai/gpt-6.1-sol')).toBeInTheDocument()
    expect(workspaceSettingsApi.getModelCheckEstimate).toHaveBeenCalledTimes(1)
    expect(workspaceSettingsApi.startModelCheck).not.toHaveBeenCalled()
  })

  it('says the cost is unknown when the model has no price', async () => {
    vi.mocked(workspaceSettingsApi.getModelCheckEstimate).mockResolvedValue(
      estimate({ cost_usd: null, minutes: 8 }),
    )
    const user = userEvent.setup()
    render(<ModelCheckPanel onCheckFinished={vi.fn()} />)

    await user.click(await screen.findByRole('button', { name: 'Test this model' }))

    expect(await screen.findByText('About 8 minutes. Cost unknown for this model.')).toBeInTheDocument()
  })

  it('starts the check from the dialog and shows it queued', async () => {
    const user = userEvent.setup()
    render(<ModelCheckPanel onCheckFinished={vi.fn()} />)

    await user.click(await screen.findByRole('button', { name: 'Test this model' }))
    await user.click(await screen.findByRole('button', { name: 'Start check' }))

    expect(workspaceSettingsApi.startModelCheck).toHaveBeenCalledTimes(1)
    expect(await screen.findByText('Queued')).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('shows the 409 detail when a check is already running', async () => {
    vi.mocked(workspaceSettingsApi.startModelCheck).mockRejectedValue(
      apiError(409, 'A model check is already running for this workspace.'),
    )
    const user = userEvent.setup()
    render(<ModelCheckPanel onCheckFinished={vi.fn()} />)

    await user.click(await screen.findByRole('button', { name: 'Test this model' }))
    await user.click(await screen.findByRole('button', { name: 'Start check' }))

    expect(
      await screen.findByText('A model check is already running for this workspace.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('shows a running check with per-case progress and polls while it runs', async () => {
    vi.useFakeTimers()
    vi.mocked(workspaceSettingsApi.listModelChecks).mockResolvedValue([
      summary({ id: 'check-run', state: 'running' }),
    ])
    vi.mocked(workspaceSettingsApi.getModelCheck).mockResolvedValue(
      detail({
        id: 'check-run',
        state: 'running',
        cases: [
          reportedCase('s2d-by-squad-aug-overall', null, 'S2D answer.'),
          reportedCase('weekly-revenue-aug-total', null, 'Weekly answer.'),
        ],
      }),
    )
    const { unmount } = render(<ModelCheckPanel onCheckFinished={vi.fn()} />)
    await settle()

    expect(screen.getAllByText('Running').length).toBeGreaterThan(0)
    expect(screen.getByText('2 of 8 cases done.')).toBeInTheDocument()
    expect(screen.getByText('Case 3 of 8: Top 10 sites, August revenue.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Cancel check' })).toBeInTheDocument()

    vi.mocked(workspaceSettingsApi.getModelCheck).mockResolvedValue(
      detail({
        id: 'check-run',
        state: 'running',
        cases: [
          reportedCase('s2d-by-squad-aug-overall', null, 'S2D answer.'),
          reportedCase('weekly-revenue-aug-total', null, 'Weekly answer.'),
          reportedCase('top10-sites-aug-revenue', null, 'Top 10 answer.'),
        ],
      }),
    )
    await advance(3000)

    expect(screen.getByText('3 of 8 cases done.')).toBeInTheDocument()
    expect(workspaceSettingsApi.getModelCheck).toHaveBeenCalledWith('check-run')

    const callsBeforeUnmount = vi.mocked(workspaceSettingsApi.getModelCheck).mock.calls.length
    unmount()
    await advance(9000)
    expect(workspaceSettingsApi.getModelCheck).toHaveBeenCalledTimes(callsBeforeUnmount)
  })

  it('resumes showing a running check that was started before the page loaded', async () => {
    vi.mocked(workspaceSettingsApi.listModelChecks).mockResolvedValue([
      summary({ id: 'check-run', state: 'running' }),
    ])
    vi.mocked(workspaceSettingsApi.getModelCheck).mockResolvedValue(
      detail({ id: 'check-run', state: 'running', cases: [] }),
    )
    render(<ModelCheckPanel onCheckFinished={vi.fn()} />)

    expect((await screen.findAllByText('Running')).length).toBeGreaterThan(0)
    expect(screen.getByRole('button', { name: 'Cancel check' })).toBeInTheDocument()
  })

  it('reports a passed check so the Accuracy label is refetched', async () => {
    vi.useFakeTimers()
    const onCheckFinished = vi.fn()
    vi.mocked(workspaceSettingsApi.listModelChecks).mockResolvedValue([
      summary({ id: 'check-run', state: 'running' }),
    ])
    vi.mocked(workspaceSettingsApi.getModelCheck)
      .mockResolvedValueOnce(detail({ id: 'check-run', state: 'running', cases: [] }))
      .mockResolvedValue(
        detail({
          id: 'check-run',
          state: 'passed',
          passed: 8,
          runs: 8,
          total_cost: 0.42,
          cases: [reportedCase('s2d-by-squad-aug-overall', null, 'S2D answer.')],
        }),
      )
    render(<ModelCheckPanel onCheckFinished={onCheckFinished} />)
    await settle()
    expect(onCheckFinished).not.toHaveBeenCalled()

    await advance(3000)

    expect(screen.getByText('Passed model check')).toBeInTheDocument()
    expect(screen.getByText('Total cost $0.42.')).toBeInTheDocument()
    expect(screen.getByText(/Automatic checks don't recompute ratios or counts/)).toBeInTheDocument()
    expect(onCheckFinished).toHaveBeenCalledTimes(1)
  })

  it('shows a failed verdict with the case title, the failed check and the answers', async () => {
    const user = userEvent.setup()
    vi.mocked(workspaceSettingsApi.listModelChecks).mockResolvedValue([
      summary({
        id: 'check-failed',
        state: 'failed',
        verdict: 'failed at s2d-by-squad-aug-overall: wrong numbers',
      }),
    ])
    vi.mocked(workspaceSettingsApi.getModelCheck).mockResolvedValue(
      detail({
        id: 'check-failed',
        state: 'failed',
        verdict: 'failed at s2d-by-squad-aug-overall: wrong numbers',
        total_cost: 0.42,
        cases: [reportedCase('s2d-by-squad-aug-overall', 'result_matches_reference', 'EtchBI S2D answer text.')],
      }),
    )
    render(<ModelCheckPanel onCheckFinished={vi.fn()} />)

    expect(
      await screen.findByText('Failed at August S2D by squad: wrong numbers'),
    ).toBeInTheDocument()
    expect(screen.getByText('August S2D by squad')).toBeInTheDocument()
    expect(screen.getByText('EtchBI: Failed')).toBeInTheDocument()
    expect(screen.getByText('Failed: Numbers match')).toBeInTheDocument()
    expect(screen.getByText('EtchBI S2D answer text.')).toBeInTheDocument()

    await user.click(screen.getByText('Read the answers'))
    expect(screen.getByText('Control answer text.')).toBeInTheDocument()
  })

  it('shows an error check with its reason', async () => {
    vi.mocked(workspaceSettingsApi.listModelChecks).mockResolvedValue([
      summary({ id: 'check-error', state: 'error', reason: 'The gateway timed out.' }),
    ])
    vi.mocked(workspaceSettingsApi.getModelCheck).mockResolvedValue(
      detail({ id: 'check-error', state: 'error', reason: 'The gateway timed out.' }),
    )
    render(<ModelCheckPanel onCheckFinished={vi.fn()} />)

    expect(await screen.findByText('Model check error')).toBeInTheDocument()
    expect(screen.getByText('The gateway timed out.')).toBeInTheDocument()
  })

  it('cancels a running check and reports the finished state', async () => {
    const user = userEvent.setup()
    const onCheckFinished = vi.fn()
    vi.mocked(workspaceSettingsApi.listModelChecks).mockResolvedValue([
      summary({ id: 'check-run', state: 'running' }),
    ])
    vi.mocked(workspaceSettingsApi.getModelCheck).mockResolvedValue(
      detail({ id: 'check-run', state: 'running', cases: [] }),
    )
    render(<ModelCheckPanel onCheckFinished={onCheckFinished} />)

    await user.click(await screen.findByRole('button', { name: 'Cancel check' }))

    expect(workspaceSettingsApi.cancelModelCheck).toHaveBeenCalledWith('check-run')
    expect(await screen.findByText('Model check cancelled')).toBeInTheDocument()
    expect(screen.getByText('Cancelled by admin@acme.com.')).toBeInTheDocument()
    expect(onCheckFinished).toHaveBeenCalledTimes(1)
  })

  it('shows a 409 when the check can no longer be cancelled', async () => {
    const user = userEvent.setup()
    vi.mocked(workspaceSettingsApi.listModelChecks).mockResolvedValue([
      summary({ id: 'check-run', state: 'running' }),
    ])
    vi.mocked(workspaceSettingsApi.getModelCheck).mockResolvedValue(
      detail({ id: 'check-run', state: 'running', cases: [] }),
    )
    vi.mocked(workspaceSettingsApi.cancelModelCheck).mockRejectedValue(
      apiError(409, 'This check is not queued or running.'),
    )
    render(<ModelCheckPanel onCheckFinished={vi.fn()} />)

    await user.click(await screen.findByRole('button', { name: 'Cancel check' }))

    expect(await screen.findByText('This check is not queued or running.')).toBeInTheDocument()
    expect(screen.getAllByText('Running').length).toBeGreaterThan(0)
  })

  it('lists earlier checks, excluding the latest, and opens one on click', async () => {
    const user = userEvent.setup()
    vi.mocked(workspaceSettingsApi.listModelChecks).mockResolvedValue([
      summary({ id: 'latest', state: 'passed', total_cost: 0.42 }),
      summary({
        id: 'older',
        state: 'failed',
        verdict: 'failed at weekly-revenue-aug-total: wrong numbers',
        model_id: 'gpt-6.1',
        is_current_config: false,
        total_cost: 0.3,
      }),
    ])
    vi.mocked(workspaceSettingsApi.getModelCheck).mockImplementation(async (checkId: string) =>
      checkId === 'older'
        ? detail({
            id: 'older',
            state: 'failed',
            verdict: 'failed at weekly-revenue-aug-total: wrong numbers',
            model_id: 'gpt-6.1',
            is_current_config: false,
            cases: [reportedCase('weekly-revenue-aug-total', 'result_matches_reference', 'Older answer.')],
          })
        : detail({ id: 'latest', state: 'passed', total_cost: 0.42 }),
    )
    render(<ModelCheckPanel onCheckFinished={vi.fn()} />)

    expect(await screen.findByText('Passed model check')).toBeInTheDocument()
    expect(screen.getByText('Earlier model')).toBeInTheDocument()

    await user.click(
      screen.getByRole('button', { name: /Failed at Weekly revenue, August total: wrong numbers/ }),
    )

    expect(await screen.findByText('Older answer.')).toBeInTheDocument()
    expect(screen.getByText(/ran on an earlier model configuration/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Back to latest' })).toBeInTheDocument()
  })
})
