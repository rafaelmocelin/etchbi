import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { SessionRecoveryScreen } from '@/features/auth/SessionRecoveryScreen'

describe('SessionRecoveryScreen', () => {
  it('renders the terminal Access revoked state with no other workspaces', () => {
    render(
      <SessionRecoveryScreen code="membership_revoked" otherWorkspaces={[]} onSignIn={vi.fn()} />,
    )

    expect(screen.getByRole('heading', { name: 'Access revoked' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Sign in again' })).toBeInTheDocument()
    expect(screen.getByText(/contact your workspace admin/i)).toBeInTheDocument()
    // This expired session cannot switch to a different team.
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /switch/i })).not.toBeInTheDocument()
  })

  it('acknowledges other workspaces without offering a switch control', () => {
    render(
      <SessionRecoveryScreen
        code="membership_revoked"
        otherWorkspaces={[
          { workspace_id: 'w2', workspace_name: 'Beta Analytics', role: 'member' },
        ]}
        onSignIn={vi.fn()}
      />,
    )

    expect(screen.getByRole('heading', { name: 'Access revoked' })).toBeInTheDocument()
    expect(screen.getByText(/Beta Analytics/)).toBeInTheDocument()
    expect(screen.getByText(/sign in again to continue there/i)).toBeInTheDocument()
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /switch/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('option')).not.toBeInTheDocument()
  })

  it('lists multiple other workspaces by name', () => {
    render(
      <SessionRecoveryScreen
        code="membership_revoked"
        otherWorkspaces={[
          { workspace_id: 'w2', workspace_name: 'Beta Analytics', role: 'member' },
          { workspace_id: 'w3', workspace_name: 'Gamma Corp', role: 'admin' },
        ]}
        onSignIn={vi.fn()}
      />,
    )

    expect(screen.getByText(/Beta Analytics/)).toBeInTheDocument()
    expect(screen.getByText(/Gamma Corp/)).toBeInTheDocument()
  })

  it('renders session_invalid and workspace_unavailable with their own headings', () => {
    const { rerender } = render(
      <SessionRecoveryScreen code="session_invalid" otherWorkspaces={[]} onSignIn={vi.fn()} />,
    )
    expect(screen.getByRole('heading', { name: 'Your session has ended' })).toBeInTheDocument()

    rerender(
      <SessionRecoveryScreen
        code="workspace_unavailable"
        otherWorkspaces={[]}
        onSignIn={vi.fn()}
      />,
    )
    expect(screen.getByRole('heading', { name: 'Workspace unavailable' })).toBeInTheDocument()
  })

  it('calls onSignIn when the Sign in again button is clicked', async () => {
    const onSignIn = vi.fn()
    render(
      <SessionRecoveryScreen code="session_invalid" otherWorkspaces={[]} onSignIn={onSignIn} />,
    )

    await userEvent.click(screen.getByRole('button', { name: 'Sign in again' }))

    expect(onSignIn).toHaveBeenCalledTimes(1)
  })
})
