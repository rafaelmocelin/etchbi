import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'

import { WorkspaceSettingsPage } from '@/features/workspace-settings/WorkspaceSettingsPage'
import * as workspaceSettingsApi from '@/features/workspace-settings/api'
import type { CapabilityString } from '@/lib/capabilities'
import * as capabilityContext from '@/lib/useCapabilities'

vi.mock('@/features/workspace-settings/api', async () => {
  const actual = await vi.importActual<
    typeof import('@/features/workspace-settings/api')
  >('@/features/workspace-settings/api')

  return {
    ...actual,
    getWorkspaceSettings: vi.fn(),
    listPendingInvitations: vi.fn(),
    listAuditLog: vi.fn(),
    getAuditLogExportUrl: vi.fn(),
    createInvitation: vi.fn(),
    revokeInvitation: vi.fn(),
    updateWorkspaceMemberRole: vi.fn(),
    revokeWorkspaceMember: vi.fn(),
    patchWorkspaceTagging: vi.fn(),
    getModelProvider: vi.fn(),
    updateModelProvider: vi.fn(),
    resetModelProvider: vi.fn(),
    testModelProvider: vi.fn(),
    listModelChecks: vi.fn(),
    getModelCheck: vi.fn(),
    getModelCheckEstimate: vi.fn(),
    startModelCheck: vi.fn(),
    cancelModelCheck: vi.fn(),
  }
})

vi.mock('@/lib/useCapabilities', () => ({
  useCapabilities: vi.fn(),
}))

function allow(...granted: CapabilityString[]) {
  return {
    hasCapability: (capability: CapabilityString) => granted.includes(capability),
    hasAnyCapability: (capabilities: readonly CapabilityString[]) =>
      capabilities.some((capability) => granted.includes(capability)),
    authorizationVersion: granted.join(','),
  }
}

function installModelConfig(
  overrides: Partial<workspaceSettingsApi.ModelProviderResponse> = {},
): workspaceSettingsApi.ModelProviderResponse {
  return {
    source: 'install',
    locked: false,
    kind: 'openai_compatible',
    preset: 'opper',
    base_url: null,
    region: null,
    auth_mode: 'api_key',
    model_id: 'openai/gpt-6.1-sol',
    reasoning_effort: 'low',
    max_output_tokens: 4096,
    strict_tools: true,
    cache_points: false,
    prices: { input_per_mtok: null, cached_input_per_mtok: null, output_per_mtok: null },
    has_secret: false,
    version: null,
    updated_at: null,
    updated_by_email: null,
    label: 'verified',
    label_evidence: 'shared/model-evidence/gpt-6.1-sol-low-2026-10-13.json',
    data_flow: 'Prompts and query results go to the Opper gateway, which forwards them to the model\'s provider.',
    ...overrides,
  }
}

function savedWorkspaceModel() {
  return installModelConfig({
    source: 'workspace',
    preset: 'openai',
    base_url: 'https://api.openai.com/v1',
    auth_mode: 'api_key',
    model_id: 'gpt-6.1',
    has_secret: true,
    label: 'not_verified',
    updated_at: '2026-10-01T10:00:00Z',
    updated_by_email: 'admin@acme.com',
  })
}

function acmeSettings() {
  return {
    workspace: {
      id: 'workspace-1',
      name: 'Acme Corp',
      slug: 'acme-corp',
      tagging: 'internal',
      created_at: '2026-05-18T10:00:00Z',
    },
    members: [],
  }
}

