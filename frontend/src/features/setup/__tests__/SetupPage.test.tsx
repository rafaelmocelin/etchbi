import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import type { AuthSession } from '@/features/auth/api'
import { listDashboards, type Dashboard } from '@/features/dashboards/api'
import { listDatasets, type DatasetListItem } from '@/features/datasets/api'
import { SetupPage } from '@/features/setup/SetupPage'
import { SetupApiError, createSetup, getSetupStatus } from '@/features/setup/api'
import {
  getModelProvider,
  testModelProvider,
  updateModelProvider,
  type ModelProviderResponse,
} from '@/features/workspace-settings/api'

vi.mock('@/features/datasets/api', () => ({ listDatasets: vi.fn() }))
vi.mock('@/features/dashboards/api', () => ({ listDashboards: vi.fn() }))

vi.mock('@/features/setup/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/setup/api')>()),
  getSetupStatus: vi.fn(),
  createSetup: vi.fn(),
}))

vi.mock('@/features/workspace-settings/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/workspace-settings/api')>()),
  getModelProvider: vi.fn(),
  updateModelProvider: vi.fn(),
  testModelProvider: vi.fn(),
}))

const SESSION: AuthSession = {
  user_id: 'user-1',
  workspace_id: 'workspace-1',
  workspace_name: 'Acme Analytics',
  user_email: 'ada@example.com',
  role: 'admin',
  capabilities: ['manage_workspace'],
  capabilities_version: 'v1',
}

const PASSWORD = 'correct horse battery'

function providerResponse(overrides: Partial<ModelProviderResponse> = {}): ModelProviderResponse {
  return {
    source: 'install',
    locked: false,
    kind: 'openai_compatible',
    preset: 'openai',
    base_url: 'https://api.openai.com/v1',
    region: null,
    auth_mode: 'api_key',
    model_id: 'gpt-test',
    reasoning_effort: null,
    max_output_tokens: 32768,
    strict_tools: true,
    cache_points: false,
    prices: { input_per_mtok: null, cached_input_per_mtok: null, output_per_mtok: null },
    has_secret: false,
    version: null,
    updated_at: null,
    updated_by_email: null,
    label: 'not_verified',
    label_evidence: null,
    data_flow: '',
    ...overrides,
  }
}

function renderSetup(onLogin = vi.fn()) {
  return render(
    <MemoryRouter initialEntries={['/setup']}>
      <Routes>
        <Route path="/setup" element={<SetupPage onLogin={onLogin} />} />
        <Route path="/login" element={<div aria-label="Login stub" />} />
        <Route path="/datasets/starter/reports/sample" element={<div aria-label="Report stub" />} />
        <Route path="/datasets" element={<div aria-label="Datasets stub" />} />
      </Routes>
    </MemoryRouter>,
  )
}

async function fillAccountForm({
  password = PASSWORD,
  confirmPassword = PASSWORD,
}: { password?: string; confirmPassword?: string } = {}) {
  await userEvent.type(screen.getByLabelText('Workspace name'), 'Acme Analytics')
  await userEvent.type(screen.getByLabelText('Your name'), 'Ada Admin')
  await userEvent.type(screen.getByLabelText('Email'), 'ada@example.com')
  await userEvent.type(screen.getByLabelText('Password'), password)
  await userEvent.type(screen.getByLabelText('Confirm password'), confirmPassword)
}

async function submitAccountForm() {
  await userEvent.click(screen.getByRole('button', { name: 'Create admin account' }))
}

