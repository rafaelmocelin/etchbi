import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { AccessTab } from '@/features/dataset-settings/components/AccessTab'
import * as datasetSettingsApi from '@/features/dataset-settings/api'
import type { DatasetAccessMember } from '@/features/dataset-settings/api'

vi.mock('@/features/dataset-settings/api', async () => {
  const actual = await vi.importActual<
    typeof import('@/features/dataset-settings/api')
  >('@/features/dataset-settings/api')

  return {
    ...actual,
    listDatasetAccess: vi.fn(),
    setDatasetAccess: vi.fn(),
    revokeDatasetAccess: vi.fn(),
  }
})

const adminDataset = {
  id: 'dataset-1',
  workspace_id: 'workspace-1',
  connection_id: 'connection-1',
  schema_name: 'sales',
  table_name: 'orders',
  kind: 'table' as const,
  profiling: {},
  semantic_layer: {},
  quality_score: 8,
  starter_questions: [],
  schema_version: 'v1',
  configurator_state: 'ready',
  can_view_trace: true,
  can_edit_semantic_layer: true,
  can_chat: true,
  can_manage_access: true,
  dataset_refresh_paused: false,
}

const memberOne: DatasetAccessMember = {
  id: 'member-1',
  email: 'member@example.com',
  display_name: 'Member User',
  role: 'member',
  can_view: false,
  can_chat: false,
}

const viewerOne: DatasetAccessMember = {
  id: 'viewer-1',
  email: 'viewer@example.com',
  display_name: 'Viewer User',
  role: 'viewer',
  can_view: true,
  can_chat: false,
}