describe('WorkspaceSettingsPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(
      allow('manage_workspace', 'view_audit_log'),
    )
    vi.mocked(workspaceSettingsApi.listPendingInvitations).mockResolvedValue([])
    vi.mocked(workspaceSettingsApi.listAuditLog).mockResolvedValue({ items: [], next_before_id: null })
    vi.mocked(workspaceSettingsApi.getAuditLogExportUrl).mockReturnValue(
      '/api/workspaces/workspace-1/audit-log/export',
    )
    vi.mocked(workspaceSettingsApi.getModelProvider).mockResolvedValue(installModelConfig())
    vi.mocked(workspaceSettingsApi.listModelChecks).mockResolvedValue([])
  })

  it('uses manage_workspace rather than the current role label for management controls', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [
        {
          id: 'user-1',
          email: 'operator@acme.com',
          display_name: 'Operations User',
          role: 'member',
          joined_at: '2026-05-18T10:00:00Z',
        },
      ],
    })

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByRole('button', { name: /invite member/i })).toBeInTheDocument()
    // Invite is in the header before settings resolve; tagging is not.
    expect(
      await screen.findByRole('group', { name: 'Workspace tagging' }),
    ).toBeInTheDocument()
  })

  it('does not request or advertise the audit log without view_audit_log', async () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allow('manage_workspace'))
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [],
    })

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByRole('heading', { name: 'Acme Corp' })).toBeInTheDocument()
    expect(workspaceSettingsApi.listAuditLog).not.toHaveBeenCalled()
    expect(screen.queryByRole('heading', { name: 'Audit log' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Export CSV' })).not.toBeInTheDocument()
  })

  it('does not refresh retired workspace settings after a member mutation settles', async () => {
    let settleRoleChange!: () => void
    vi.mocked(workspaceSettingsApi.updateWorkspaceMemberRole).mockReturnValue(
      new Promise<workspaceSettingsApi.WorkspaceSettingsMember>((resolve) => {
        settleRoleChange = () => resolve({
          id: 'user-2',
          email: 'member@acme.com',
          display_name: 'Member User',
          role: 'viewer',
          joined_at: '2026-05-19T10:00:00Z',
        })
      }),
    )
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [
        {
          id: 'user-2',
          email: 'member@acme.com',
          display_name: 'Member User',
          role: 'member',
          joined_at: '2026-05-19T10:00:00Z',
        },
      ],
    })
    const page = render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    await userEvent.click(
      await screen.findByRole('combobox', { name: 'Role for member@acme.com' }),
    )
    await userEvent.click(screen.getByRole('option', { name: 'Viewer' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save role for member@acme.com' }))
    expect(workspaceSettingsApi.getWorkspaceSettings).toHaveBeenCalledTimes(1)
    page.unmount()

    settleRoleChange()
    await waitFor(() => {
      expect(workspaceSettingsApi.updateWorkspaceMemberRole).toHaveBeenCalledTimes(1)
    })
    expect(workspaceSettingsApi.getWorkspaceSettings).toHaveBeenCalledTimes(1)
  })

  it('renders workspace identity and member rows from the live api', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [
        {
          id: 'user-1',
          email: 'admin@acme.com',
          display_name: 'Admin User',
          role: 'admin',
          joined_at: '2026-05-18T10:00:00Z',
        },
        {
          id: 'user-2',
          email: 'member@acme.com',
          display_name: 'Member User',
          role: 'member',
          joined_at: '2026-05-19T10:00:00Z',
        },
      ],
    })
    vi.mocked(workspaceSettingsApi.listPendingInvitations).mockResolvedValue([
      {
        id: 'invite-1',
        email: 'pending@acme.com',
        role: 'viewer',
        created_at: '2026-05-20T10:00:00Z',
        expires_at: '2026-06-03T10:00:00Z',
      },
    ])

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Workspace settings page')).toBeInTheDocument()
    // The page shell renders while settings load — await the first
    // data-driven node before asserting synchronously on the rest.
    expect(
      await screen.findByRole('heading', { name: 'Acme Corp' }),
    ).toBeInTheDocument()
    expect(screen.getByText('acme-corp')).toBeInTheDocument()
    expect(screen.getByText('admin@acme.com')).toBeInTheDocument()
    expect(screen.getByText('member@acme.com')).toBeInTheDocument()
    expect(screen.getByText('Admin User')).toBeInTheDocument()
    expect(screen.getByText('Member User')).toBeInTheDocument()
    expect(screen.getByText('admin')).toBeInTheDocument()
    expect(screen.getByText('member')).toBeInTheDocument()
    expect(screen.getByText('pending@acme.com')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /invite member/i })).toBeInTheDocument()
  })

  it('shows a capability-neutral access message when settings return 403', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockRejectedValueOnce(
      new workspaceSettingsApi.WorkspaceSettingsApiError(
        403,
        'PermissionDenied',
        'Missing capability: manage_workspace',
      ),
    )

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(
      await screen.findByText('You do not have access to Workspace settings.'),
    ).toBeInTheDocument()
  })

  it('shows a generic error message for non-403 api failures', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockRejectedValueOnce(
      new workspaceSettingsApi.WorkspaceSettingsApiError(
        500,
        'INTERNAL_ERROR',
        'Internal server error',
      ),
    )

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(
      await screen.findByText('Internal server error'),
    ).toBeInTheDocument()
  })

  it('shows an empty members message when the workspace has no members', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Empty Corp',
        slug: 'empty-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [],
    })

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText('Empty Corp')).toBeInTheDocument()
    expect(screen.getByText('No workspace members found.')).toBeInTheDocument()
  })

  it('shows a loading state before api response', () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockReturnValue(
      new Promise(() => {/* never resolves */}),
    )

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(screen.getByText('Loading workspace settings...')).toBeInTheDocument()
    expect(screen.getByText('Loading members...')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Invite member' })).toBeDisabled()
  })

  describe('member invitations', () => {
    const invitation: workspaceSettingsApi.CreatedInvitation = {
      id: 'invite-1',
      email: 'invitee@example.com',
      role: 'member',
      created_at: '2026-05-20T10:00:00Z',
      expires_at: '2026-05-27T10:00:00Z',
      invite_url: 'http://testserver/accept-invite?token=abc123',
    }
    const next = {
      ...invitation,
      id: 'invite-2',
      email: 'second@example.com',
      invite_url: 'http://testserver/accept-invite?token=second',
    }
    let user: ReturnType<typeof userEvent.setup>

    function deferred<T>() {
      let resolve!: (value: T) => void
      let reject!: (reason: Error) => void
      const promise = new Promise<T>((accept, fail) => {
        resolve = accept
        reject = fail
      })
      return { promise, resolve, reject }
    }

    const button = (name: string) => screen.getByRole('button', { name })
    const email = () => screen.getByLabelText<HTMLInputElement>('Invitee email')
    const submit = async (address: string) => {
      await user.type(email(), address)
      await user.click(button('Create invite link'))
    }

    beforeEach(async () => {
      user = userEvent.setup()
      vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue(acmeSettings())
      vi.mocked(workspaceSettingsApi.createInvitation).mockResolvedValue(invitation)
      render(<MemoryRouter><WorkspaceSettingsPage /></MemoryRouter>)
      await screen.findByText('No pending invitations.')
      await user.click(button('Invite member'))
    })

    function expectFreshForm() {
      expect(email()).toHaveValue('')
      expect(screen.getByRole('combobox', { name: 'Workspace role' })).toHaveTextContent('Member')
      expect(screen.getByRole('combobox', { name: 'Expires in' })).toHaveTextContent('7 days')
      expect(button('Create invite link')).toBeEnabled()
      expect(screen.queryByLabelText('Invite link')).not.toBeInTheDocument()
    }

    it.each(['Cancel', 'Close', 'Escape'])('discards the address, Admin role and expiry on %s', async (action) => {
      await user.type(email(), invitation.email)
      await user.click(screen.getByRole('combobox', { name: 'Workspace role' }))
      await user.click(screen.getByRole('option', { name: 'Admin' }))
      await user.click(screen.getByRole('combobox', { name: 'Expires in' }))
      await user.click(screen.getByRole('option', { name: '30 days' }))
      if (action === 'Escape') await user.keyboard('{Escape}')
      else await user.click(button(action))

      await user.click(button('Invite member'))
      expectFreshForm()
      expect(workspaceSettingsApi.createInvitation).not.toHaveBeenCalled()
    })

    it('copies the current link and starts fresh after Done', async () => {
      const writeText = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined)
      await submit(invitation.email)
      expect(screen.getByLabelText('Invite link')).toHaveValue(invitation.invite_url)
      expect(screen.getAllByText(invitation.email)).toHaveLength(2)
      await user.click(button('Copy invite link'))
      expect(workspaceSettingsApi.createInvitation).toHaveBeenCalledWith({
        email: invitation.email, role: 'member', expires_in_days: 7,
      })
      expect(writeText).toHaveBeenCalledWith(invitation.invite_url)

      await user.click(button('Done'))
      expect(screen.getAllByText(invitation.email)).toHaveLength(1)
      await user.click(button('Invite member'))
      expectFreshForm()
    })

    it('keeps a late success revocable exactly once without replacing the next draft', async () => {
      const older = deferred<workspaceSettingsApi.CreatedInvitation>()
      vi.mocked(workspaceSettingsApi.createInvitation).mockReturnValueOnce(older.promise)
      await submit(invitation.email)
      await user.click(button('Close'))
      await user.click(button('Invite member'))
      await user.type(email(), next.email)
      await user.click(screen.getByRole('combobox', { name: 'Workspace role' }))
      await user.click(screen.getByRole('option', { name: 'Viewer' }))

      await act(async () => older.resolve(invitation))
      expect(email()).toHaveValue(next.email)
      expect(screen.getByRole('combobox', { name: 'Workspace role' })).toHaveTextContent('Viewer')
      expect(screen.queryByLabelText('Invite link')).not.toBeInTheDocument()
      await user.click(button('Cancel'))
      expect(screen.getAllByText(invitation.email)).toHaveLength(1)
      await user.click(button(`Revoke ${invitation.email}`))
      expect(workspaceSettingsApi.revokeInvitation).toHaveBeenCalledWith(invitation.id)
      expect(screen.getByText('No pending invitations.')).toBeInTheDocument()
    })

    it('preserves the newest copy target when successful responses arrive out of order', async () => {
      const older = deferred<workspaceSettingsApi.CreatedInvitation>()
      vi.mocked(workspaceSettingsApi.createInvitation)
        .mockReturnValueOnce(older.promise)
        .mockResolvedValueOnce(next)
      await submit(invitation.email)
      await user.keyboard('{Escape}')
      await user.click(button('Invite member'))
      await submit(next.email)
      await act(async () => older.resolve(invitation))

      expect(screen.getByLabelText('Invite link')).toHaveValue(next.invite_url)
      await user.click(button('Copy invite link'))
      expect(await navigator.clipboard.readText()).toBe(next.invite_url)
      await user.click(button('Done'))
      expect(screen.getAllByText(invitation.email)).toHaveLength(1)
      expect(screen.getAllByText(next.email)).toHaveLength(1)
    })

    it('ignores a late error without re-enabling the new request', async () => {
      const older = deferred<workspaceSettingsApi.CreatedInvitation>()
      const newer = deferred<workspaceSettingsApi.CreatedInvitation>()
      vi.mocked(workspaceSettingsApi.createInvitation)
        .mockReturnValueOnce(older.promise)
        .mockReturnValueOnce(newer.promise)
      await submit(invitation.email)
      await user.click(button('Close'))
      await user.click(button('Invite member'))
      await submit(next.email)
      await act(async () => older.reject(new Error('Previous request failed')))

      expect(screen.queryByText('Previous request failed')).not.toBeInTheDocument()
      expect(button('Creating...')).toBeDisabled()
      await act(async () => newer.resolve(next))
      expect(screen.getByLabelText('Invite link')).toHaveValue(next.invite_url)
      await user.click(button('Done'))
      expect(screen.queryByText(invitation.email)).not.toBeInTheDocument()
    })

    it('prevents duplicate submits and explains that dismissal leaves the request running', async () => {
      const pending = deferred<workspaceSettingsApi.CreatedInvitation>()
      vi.mocked(workspaceSettingsApi.createInvitation).mockReturnValue(pending.promise)
      await submit(invitation.email)
      fireEvent.submit(email().form!)
      expect(workspaceSettingsApi.createInvitation).toHaveBeenCalledTimes(1)
      expect(email()).toBeDisabled()
      expect(screen.getByRole('combobox', { name: 'Workspace role' })).toBeDisabled()
      expect(screen.getByRole('combobox', { name: 'Expires in' })).toBeDisabled()
      expect(screen.getByRole('dialog')).toHaveAccessibleDescription(/revoke the invitation/i)
      await user.click(button('Dismiss'))
      await user.click(button('Invite member'))
      expectFreshForm()
      await act(async () => pending.resolve(invitation))
      expectFreshForm()
    })

    it('keeps each copy operation local to its own link', async () => {
      const firstCopy = deferred<void>()
      const secondCopy = deferred<void>()
      const copy = vi.spyOn(navigator.clipboard, 'writeText')
        .mockReturnValueOnce(firstCopy.promise)
        .mockReturnValueOnce(secondCopy.promise)
      vi.mocked(workspaceSettingsApi.createInvitation)
        .mockResolvedValueOnce(invitation)
        .mockResolvedValueOnce(next)
      await submit(invitation.email)
      await user.click(button('Copy invite link'))
      await user.click(button('Close'))
      await user.click(button('Invite member'))
      await submit(next.email)
      await user.click(button('Copy invite link'))
      await act(async () => firstCopy.reject(new Error('Clipboard access denied')))
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
      expect(button('Copying...')).toBeDisabled()
      await act(async () => secondCopy.resolve())
      expect(button('Copy invite link')).toBeEnabled()
      expect(copy.mock.calls).toEqual([[invitation.invite_url], [next.invite_url]])
    })

    it('keeps the link available for manual copy when clipboard access is denied', async () => {
      const copy = vi.spyOn(navigator.clipboard, 'writeText')
        .mockRejectedValueOnce(new Error('Clipboard access denied'))
        .mockResolvedValueOnce(undefined)
      await submit(invitation.email)
      await user.click(button('Copy invite link'))
      expect(screen.getByRole('alert')).toHaveTextContent(/copy it manually/i)
      expect(screen.getByLabelText('Invite link')).toHaveValue(invitation.invite_url)
      await user.click(button('Copy invite link'))
      expect(copy).toHaveBeenLastCalledWith(invitation.invite_url)
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    })

    it('allows retry on a current error and clears it on dismissal', async () => {
      vi.mocked(workspaceSettingsApi.createInvitation)
        .mockRejectedValueOnce(new Error('Try a different address'))
      await submit(invitation.email)
      expect(screen.getByText('Try a different address')).toBeInTheDocument()
      expect(email()).toHaveValue(invitation.email)
      expect(button('Create invite link')).toBeEnabled()
      await user.click(button('Cancel'))
      await user.click(button('Invite member'))
      expect(screen.queryByText('Try a different address')).not.toBeInTheDocument()
      expectFreshForm()
    })
  })

  it('revokes a pending invitation from the list', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [],
    })
    vi.mocked(workspaceSettingsApi.listPendingInvitations).mockResolvedValue([
      {
        id: 'invite-1',
        email: 'pending@acme.com',
        role: 'viewer',
        created_at: '2026-05-20T10:00:00Z',
        expires_at: '2026-06-03T10:00:00Z',
      },
    ])
    vi.mocked(workspaceSettingsApi.revokeInvitation).mockResolvedValue(undefined)

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText('pending@acme.com')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /revoke pending@acme.com/i }))

    await waitFor(() => {
      expect(workspaceSettingsApi.revokeInvitation).toHaveBeenCalledWith('invite-1')
    })
    expect(screen.queryByText('pending@acme.com')).not.toBeInTheDocument()
    expect(screen.getByText('No pending invitations.')).toBeInTheDocument()
  })

  it('changes a member role and refreshes the members list', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings)
      .mockResolvedValueOnce({
        workspace: {
          id: 'workspace-1',
          name: 'Acme Corp',
          slug: 'acme-corp',
          tagging: 'internal',
          created_at: '2026-05-18T10:00:00Z',
        },
        members: [
          {
            id: 'user-1',
            email: 'admin@acme.com',
            display_name: 'Admin User',
            role: 'admin',
            joined_at: '2026-05-18T10:00:00Z',
          },
          {
            id: 'user-2',
            email: 'member@acme.com',
            display_name: 'Member User',
            role: 'member',
            joined_at: '2026-05-19T10:00:00Z',
          },
        ],
      })
      .mockResolvedValueOnce({
        workspace: {
          id: 'workspace-1',
          name: 'Acme Corp',
          slug: 'acme-corp',
          tagging: 'internal',
          created_at: '2026-05-18T10:00:00Z',
        },
        members: [
          {
            id: 'user-1',
            email: 'admin@acme.com',
            display_name: 'Admin User',
            role: 'admin',
            joined_at: '2026-05-18T10:00:00Z',
          },
          {
            id: 'user-2',
            email: 'member@acme.com',
            display_name: 'Member User',
            role: 'viewer',
            joined_at: '2026-05-19T10:00:00Z',
          },
        ],
      })
    vi.mocked(workspaceSettingsApi.updateWorkspaceMemberRole).mockResolvedValue({
      id: 'user-2',
      email: 'member@acme.com',
      display_name: 'Member User',
      role: 'viewer',
      joined_at: '2026-05-19T10:00:00Z',
    })

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText('member@acme.com')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('combobox', { name: 'Role for member@acme.com' }))
    await userEvent.click(screen.getByRole('option', { name: 'Viewer' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save role for member@acme.com' }))

    await waitFor(() => {
      expect(workspaceSettingsApi.updateWorkspaceMemberRole).toHaveBeenCalledWith(
        'user-2',
        'viewer',
      )
    })

    await waitFor(() => {
      expect(screen.getByRole('combobox', { name: 'Role for member@acme.com' })).toHaveTextContent('Viewer')
    })
  })

  // ── Audit log card ────────────────────────────────────────────────────────

  it('audit log: renders rows when the api returns entries', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [],
    })
    vi.mocked(workspaceSettingsApi.listAuditLog).mockResolvedValue({
      items: [
        {
          id: 'entry-1',
          actor_user_id: 'user-1',
          actor_email: 'admin@acme.com',
          actor_display_name: 'Admin User',
          event_type: 'workspace.invitation_created',
          target_type: 'invitation',
          target_id: 'invite-1',
          payload: {},
          created_at: '2026-05-20T10:00:00Z',
        },
      ],
      next_before_id: null,
    })

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByRole('heading', { name: 'Audit log' })).toBeInTheDocument()
    expect(screen.getByText('admin@acme.com')).toBeInTheDocument()
    const invitationEvent = screen.getByText('Created an invitation')
    expect(invitationEvent.closest('details')).not.toHaveAttribute('open')
    await userEvent.click(invitationEvent)
    expect(invitationEvent.closest('details')).toHaveAttribute('open')
    expect(screen.getByText('entry-1')).toBeInTheDocument()
    expect(screen.getByText('workspace.invitation_created')).toBeInTheDocument()
    expect(screen.getByText('invitation')).toBeInTheDocument()
  })

  it('audit log: renders an Export CSV action wired to the backend export url', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [],
    })

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    const exportLink = await screen.findByRole('link', { name: 'Export CSV' })

    expect(exportLink).toHaveAttribute(
      'href',
      '/api/workspaces/workspace-1/audit-log/export',
    )
    expect(exportLink).toHaveAttribute('download')
  })

  it('audit log: shows empty state when the api returns no entries', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [],
    })
    // listAuditLog already defaults to empty in beforeEach

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByRole('heading', { name: 'Audit log' })).toBeInTheDocument()
    expect(screen.getByText('No recent audit log events.')).toBeInTheDocument()
  })

  it('audit log: shows loading state before the api responds', () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockReturnValue(
      new Promise(() => {/* never resolves */}),
    )
    vi.mocked(workspaceSettingsApi.listAuditLog).mockReturnValue(
      new Promise(() => {/* never resolves */}),
    )

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(screen.getByText('Loading audit log...')).toBeInTheDocument()
  })

  it('audit log: shows a generic error when the api fails', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [],
    })
    vi.mocked(workspaceSettingsApi.listAuditLog).mockRejectedValue(
      new workspaceSettingsApi.WorkspaceSettingsApiError(500, 'INTERNAL_ERROR', 'Something went wrong'),
    )

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByRole('heading', { name: 'Audit log' })).toBeInTheDocument()
    expect(await screen.findByText('Something went wrong')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Acme Corp' })).toBeInTheDocument()
    vi.mocked(workspaceSettingsApi.listAuditLog).mockResolvedValue({ items: [], next_before_id: null })
    await userEvent.click(screen.getByRole('button', { name: 'Refresh log' }))
    expect(await screen.findByText('No recent audit log events.')).toBeInTheDocument()
    expect(workspaceSettingsApi.getWorkspaceSettings).toHaveBeenCalledTimes(1)
  })

  it('audit log: renders System fallback when actor fields are null', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [],
    })
    vi.mocked(workspaceSettingsApi.listAuditLog).mockResolvedValue({
      items: [
        {
          id: 'entry-sys',
          actor_user_id: null,
          actor_email: null,
          actor_display_name: null,
          event_type: 'workspace.snapshot_generated',
          target_type: 'workspace',
          target_id: 'ws-1',
          payload: {},
          created_at: '2026-05-20T10:00:00Z',
        },
      ],
      next_before_id: null,
    })

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText('System')).toBeInTheDocument()
    expect(screen.getByText('workspace.snapshot_generated')).toBeInTheDocument()
  })

  it('audit log: shows Load older button when next_before_id is present and hides it when absent', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [],
    })
    vi.mocked(workspaceSettingsApi.listAuditLog).mockResolvedValue({
      items: [
        {
          id: 'entry-1',
          actor_user_id: 'user-1',
          actor_email: 'admin@acme.com',
          actor_display_name: 'Admin User',
          event_type: 'connection.created',
          target_type: 'connection',
          target_id: 'conn-1',
          payload: {},
          created_at: '2026-05-20T10:00:00Z',
        },
      ],
      next_before_id: 'entry-1',
    })

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByRole('button', { name: /load older/i })).toBeInTheDocument()
  })

  it('audit log: Load older appends rows in order without duplicating existing entries', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [],
    })
    vi.mocked(workspaceSettingsApi.listAuditLog)
      .mockResolvedValueOnce({
        items: [
          {
            id: 'entry-1',
            actor_user_id: 'user-1',
            actor_email: 'admin@acme.com',
            actor_display_name: 'Admin User',
            event_type: 'connection.created',
            target_type: 'connection',
            target_id: 'conn-1',
            payload: {},
            created_at: '2026-05-20T10:00:00Z',
          },
        ],
        next_before_id: 'entry-1',
      })
      .mockResolvedValueOnce({
        items: [
          {
            id: 'entry-2',
            actor_user_id: null,
            actor_email: null,
            actor_display_name: null,
            event_type: 'workspace.member_invited',
            target_type: 'invitation',
            target_id: 'invite-1',
            payload: {},
            created_at: '2026-05-19T10:00:00Z',
          },
        ],
        next_before_id: null,
      })

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText('connection.created')).toBeInTheDocument()
    const loadOlderBtn = screen.getByRole('button', { name: /load older/i })

    await userEvent.click(loadOlderBtn)

    await waitFor(() => {
      expect(screen.getByText('workspace.member_invited')).toBeInTheDocument()
    })
    // original row still present — no duplication
    expect(screen.getByText('connection.created')).toBeInTheDocument()
    // second call received the cursor from the first page
    expect(workspaceSettingsApi.listAuditLog).toHaveBeenNthCalledWith(2, 'entry-1')
    // no more pages — button disappears
    expect(screen.queryByRole('button', { name: /load older/i })).not.toBeInTheDocument()
  })

  it('audit log: Load older ignores overlapping entries returned by a later page', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [],
    })
    vi.mocked(workspaceSettingsApi.listAuditLog)
      .mockResolvedValueOnce({
        items: [
          {
            id: 'entry-1',
            actor_user_id: 'user-1',
            actor_email: 'admin@acme.com',
            actor_display_name: 'Admin User',
            event_type: 'connection.created',
            target_type: 'connection',
            target_id: 'conn-1',
            payload: {},
            created_at: '2026-05-20T10:00:00Z',
          },
        ],
        next_before_id: 'entry-1',
      })
      .mockResolvedValueOnce({
        items: [
          {
            id: 'entry-1',
            actor_user_id: 'user-1',
            actor_email: 'admin@acme.com',
            actor_display_name: 'Admin User',
            event_type: 'connection.created',
            target_type: 'connection',
            target_id: 'conn-1',
            payload: {},
            created_at: '2026-05-20T10:00:00Z',
          },
          {
            id: 'entry-2',
            actor_user_id: null,
            actor_email: null,
            actor_display_name: null,
            event_type: 'workspace.member_invited',
            target_type: 'invitation',
            target_id: 'invite-1',
            payload: {},
            created_at: '2026-05-19T10:00:00Z',
          },
        ],
        next_before_id: null,
      })

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText('connection.created')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /load older/i }))

    await waitFor(() => {
      expect(screen.getByText('workspace.member_invited')).toBeInTheDocument()
    })

    expect(screen.getAllByText('connection.created')).toHaveLength(1)
  })

  it('audit log: shows a capability-neutral 403 without crashing the rest of the page', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [],
    })
    vi.mocked(workspaceSettingsApi.listAuditLog).mockRejectedValue(
      new workspaceSettingsApi.WorkspaceSettingsApiError(403, 'PermissionDenied', 'Missing capability'),
    )

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText('You do not have access to the audit log.')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Acme Corp' })).toBeInTheDocument()
    vi.mocked(workspaceSettingsApi.listAuditLog).mockResolvedValue({ items: [], next_before_id: null })
    await userEvent.click(screen.getByRole('button', { name: 'Refresh log' }))
    expect(await screen.findByText('No recent audit log events.')).toBeInTheDocument()
    expect(workspaceSettingsApi.getWorkspaceSettings).toHaveBeenCalledTimes(1)
  })

  it('revokes a member and refreshes the members list', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings)
      .mockResolvedValueOnce({
        workspace: {
          id: 'workspace-1',
          name: 'Acme Corp',
          slug: 'acme-corp',
          tagging: 'internal',
          created_at: '2026-05-18T10:00:00Z',
        },
        members: [
          {
            id: 'user-1',
            email: 'admin@acme.com',
            display_name: 'Admin User',
            role: 'admin',
            joined_at: '2026-05-18T10:00:00Z',
          },
          {
            id: 'user-2',
            email: 'member@acme.com',
            display_name: 'Member User',
            role: 'member',
            joined_at: '2026-05-19T10:00:00Z',
          },
        ],
      })
      .mockResolvedValueOnce({
        workspace: {
          id: 'workspace-1',
          name: 'Acme Corp',
          slug: 'acme-corp',
          tagging: 'internal',
          created_at: '2026-05-18T10:00:00Z',
        },
        members: [
          {
            id: 'user-1',
            email: 'admin@acme.com',
            display_name: 'Admin User',
            role: 'admin',
            joined_at: '2026-05-18T10:00:00Z',
          },
        ],
      })
    vi.mocked(workspaceSettingsApi.revokeWorkspaceMember).mockResolvedValue(undefined)

    render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )

    expect(await screen.findByText('member@acme.com')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Revoke access for member@acme.com' }))

    // Confirmation dialog should appear
    expect(screen.getByText('Revoke workspace access')).toBeInTheDocument()
    expect(screen.getByText(/Are you sure you want to revoke access/)).toBeInTheDocument()

    // Confirm in the dialog
    const dialogButtons = screen.getAllByRole('button', { name: 'Revoke access' })
    await userEvent.click(dialogButtons[dialogButtons.length - 1])

    await waitFor(() => {
      expect(workspaceSettingsApi.revokeWorkspaceMember).toHaveBeenCalledWith('user-2')
    })

    await waitFor(() => {
      expect(screen.queryByText('member@acme.com')).not.toBeInTheDocument()
    })
  })

  // ── Tagging segmented control ─────────────────────────────────────────────

  it('tagging: admin sees an interactive segmented control with the current value active', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [
        {
          id: 'user-1',
          email: 'admin@acme.com',
          display_name: 'Admin User',
          role: 'admin',
          joined_at: '2026-05-18T10:00:00Z',
        },
      ],
    })
    render(<MemoryRouter><WorkspaceSettingsPage /></MemoryRouter>)

    const control = await screen.findByRole('group', { name: 'Workspace tagging' })
    expect(control).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Internal' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: 'External' })).toHaveAttribute('aria-pressed', 'false')
  })

  it('tagging: clicking the inactive option calls patchWorkspaceTagging and updates the active button', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [
        {
          id: 'user-1',
          email: 'admin@acme.com',
          display_name: 'Admin User',
          role: 'admin',
          joined_at: '2026-05-18T10:00:00Z',
        },
      ],
    })
    vi.mocked(workspaceSettingsApi.patchWorkspaceTagging).mockResolvedValue({
      id: 'workspace-1',
      name: 'Acme Corp',
      slug: 'acme-corp',
      tagging: 'external',
      created_at: '2026-05-18T10:00:00Z',
    })

    render(<MemoryRouter><WorkspaceSettingsPage /></MemoryRouter>)

    await userEvent.click(await screen.findByRole('button', { name: 'External' }))

    await waitFor(() => {
      expect(workspaceSettingsApi.patchWorkspaceTagging).toHaveBeenCalledWith('external')
    })
    expect(screen.getByRole('button', { name: 'External' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: 'Internal' })).toHaveAttribute('aria-pressed', 'false')
  })

  it('tagging: missing manage_workspace renders a read-only label', async () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allow('view_audit_log'))
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [
        {
          id: 'user-1',
          email: 'admin@acme.com',
          display_name: 'Admin User',
          role: 'admin',
          joined_at: '2026-05-18T10:00:00Z',
        },
        {
          id: 'user-2',
          email: 'member@acme.com',
          display_name: 'Member User',
          role: 'member',
          joined_at: '2026-05-19T10:00:00Z',
        },
      ],
    })
    render(<MemoryRouter><WorkspaceSettingsPage /></MemoryRouter>)

    await screen.findByRole('heading', { name: 'Acme Corp' })
    expect(screen.queryByRole('group', { name: 'Workspace tagging' })).not.toBeInTheDocument()
    expect(screen.getByLabelText('Workspace tagging')).toBeInTheDocument()
  })

  it('tagging: a failed patch reverts the control and shows an error', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [
        {
          id: 'user-1',
          email: 'admin@acme.com',
          display_name: 'Admin User',
          role: 'admin',
          joined_at: '2026-05-18T10:00:00Z',
        },
      ],
    })
    vi.mocked(workspaceSettingsApi.patchWorkspaceTagging).mockRejectedValue(
      new workspaceSettingsApi.WorkspaceSettingsApiError(500, 'INTERNAL_ERROR', 'Failed to update tagging'),
    )

    render(<MemoryRouter><WorkspaceSettingsPage /></MemoryRouter>)

    await userEvent.click(await screen.findByRole('button', { name: 'External' }))

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Internal' })).toHaveAttribute('aria-pressed', 'true')
    })
    expect(screen.getByRole('button', { name: 'External' })).toHaveAttribute('aria-pressed', 'false')
    expect(await screen.findByText('Failed to update tagging')).toBeInTheDocument()
  })

  it('invite member button is hidden without manage_workspace', async () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allow('view_audit_log'))
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [
        {
          id: 'user-1',
          email: 'admin@acme.com',
          display_name: 'Admin User',
          role: 'admin',
          joined_at: '2026-05-18T10:00:00Z',
        },
        {
          id: 'user-2',
          email: 'member@acme.com',
          display_name: 'Member User',
          role: 'member',
          joined_at: '2026-05-19T10:00:00Z',
        },
      ],
    })
    render(<MemoryRouter><WorkspaceSettingsPage /></MemoryRouter>)

    await screen.findByRole('heading', { name: 'Acme Corp' })
    expect(screen.queryByRole('button', { name: /invite member/i })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Role for admin@acme.com')).not.toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'Revoke access for member@acme.com' }),
    ).not.toBeInTheDocument()
  })

  it('invite member button is visible for admin users', async () => {
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue({
      workspace: {
        id: 'workspace-1',
        name: 'Acme Corp',
        slug: 'acme-corp',
        tagging: 'internal',
        created_at: '2026-05-18T10:00:00Z',
      },
      members: [
        {
          id: 'user-1',
          email: 'admin@acme.com',
          display_name: 'Admin User',
          role: 'admin',
          joined_at: '2026-05-18T10:00:00Z',
        },
      ],
    })
    render(<MemoryRouter><WorkspaceSettingsPage /></MemoryRouter>)

    expect(await screen.findByRole('button', { name: /invite member/i })).toBeInTheDocument()
  })
})