describe('SetupPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(getSetupStatus).mockResolvedValue({ needs_setup: true })
    vi.mocked(getModelProvider).mockResolvedValue(providerResponse())
    vi.mocked(listDatasets).mockResolvedValue([
      { id: 'unrelated', table_name: 'daily_kpis' } as DatasetListItem,
      { id: 'starter', is_starter: true } as DatasetListItem,
    ])
    vi.mocked(listDashboards).mockResolvedValue([
      { id: 'another', dataset_id: 'starter', title: 'Other report' } as Dashboard,
      { id: 'sample', dataset_id: 'starter', title: 'Sample performance report' } as Dashboard,
    ])
  })

  describe('status check', () => {
    it('leaves for login when setup is already done', async () => {
      vi.mocked(getSetupStatus).mockResolvedValue({ needs_setup: false })

      renderSetup()

      expect(await screen.findByLabelText('Login stub')).toBeInTheDocument()
      expect(createSetup).not.toHaveBeenCalled()
    })

    it('stays on the form when the status check fails', async () => {
      vi.mocked(getSetupStatus).mockRejectedValue(new Error('offline'))

      renderSetup()

      await waitFor(() => expect(getSetupStatus).toHaveBeenCalledTimes(1))
      await act(async () => {})
      expect(screen.getByRole('heading', { name: 'Set up EtchBI' })).toBeInTheDocument()
      expect(screen.queryByLabelText('Login stub')).not.toBeInTheDocument()
    })
  })

  describe('account step', () => {
    it('asks for every field when submitted empty, and sends nothing', async () => {
      renderSetup()

      await submitAccountForm()

      expect(screen.getByText('Enter a workspace name.')).toBeInTheDocument()
      expect(screen.getByText('Enter your name.')).toBeInTheDocument()
      expect(screen.getByText('Enter an email address.')).toBeInTheDocument()
      expect(screen.getByText('Enter a password.')).toBeInTheDocument()
      expect(screen.getByText('Enter the password again.')).toBeInTheDocument()
      expect(createSetup).not.toHaveBeenCalled()
    })

    it('rejects a password under 12 characters before sending', async () => {
      renderSetup()

      await fillAccountForm({ password: 'short', confirmPassword: 'short' })
      await submitAccountForm()

      expect(screen.getByText('Use at least 12 characters for the password.')).toBeInTheDocument()
      expect(createSetup).not.toHaveBeenCalled()
    })

    it('states the rule before entry and counts an emoji as one character', async () => {
      renderSetup()

      expect(screen.getByLabelText('Password')).toHaveAccessibleDescription(
        'At least 12 characters.',
      )
      const elevenKeys = '🔑'.repeat(11)
      await fillAccountForm({ password: elevenKeys, confirmPassword: elevenKeys })
      await submitAccountForm()

      expect(screen.getByLabelText('Password')).toHaveAccessibleDescription(
        'Use at least 12 characters for the password.',
      )
      expect(createSetup).not.toHaveBeenCalled()
    })

    it('does not show server text that repeats the password, and keeps the form', async () => {
      vi.mocked(createSetup).mockRejectedValue(new SetupApiError(422, `Rejected: ${PASSWORD}`))
      renderSetup()

      await fillAccountForm()
      await submitAccountForm()

      expect(await screen.findByRole('alert')).toHaveTextContent('Check the fields and try again.')
      expect(screen.queryByText(PASSWORD, { exact: false })).not.toBeInTheDocument()
      expect(screen.getByLabelText('Password')).toHaveValue(PASSWORD)
      expect(screen.getByLabelText('Email')).toHaveValue('ada@example.com')
    })

    it('rejects a confirmation that does not match before sending', async () => {
      renderSetup()

      await fillAccountForm({ confirmPassword: 'correct horse batterz' })
      await submitAccountForm()

      expect(screen.getByText("The passwords don't match.")).toBeInTheDocument()
      expect(createSetup).not.toHaveBeenCalled()
    })

    it('shows the server text on a 409 and stays on the account step', async () => {
      vi.mocked(createSetup).mockRejectedValue(
        new SetupApiError(409, 'EtchBI is already set up.'),
      )
      renderSetup()

      await fillAccountForm()
      await submitAccountForm()

      expect(await screen.findByText('EtchBI is already set up.')).toBeInTheDocument()
      expect(screen.getByRole('heading', { name: 'Set up EtchBI' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Create admin account' })).toBeEnabled()
    })

    it('shows the server text on a 422', async () => {
      vi.mocked(createSetup).mockRejectedValue(
        new SetupApiError(422, 'Enter a valid email address.'),
      )
      renderSetup()

      await fillAccountForm()
      await submitAccountForm()

      expect(await screen.findByText('Enter a valid email address.')).toBeInTheDocument()
    })

    it('shows plain copy when a create fails with no server text', async () => {
      vi.mocked(createSetup).mockRejectedValue(new TypeError('Failed to fetch'))
      renderSetup()

      await fillAccountForm()
      await submitAccountForm()

      expect(
        await screen.findByText("Couldn't create the admin account. Try again."),
      ).toBeInTheDocument()
    })

    it('signs in with the new session and moves to the model step', async () => {
      vi.mocked(createSetup).mockResolvedValue(SESSION)
      const onLogin = vi.fn()
      renderSetup(onLogin)

      await fillAccountForm()
      await submitAccountForm()

      expect(
        await screen.findByRole('heading', { name: 'Connect a model' }),
      ).toBeInTheDocument()
      expect(createSetup).toHaveBeenCalledWith({
        workspace_name: 'Acme Analytics',
        display_name: 'Ada Admin',
        email: 'ada@example.com',
        password: PASSWORD,
      })
      expect(onLogin).toHaveBeenCalledWith(SESSION)
    })
  })

  describe('model step', () => {
    async function reachModelStep() {
      vi.mocked(createSetup).mockResolvedValue(SESSION)
      renderSetup()
      await fillAccountForm()
      await submitAccountForm()
      await screen.findByRole('heading', { name: 'Connect a model' })
    }

    it('is skipped when the workspace already has a usable provider', async () => {
      vi.mocked(createSetup).mockResolvedValue(SESSION)
      vi.mocked(getModelProvider).mockResolvedValue(providerResponse({ has_secret: true }))
      renderSetup()

      await fillAccountForm()
      await submitAccountForm()

      expect(await screen.findByLabelText('Report stub')).toBeInTheDocument()
      expect(screen.queryByRole('heading', { name: 'Connect a model' })).not.toBeInTheDocument()
    })

    it('explains in one sentence that EtchBI uses the visitor’s own model key', async () => {
      await reachModelStep()

      expect(
        screen.getByText(
          'EtchBI uses your own model key, which never leaves this install except to call your model provider.',
        ),
      ).toBeInTheDocument()
    })

    it('opens the sample Report with Set up later', async () => {
      await reachModelStep()

      await userEvent.click(screen.getByRole('button', { name: 'Set up later' }))

      expect(await screen.findByLabelText('Report stub')).toBeInTheDocument()
      expect(listDatasets).toHaveBeenCalledWith(SESSION.workspace_id)
      expect(listDashboards).toHaveBeenCalledWith(SESSION.workspace_id, 'starter')
      expect(updateModelProvider).not.toHaveBeenCalled()
    })

    it('saves the model through the shared form and opens the sample Report', async () => {
      vi.mocked(updateModelProvider).mockResolvedValue(providerResponse({ has_secret: true }))
      await reachModelStep()

      expect(screen.getByRole('combobox', { name: 'Provider' })).toHaveTextContent('Select a provider')
      expect(screen.getByRole('button', { name: 'Save model' })).toBeDisabled()
      await userEvent.click(screen.getByRole('combobox', { name: 'Provider' }))
      await userEvent.click(screen.getByRole('option', { name: 'Opper' }))
      expect(screen.getByLabelText('Model ID')).toHaveValue('')
      await userEvent.type(screen.getByLabelText('Model ID'), 'test-provider/model-id')
      await userEvent.type(screen.getByLabelText('API key'), 'sk-test-key')
      await userEvent.click(screen.getByRole('button', { name: 'Save model' }))

      expect(await screen.findByLabelText('Report stub')).toBeInTheDocument()
      expect(updateModelProvider).toHaveBeenCalledWith(
        expect.objectContaining({ kind: 'openai_compatible', secret: 'sk-test-key' }),
      )
      expect(testModelProvider).not.toHaveBeenCalled()
    })

    it.each(['no starter', 'no report', 'dataset error', 'report error'])(
      'falls back to datasets on %s',
      async (scenario) => {
        if (scenario === 'no starter') vi.mocked(listDatasets).mockResolvedValue([])
        if (scenario === 'no report') vi.mocked(listDashboards).mockResolvedValue([])
        if (scenario === 'dataset error') vi.mocked(listDatasets).mockRejectedValue(new Error())
        if (scenario === 'report error') vi.mocked(listDashboards).mockRejectedValue(new Error())
        await reachModelStep()
        await userEvent.click(screen.getByRole('button', { name: 'Set up later' }))
        expect(await screen.findByLabelText('Datasets stub')).toBeInTheDocument()
      },
    )

    it('stops waiting and ignores a late starter lookup', async () => {
      let resolve!: (datasets: DatasetListItem[]) => void
      vi.mocked(listDatasets).mockReturnValue(new Promise((done) => { resolve = done }))
      await reachModelStep()
      vi.useFakeTimers()
      try {
        fireEvent.click(screen.getByRole('button', { name: 'Set up later' }))
        await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
        expect(screen.getByLabelText('Datasets stub')).toBeInTheDocument()
        await act(async () => resolve([{ id: 'starter', is_starter: true } as DatasetListItem]))
        expect(listDashboards).not.toHaveBeenCalled()
      } finally {
        vi.useRealTimers()
      }
    })

    it('still offers a way past the step when the provider cannot be read', async () => {
      vi.mocked(createSetup).mockResolvedValue(SESSION)
      vi.mocked(getModelProvider).mockRejectedValue(new Error('unreadable'))
      vi.mocked(listDatasets).mockResolvedValue([])
      renderSetup()

      await fillAccountForm()
      await submitAccountForm()

      expect(
        await screen.findByRole('heading', { name: 'Connect a model' }),
      ).toBeInTheDocument()
      expect(screen.getByText(/couldn't load the model settings/i)).toBeInTheDocument()
      await userEvent.click(screen.getByRole('button', { name: 'Set up later' }))
      expect(await screen.findByLabelText('Datasets stub')).toBeInTheDocument()
    })
  })
})
