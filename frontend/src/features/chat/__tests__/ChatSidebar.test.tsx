import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { ChatSidebar } from '@/features/chat/ChatSidebar'

const CONVERSATIONS = [
  {
    id: 'conv-1',
    title: 'Revenue by week',
    created_at: '2020-05-12T14:00:00Z',
    soft_deleted_at: null,
  },
  {
    id: 'conv-2',
    title: null,
    created_at: '2020-05-10T09:30:00Z',
    soft_deleted_at: null,
  },
]

describe('ChatSidebar', () => {
  it('renders stored titles and falls back to the conversation date when title is null', async () => {
    const onSelect = vi.fn()
    render(
      <ChatSidebar
        conversations={CONVERSATIONS}
        selectedConversationId="conv-1"
        includeDeleted={false}
        canManageDeleted={false}
        isLoading={false}
        errorMessage={null}
        onSelect={onSelect}
        onDelete={vi.fn()}
        onRestore={vi.fn()}
        onToggleIncludeDeleted={vi.fn()}
      />,
    )

    expect(screen.getByText('Revenue by week')).toBeInTheDocument()
    expect(screen.getByText('Conversation from May 10, 2020')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /Revenue by week/ }))
    expect(onSelect).toHaveBeenCalledWith('conv-1')
  })

  it('filters rows by a case-insensitive title search', async () => {
    render(
      <ChatSidebar
        conversations={CONVERSATIONS}
        includeDeleted={false}
        canManageDeleted={false}
        isLoading={false}
        errorMessage={null}
        onSelect={vi.fn()}
        onDelete={vi.fn()}
        onRestore={vi.fn()}
        onToggleIncludeDeleted={vi.fn()}
      />,
    )

    await userEvent.type(screen.getByLabelText('Search conversations'), 'revenue')

    expect(screen.getByText('Revenue by week')).toBeInTheDocument()
    expect(screen.queryByText('Conversation from May 10, 2020')).not.toBeInTheDocument()
  })

  it('shows a no-results message when nothing matches the search', async () => {
    render(
      <ChatSidebar
        conversations={CONVERSATIONS}
        includeDeleted={false}
        canManageDeleted={false}
        isLoading={false}
        errorMessage={null}
        onSelect={vi.fn()}
        onDelete={vi.fn()}
        onRestore={vi.fn()}
        onToggleIncludeDeleted={vi.fn()}
      />,
    )

    await userEvent.type(screen.getByLabelText('Search conversations'), 'nonexistent')

    expect(screen.getByText(/No conversation titles match/)).toBeInTheDocument()
  })

  it('routes delete and restore through the per-row actions menu', async () => {
    const onDelete = vi.fn()
    const onRestore = vi.fn()

    render(
      <ChatSidebar
        conversations={[
          CONVERSATIONS[0],
          {
            id: 'conv-3',
            title: 'Old conversation',
            created_at: '2020-05-01T09:30:00Z',
            soft_deleted_at: '2020-05-02T09:30:00Z',
          },
        ]}
        includeDeleted={true}
        canManageDeleted={true}
        isLoading={false}
        errorMessage={null}
        onSelect={vi.fn()}
        onDelete={onDelete}
        onRestore={onRestore}
        onToggleIncludeDeleted={vi.fn()}
      />,
    )

    const menuButtons = screen.getAllByLabelText('Conversation actions')
    await userEvent.click(menuButtons[0])
    await userEvent.click(screen.getByRole('menuitem', { name: 'Move to Trash' }))
    expect(onDelete).toHaveBeenCalledWith('conv-1')

    await userEvent.click(menuButtons[1])
    await userEvent.click(screen.getByRole('menuitem', { name: 'Restore' }))
    expect(onRestore).toHaveBeenCalledWith('conv-3')
  })

  it('offers archive and reopen actions in the corresponding views', async () => {
    const onArchive = vi.fn()
    const onToggleArchived = vi.fn()
    const baseProps = {
      includeDeleted: false,
      canManageDeleted: false,
      isLoading: false,
      errorMessage: null,
      onSelect: vi.fn(),
      onDelete: vi.fn(),
      onRestore: vi.fn(),
      onToggleIncludeDeleted: vi.fn(),
      onArchive,
      onToggleArchived,
    }
    const view = render(<ChatSidebar {...baseProps} conversations={CONVERSATIONS} />)
    await userEvent.click(screen.getByRole('button', { name: 'Archived' }))
    expect(onToggleArchived).toHaveBeenCalledWith(true)
    await userEvent.click(screen.getAllByLabelText('Conversation actions')[0])
    await userEvent.click(screen.getByRole('menuitem', { name: 'Archive' }))
    expect(onArchive).toHaveBeenCalledWith('conv-1', true)

    view.rerender(
      <ChatSidebar
        {...baseProps}
        archivedMode
        conversations={[{ ...CONVERSATIONS[0], archived_at: '2026-09-23T00:00:00Z' }]}
      />,
    )
    await userEvent.click(screen.getByLabelText('Conversation actions'))
    await userEvent.click(screen.getByRole('menuitem', { name: 'Unarchive' }))
    expect(onArchive).toHaveBeenCalledWith('conv-1', false)
  })

  it('hides the per-row actions menu when the caller cannot modify conversations', () => {
    render(
      <ChatSidebar
        conversations={CONVERSATIONS}
        includeDeleted={false}
        canManageDeleted={false}
        isLoading={false}
        errorMessage={null}
        onSelect={vi.fn()}
        onDelete={vi.fn()}
        onRestore={vi.fn()}
        onToggleIncludeDeleted={vi.fn()}
        canModifyConversations={false}
      />,
    )

    expect(screen.queryByLabelText('Conversation actions')).not.toBeInTheDocument()
  })

  it('shows the trash footer only for admins and toggles included-deleted state', async () => {
    const onToggleIncludeDeleted = vi.fn()

    const { rerender } = render(
      <ChatSidebar
        conversations={CONVERSATIONS}
        includeDeleted={false}
        canManageDeleted={false}
        isLoading={false}
        errorMessage={null}
        onSelect={vi.fn()}
        onDelete={vi.fn()}
        onRestore={vi.fn()}
        onToggleIncludeDeleted={onToggleIncludeDeleted}
      />,
    )

    expect(screen.queryByRole('button', { name: /Trash/ })).not.toBeInTheDocument()

    rerender(
      <ChatSidebar
        conversations={CONVERSATIONS}
        includeDeleted={false}
        canManageDeleted={true}
        isLoading={false}
        errorMessage={null}
        onSelect={vi.fn()}
        onDelete={vi.fn()}
        onRestore={vi.fn()}
        onToggleIncludeDeleted={onToggleIncludeDeleted}
      />,
    )

    await userEvent.click(screen.getByRole('button', { name: /Trash/ }))
    expect(onToggleIncludeDeleted).toHaveBeenCalledWith(true)
  })

  it('shows a soft-deleted count on the trash footer only once deleted rows are loaded', () => {
    const { rerender } = render(
      <ChatSidebar
        conversations={CONVERSATIONS}
        includeDeleted={false}
        canManageDeleted={true}
        isLoading={false}
        errorMessage={null}
        onSelect={vi.fn()}
        onDelete={vi.fn()}
        onRestore={vi.fn()}
        onToggleIncludeDeleted={vi.fn()}
      />,
    )

    // includeDeleted is false — the loaded list has no deleted rows to count,
    // so no (misleading) "0" badge is shown.
    expect(screen.getByRole('button', { name: /Trash/ }).textContent).toBe('Trash')

    rerender(
      <ChatSidebar
        conversations={[
          CONVERSATIONS[0],
          { id: 'conv-3', title: 'Old', created_at: '2020-05-01T00:00:00Z', soft_deleted_at: '2020-05-02T00:00:00Z' },
        ]}
        includeDeleted={true}
        canManageDeleted={true}
        isLoading={false}
        errorMessage={null}
        onSelect={vi.fn()}
        onDelete={vi.fn()}
        onRestore={vi.fn()}
        onToggleIncludeDeleted={vi.fn()}
      />,
    )

    expect(screen.getByRole('button', { name: /Trash/ })).toHaveTextContent('1')
  })

  it('shows a New conversation button that fires onNewConversation, and hides it when omitted', async () => {
    const onNewConversation = vi.fn()
    const { rerender } = render(
      <ChatSidebar
        conversations={CONVERSATIONS}
        includeDeleted={false}
        canManageDeleted={false}
        isLoading={false}
        errorMessage={null}
        onSelect={vi.fn()}
        onDelete={vi.fn()}
        onRestore={vi.fn()}
        onToggleIncludeDeleted={vi.fn()}
        onNewConversation={onNewConversation}
      />,
    )

    await userEvent.click(screen.getByRole('button', { name: 'New conversation' }))
    expect(onNewConversation).toHaveBeenCalled()

    rerender(
      <ChatSidebar
        conversations={CONVERSATIONS}
        includeDeleted={false}
        canManageDeleted={false}
        isLoading={false}
        errorMessage={null}
        onSelect={vi.fn()}
        onDelete={vi.fn()}
        onRestore={vi.fn()}
        onToggleIncludeDeleted={vi.fn()}
      />,
    )

    expect(screen.queryByRole('button', { name: 'New conversation' })).not.toBeInTheDocument()
  })

  it('collapses the rail, removing the conversation list from the document', async () => {
    render(
      <ChatSidebar
        conversations={CONVERSATIONS}
        includeDeleted={false}
        canManageDeleted={false}
        isLoading={false}
        errorMessage={null}
        onSelect={vi.fn()}
        onDelete={vi.fn()}
        onRestore={vi.fn()}
        onToggleIncludeDeleted={vi.fn()}
      />,
    )

    expect(screen.getByText('Revenue by week')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Collapse rail' }))

    expect(screen.queryByText('Revenue by week')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Expand rail' })).toBeInTheDocument()
  })
})