describe('WorkspaceSettingsPage model section', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(
      allow('manage_workspace', 'view_audit_log'),
    )
    vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue(acmeSettings())
    vi.mocked(workspaceSettingsApi.listPendingInvitations).mockResolvedValue([])
    vi.mocked(workspaceSettingsApi.listAuditLog).mockResolvedValue({ items: [], next_before_id: null })
    vi.mocked(workspaceSettingsApi.getAuditLogExportUrl).mockReturnValue(
      '/api/workspaces/workspace-1/audit-log/export',
    )
    vi.mocked(workspaceSettingsApi.getModelProvider).mockResolvedValue(installModelConfig())
    vi.mocked(workspaceSettingsApi.listModelChecks).mockResolvedValue([])
  })

  function renderPage() {
    return render(
      <MemoryRouter>
        <WorkspaceSettingsPage />
      </MemoryRouter>,
    )
  }

  it('shows the model summary with its label, source, data flow and last change', async () => {
    vi.mocked(workspaceSettingsApi.getModelProvider).mockResolvedValue(
      installModelConfig({
        source: 'workspace',
        model_id: 'openai/gpt-6.1-sol',
        label: 'not_verified',
        label_evidence: null,
        updated_at: '2026-10-01T10:00:00Z',
        updated_by_email: 'admin@acme.com',
        data_flow: 'Prompts and query results go to OpenAI.',
      }),
    )
    renderPage()

    expect(await screen.findByRole('heading', { name: 'Workspace model' })).toBeInTheDocument()
    expect(screen.getByText('openai/gpt-6.1-sol')).toBeInTheDocument()
    expect(screen.getByText('Set for this workspace')).toBeInTheDocument()
    expect(screen.getByText('Not verified')).toBeInTheDocument()
    expect(
      screen.getByText(
        "EtchBI has not measured this model's accuracy. Answers may contain wrong numbers.",
      ),
    ).toBeInTheDocument()
    expect(screen.getByText('Prompts and query results go to OpenAI.')).toBeInTheDocument()
    expect(screen.getByText(/Updated .+ by admin@acme\.com\./)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Edit model' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Reset to install default' })).toBeInTheDocument()
  })

  it('shows the install default with the verified label and no reset control', async () => {
    renderPage()

    expect(await screen.findByText('Install default')).toBeInTheDocument()
    expect(screen.getByText('Verified by EtchBI')).toBeInTheDocument()
    expect(screen.getByText('Not changed from the install default.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reset to install default' })).not.toBeInTheDocument()
  })

  it('a locked install shows the summary and the locked sentence, with no form', async () => {
    vi.mocked(workspaceSettingsApi.getModelProvider).mockResolvedValue(
      installModelConfig({ locked: true }),
    )
    renderPage()

    expect(
      await screen.findByText(
        "This install's administrator has fixed the model; it can't be changed here.",
      ),
    ).toBeInTheDocument()
    expect(screen.getByText('openai/gpt-6.1-sol')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Edit model' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reset to install default' })).not.toBeInTheDocument()
  })

  it('refetches the workspace model when a model check passes, so the Accuracy label changes', async () => {
    vi.useFakeTimers()
    try {
      const runningSummary = {
        id: 'check-run',
        state: 'running' as const,
        model_id: 'openai/gpt-6.1-sol',
        config_fingerprint: 'fp-1',
        verdict: null,
        reason: null,
        passed: 0,
        runs: 0,
        total_cost: null,
        median_seconds: null,
        created_at: '2026-10-31T09:00:00Z',
        started_at: null,
        finished_at: null,
        created_by_email: 'admin@acme.com',
        is_current_config: true,
      }
      vi.mocked(workspaceSettingsApi.getWorkspaceSettings).mockResolvedValue(acmeSettings())
      vi.mocked(workspaceSettingsApi.listModelChecks).mockResolvedValue([runningSummary])
      vi.mocked(workspaceSettingsApi.getModelCheck)
        .mockResolvedValueOnce({ ...runningSummary, cases: [] })
        .mockResolvedValue({ ...runningSummary, state: 'passed', total_cost: 0.42, cases: [] })
      vi.mocked(workspaceSettingsApi.getModelProvider)
        .mockResolvedValueOnce(installModelConfig())
        .mockResolvedValue(installModelConfig({ label: 'passed_check', label_evidence: 'check-run' }))

      renderPage()
      for (let step = 0; step < 3; step += 1) {
        await act(async () => {
          await vi.advanceTimersByTimeAsync(0)
        })
      }
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })

      expect(screen.getByText('Total cost $0.42.')).toBeInTheDocument()
      expect(workspaceSettingsApi.getModelProvider).toHaveBeenCalledTimes(2)
    } finally {
      vi.useRealTimers()
    }
  })

  it('a member without manage_workspace sees no model section and no model request', async () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allow('view_audit_log'))
    renderPage()

    expect(await screen.findByRole('heading', { name: 'Acme Corp' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Workspace model' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Edit model' })).not.toBeInTheDocument()
    expect(workspaceSettingsApi.getModelProvider).not.toHaveBeenCalled()
  })

  it('saves the edited model with a PUT that omits the stored key', async () => {
    vi.mocked(workspaceSettingsApi.getModelProvider).mockResolvedValue(
      installModelConfig({
        source: 'workspace',
        kind: 'openai_compatible',
        preset: 'openai',
        base_url: 'https://api.openai.com/v1',
        auth_mode: 'api_key',
        model_id: 'gpt-6.1',
        has_secret: true,
        label: 'not_verified',
        updated_at: '2026-10-01T10:00:00Z',
        updated_by_email: 'admin@acme.com',
      }),
    )
    vi.mocked(workspaceSettingsApi.updateModelProvider).mockResolvedValue(
      installModelConfig({
        source: 'workspace',
        preset: 'openai',
        base_url: 'https://api.openai.com/v1',
        auth_mode: 'api_key',
        model_id: 'gpt-6.2',
        has_secret: true,
        label: 'not_verified',
        updated_at: '2026-10-02T10:00:00Z',
        updated_by_email: 'admin@acme.com',
      }),
    )
    renderPage()

    await userEvent.click(await screen.findByRole('button', { name: 'Edit model' }))
    const modelInput = await screen.findByLabelText('Model ID')
    await userEvent.clear(modelInput)
    await userEvent.type(modelInput, 'gpt-6.2')
    await userEvent.click(screen.getByRole('button', { name: 'Save model' }))

    await waitFor(() => {
      expect(workspaceSettingsApi.updateModelProvider).toHaveBeenCalledTimes(1)
    })
    const body = vi.mocked(workspaceSettingsApi.updateModelProvider).mock.calls[0][0]
    expect(body).toMatchObject({
      kind: 'openai_compatible',
      preset: 'openai',
      base_url: 'https://api.openai.com/v1',
      auth_mode: 'api_key',
      model_id: 'gpt-6.2',
      max_output_tokens: 4096,
    })
    expect(body).not.toHaveProperty('secret')
    expect(await screen.findByText('gpt-6.2')).toBeInTheDocument()
  })

  it('sends the typed key when a stored key is replaced', async () => {
    vi.mocked(workspaceSettingsApi.getModelProvider).mockResolvedValue(
      installModelConfig({
        source: 'workspace',
        preset: 'openai',
        base_url: 'https://api.openai.com/v1',
        auth_mode: 'api_key',
        model_id: 'gpt-6.1',
        has_secret: true,
        label: 'not_verified',
      }),
    )
    vi.mocked(workspaceSettingsApi.updateModelProvider).mockResolvedValue(
      installModelConfig({ source: 'workspace', model_id: 'gpt-6.1', has_secret: true, label: 'not_verified' }),
    )
    renderPage()

    await userEvent.click(await screen.findByRole('button', { name: 'Edit model' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Replace key' }))
    await userEvent.type(await screen.findByLabelText('API key'), 'sk-new-key')
    await userEvent.click(screen.getByRole('button', { name: 'Save model' }))

    await waitFor(() => {
      expect(workspaceSettingsApi.updateModelProvider).toHaveBeenCalledTimes(1)
    })
    expect(vi.mocked(workspaceSettingsApi.updateModelProvider).mock.calls[0][0]).toMatchObject({
      secret: 'sk-new-key',
    })
  })

  it('shows a successful connection test with its latency and model echo', async () => {
    vi.mocked(workspaceSettingsApi.testModelProvider).mockResolvedValue({
      ok: true,
      latency_ms: 812,
      model_echo: 'gpt-6.1-sol',
      tool_called: true,
      error: null,
    })
    vi.mocked(workspaceSettingsApi.getModelProvider).mockResolvedValue(savedWorkspaceModel())
    renderPage()

    await userEvent.click(await screen.findByRole('button', { name: 'Edit model' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Test connection' }))

    expect(
      await screen.findByText(/Connected in 812 ms\. The model answered as gpt-6\.1-sol/),
    ).toBeInTheDocument()
    expect(workspaceSettingsApi.testModelProvider).toHaveBeenCalledTimes(1)
  })

  it('shows the provider error when the connection test fails', async () => {
    vi.mocked(workspaceSettingsApi.testModelProvider).mockResolvedValue({
      ok: false,
      latency_ms: 40,
      model_echo: 'gpt-6.1',
      tool_called: false,
      error: 'The model answered but did not call the test tool.',
    })
    vi.mocked(workspaceSettingsApi.getModelProvider).mockResolvedValue(savedWorkspaceModel())
    renderPage()

    await userEvent.click(await screen.findByRole('button', { name: 'Edit model' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Test connection' }))

    expect(
      await screen.findByText('The model answered but did not call the test tool.'),
    ).toBeInTheDocument()
  })
})