describe('AccessTab', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(datasetSettingsApi.listDatasetAccess).mockResolvedValue([memberOne, viewerOne])
  })

  it('loads the admin member-access table and disables + locks a viewer chat toggle', async () => {
    render(<AccessTab dataset={adminDataset} />)

    expect(await screen.findByText('Member access')).toBeInTheDocument()
    expect(screen.getByText(/Members with view access can read dataset conversations/)).toHaveTextContent(
      'Only report editors can read the conversation used to build a report.',
    )
    expect(await screen.findByText('Member User')).toBeInTheDocument()

    const chatSwitch = screen.getByRole('switch', {
      name: 'Chat access for viewer@example.com',
    })
    expect(chatSwitch).toBeDisabled()
    expect(chatSwitch).toHaveAttribute('data-lock', '1')
  })

  it('turning View on writes through immediately with no Save button', async () => {
    vi.mocked(datasetSettingsApi.setDatasetAccess).mockResolvedValue({
      ...memberOne,
      can_view: true,
      can_chat: false,
    })

    render(<AccessTab dataset={adminDataset} />)
    await screen.findByText('Member User')

    expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()

    const viewSwitch = screen.getByRole('switch', { name: 'View access for member@example.com' })
    expect(viewSwitch).toHaveAttribute('aria-checked', 'false')

    await userEvent.click(viewSwitch)

    await waitFor(() => {
      expect(datasetSettingsApi.setDatasetAccess).toHaveBeenCalledWith('dataset-1', 'member-1', {
        can_view: true,
        can_chat: false,
      })
    })
    expect(viewSwitch).toHaveAttribute('aria-checked', 'true')
  })

  it('turning View off revokes access immediately with no Revoke button', async () => {
    vi.mocked(datasetSettingsApi.revokeDatasetAccess).mockResolvedValue(undefined)

    render(<AccessTab dataset={adminDataset} />)
    await screen.findByText('Viewer User')

    expect(screen.queryByRole('button', { name: 'Revoke' })).not.toBeInTheDocument()

    const viewSwitch = screen.getByRole('switch', { name: 'View access for viewer@example.com' })
    expect(viewSwitch).toHaveAttribute('aria-checked', 'true')

    await userEvent.click(viewSwitch)

    await waitFor(() => {
      expect(datasetSettingsApi.revokeDatasetAccess).toHaveBeenCalledWith('dataset-1', 'viewer-1')
    })
    expect(viewSwitch).toHaveAttribute('aria-checked', 'false')
    // Chat must also fall back to off — a member can never chat without view.
    expect(
      screen.getByRole('switch', { name: 'Chat access for viewer@example.com' }),
    ).toHaveAttribute('aria-checked', 'false')
  })

  it('turning Chat on implies View on', async () => {
    vi.mocked(datasetSettingsApi.setDatasetAccess).mockResolvedValue({
      ...memberOne,
      can_view: true,
      can_chat: true,
    })

    render(<AccessTab dataset={adminDataset} />)
    await screen.findByText('Member User')

    const chatSwitch = screen.getByRole('switch', { name: 'Chat access for member@example.com' })
    await userEvent.click(chatSwitch)

    await waitFor(() => {
      expect(datasetSettingsApi.setDatasetAccess).toHaveBeenCalledWith('dataset-1', 'member-1', {
        can_view: true,
        can_chat: true,
      })
    })
    expect(chatSwitch).toHaveAttribute('aria-checked', 'true')
    expect(
      screen.getByRole('switch', { name: 'View access for member@example.com' }),
    ).toHaveAttribute('aria-checked', 'true')
  })

  it('a failed write rolls back the optimistic toggle and surfaces the error', async () => {
    let rejectWrite: (reason: unknown) => void = () => {}
    const pendingWrite = new Promise<DatasetAccessMember>((_resolve, reject) => {
      rejectWrite = reject
    })
    vi.mocked(datasetSettingsApi.setDatasetAccess).mockReturnValue(pendingWrite)

    render(<AccessTab dataset={adminDataset} />)
    await screen.findByText('Member User')

    const viewSwitch = screen.getByRole('switch', { name: 'View access for member@example.com' })
    expect(viewSwitch).toHaveAttribute('aria-checked', 'false')

    await userEvent.click(viewSwitch)

    // Optimistic: the switch flips before the network call resolves.
    expect(viewSwitch).toHaveAttribute('aria-checked', 'true')

    rejectWrite(new Error('Network unavailable'))

    await waitFor(() => {
      expect(viewSwitch).toHaveAttribute('aria-checked', 'false')
    })
    expect(await screen.findByText('Network unavailable')).toBeInTheDocument()
  })

  it("does not call the API when a viewer's locked Chat toggle is clicked", async () => {
    render(<AccessTab dataset={adminDataset} />)
    await screen.findByText('Viewer User')

    const chatSwitch = screen.getByRole('switch', {
      name: 'Chat access for viewer@example.com',
    })
    await userEvent.click(chatSwitch)

    expect(datasetSettingsApi.setDatasetAccess).not.toHaveBeenCalled()
    expect(datasetSettingsApi.revokeDatasetAccess).not.toHaveBeenCalled()
  })

  it('renders the automatic-refresh row as a non-interactive status indicator', async () => {
    const { container, rerender } = render(
      <AccessTab dataset={{ ...adminDataset, dataset_refresh_paused: false }} />,
    )
    await screen.findByText('Member User')

    expect(screen.getByText('Automatic refresh')).toBeInTheDocument()
    expect(screen.getByText('Active')).toBeInTheDocument()
    expect(
      screen.getByText('Drift detection runs on schedule; Kept Answers refresh on their cadence.'),
    ).toBeInTheDocument()

    const activeIndicator = container.querySelector('.ds-switch[aria-hidden="true"]')
    expect(activeIndicator).not.toBeNull()
    expect(activeIndicator?.tagName).toBe('SPAN')
    expect(activeIndicator).toHaveAttribute('data-on', '1')
    expect(activeIndicator).not.toHaveAttribute('role')
    expect(screen.queryByRole('button', { name: /refresh/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('switch', { name: /refresh/i })).not.toBeInTheDocument()

    rerender(<AccessTab dataset={{ ...adminDataset, dataset_refresh_paused: true }} />)

    expect(screen.getByText('Paused')).toBeInTheDocument()
    expect(
      screen.getByText('Drift detection and Kept Answer refresh are paused for this Dataset.'),
    ).toBeInTheDocument()
    const pausedIndicator = container.querySelector('.ds-switch[aria-hidden="true"]')
    expect(pausedIndicator).toHaveAttribute('data-on', '0')
  })

  it('shows the empty-members state when there are no non-admin members', async () => {
    vi.mocked(datasetSettingsApi.listDatasetAccess).mockResolvedValue([])

    render(<AccessTab dataset={adminDataset} />)

    expect(await screen.findByText('No non-admin workspace members yet.')).toBeInTheDocument()
  })

  it('keeps non-admins on the read-only capabilities view', () => {
    render(
      <AccessTab
        dataset={{
          ...adminDataset,
          can_manage_access: false,
          can_chat: false,
        }}
      />,
    )

    expect(screen.getByText('What you can do here')).toBeInTheDocument()
    expect(screen.queryByText('Member access')).not.toBeInTheDocument()
    expect(datasetSettingsApi.listDatasetAccess).not.toHaveBeenCalled()
  })
})
