import { Input } from '@/components/ui/input'
import { Button } from '@/components/ui/button'
import { Archive, ChevronLeft, ChevronRight, MoreVertical, Plus, RotateCcw, Search, Trash2 } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import {
  readCollapsePreference,
  writeCollapsePreference,
} from '@/components/canvasPresence'

import {
  conversationMeta,
  conversationTitle,
  deletedCount,
  groupConversationsByDate,
  type SidebarConversation,
} from './chatIndex'

export type { SidebarConversation } from './chatIndex'

const RAIL_STORAGE_KEY = 'conversation-rail-collapsed'

interface ChatSidebarProps {
  conversations: SidebarConversation[]
  selectedConversationId?: string
  includeDeleted: boolean
  archivedMode?: boolean
  canManageDeleted: boolean
  isLoading: boolean
  errorMessage: string | null
  onSelect: (conversationId: string) => void
  onDelete: (conversationId: string) => void
  onRestore: (conversationId: string) => void
  onArchive?: (conversationId: string, archived: boolean) => void
  onToggleIncludeDeleted: (nextValue: boolean) => void
  onToggleArchived?: (nextValue: boolean) => void
  /** Per-Dataset CHAT grant. Delete and restore both call endpoints that
   * require it, so a VIEW-only member reads the history without being offered
   * either. Defaults to true so existing callers keep their behaviour. */
  canModifyConversations?: boolean
  /** Collapse when the viewer has no stored preference (a canvas is open). */
  collapseByDefault?: boolean
  onNewConversation?: () => void
}

export function ChatSidebar({
  conversations,
  selectedConversationId,
  includeDeleted,
  archivedMode = false,
  canManageDeleted,
  isLoading,
  errorMessage,
  onSelect,
  onDelete,
  onRestore,
  onArchive,
  onToggleIncludeDeleted,
  onToggleArchived,
  canModifyConversations = true,
  onNewConversation,
  collapseByDefault = false,
}: ChatSidebarProps) {
  // The rail's collapse state used to reset on every mount. It now persists,
  // and `collapseByDefault` (a canvas sharing the viewport) only applies to
  // someone who has never set it — an explicit choice is never overridden.
  const [collapsed, setCollapsed] = useState(
    () => readCollapsePreference(RAIL_STORAGE_KEY) ?? collapseByDefault,
  )

  // The canvas resolves after this mounts, so the default cannot be read once
  // in the initialiser — it would always see "no canvas". Apply it when the
  // canvas actually appears, and only while the viewer has no stored choice.
  useEffect(() => {
    if (!collapseByDefault) return
    if (readCollapsePreference(RAIL_STORAGE_KEY) !== null) return
    setCollapsed(true)
  }, [collapseByDefault])
  const [query, setQuery] = useState('')
  const [openMenuId, setOpenMenuId] = useState<string | null>(null)
  const menuRef = useRef<HTMLDivElement | null>(null)

  const groups = useMemo(
    () => groupConversationsByDate(conversations, new Date(), query),
    [conversations, query],
  )
  const hasAnyConversations = conversations.length > 0
  const trashCount = includeDeleted ? deletedCount(conversations) : null

  useEffect(() => {
    if (!openMenuId) return

    function onPointerDown(event: MouseEvent) {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        setOpenMenuId(null)
      }
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') setOpenMenuId(null)
    }

    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [openMenuId])

  return (
    <aside aria-label="Conversation history" className="hx-rail" data-collapsed={collapsed ? '1' : '0'}>
      <div className="hx-head">
        <div className="hx-head__row">
          <span className="hx-head__title hx-hide-collapsed">Conversations</span>
          <span className="cx-meta figures hx-hide-collapsed hx-count">
            {conversations.length}
          </span>
          <div style={{ flex: 1 }} className="hx-hide-collapsed" />
          <Button variant="ghost"
            type="button"
            className="hx-icon"
            aria-label={collapsed ? 'Expand rail' : 'Collapse rail'}
            title={collapsed ? 'Expand rail' : 'Collapse rail'}
            onClick={() =>
              setCollapsed((value) => {
                // Using the toggle is the explicit choice that outranks any
                // default from here on.
                writeCollapsePreference(RAIL_STORAGE_KEY, !value)
                return !value
              })
            }
          >
            {collapsed ? <ChevronRight size={16} /> : <ChevronLeft size={16} />}
          </Button>
        </div>

        {onNewConversation ? (
          <Button variant="ghost"
            type="button"
            className="hx-newbtn"
            aria-label="New conversation"
            title="New conversation"
            onClick={onNewConversation}
          >
            <Plus size={14} />
            <span className="hx-hide-collapsed">New conversation</span>
            <div style={{ flex: 1 }} className="hx-hide-collapsed" />
            <span className="cx-kbd hx-hide-collapsed">⌘K</span>
          </Button>
        ) : null}

        <div className="hx-search-wrap hx-hide-collapsed">
          <Search size={14} className="hx-search-icon" aria-hidden="true" />
          <Input
            className="hx-search"
            placeholder="Search conversations"
            aria-label="Search conversations"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
      </div>

      {!collapsed ? (
        <div className="hx-list">
          {errorMessage ? (
            <p role="alert" className="hx-error">
              {errorMessage}
            </p>
          ) : null}

          {isLoading ? (
            <div className="hx-empty">Loading…</div>
          ) : groups.length === 0 ? (
            <div className="hx-empty">
              {query.trim() && hasAnyConversations ? (
                <>
                  No conversation titles match <b className="hx-query-match">{query.trim()}</b>.
                </>
              ) : (
                includeDeleted
                  ? 'Trash is empty.'
                  : archivedMode
                    ? 'No archived conversations.'
                    : 'No saved conversations yet.'
              )}
            </div>
          ) : (
            groups.map((group) => (
              <div key={group.label}>
                <div className="hx-grp">{group.label}</div>
                {group.items.map((conversation) => (
                  <div key={conversation.id} style={{ position: 'relative' }}>
                    <Button variant="ghost"
                      type="button"
                      className="hx-row"
                      data-on={conversation.id === selectedConversationId ? '1' : '0'}
                      aria-label={`${conversationTitle(conversation)} — ${conversationMeta(conversation, group.label)}`}
                      onClick={() => onSelect(conversation.id)}
                    >
                      <span className="hx-row__t" aria-hidden="true">{conversationTitle(conversation)}</span>
                      <span className="hx-row__m" aria-hidden="true">{conversationMeta(conversation, group.label)}</span>
                    </Button>

                    {canModifyConversations ? (
                      <Button variant="ghost"
                        type="button"
                        className="hx-row__more"
                        data-open={openMenuId === conversation.id ? '1' : '0'}
                        aria-label="Conversation actions"
                        aria-haspopup="menu"
                        aria-expanded={openMenuId === conversation.id}
                        onClick={(event) => {
                          event.stopPropagation()
                          setOpenMenuId((current) => (current === conversation.id ? null : conversation.id))
                        }}
                      >
                        <MoreVertical size={14} />
                      </Button>
                    ) : null}

                    {openMenuId === conversation.id ? (
                      <div
                        ref={menuRef}
                        className="dx-pop hx-menu"
                        role="menu"
                        style={{ right: 6, top: 34, left: 'auto' }}
                      >
                        {conversation.soft_deleted_at ? (
                          <Button variant="ghost"
                            type="button"
                            role="menuitem"
                            className="hx-menu-item"
                            onClick={() => {
                              onRestore(conversation.id)
                              setOpenMenuId(null)
                            }}
                          >
                            <RotateCcw size={14} />
                            Restore
                          </Button>
                        ) : (
                          <>
                          {onArchive ? (
                            <Button variant="ghost"
                              type="button"
                              role="menuitem"
                              className="hx-menu-item"
                              onClick={() => {
                                onArchive(conversation.id, !conversation.archived_at)
                                setOpenMenuId(null)
                              }}
                            >
                              {conversation.archived_at ? <RotateCcw size={14} /> : <Archive size={14} />}
                              {conversation.archived_at ? 'Unarchive' : 'Archive'}
                            </Button>
                          ) : null}
                          <Button variant="ghost"
                            type="button"
                            role="menuitem"
                            data-tone="danger"
                            className="hx-menu-item"
                            onClick={() => {
                              onDelete(conversation.id)
                              setOpenMenuId(null)
                            }}
                          >
                            <Trash2 size={14} />
                            Move to Trash
                          </Button>
                          </>
                        )}
                      </div>
                    ) : null}
                  </div>
                ))}
              </div>
            ))
          )}
        </div>
      ) : null}

      {onToggleArchived || canManageDeleted ? (
        <div className="hx-foot">
          {onToggleArchived ? (
            <Button variant="ghost"
              type="button"
              className="hx-trash"
              data-on={archivedMode ? '1' : '0'}
              aria-pressed={archivedMode}
              onClick={() => onToggleArchived(!archivedMode)}
            >
              <Archive size={14} />
              <span className="hx-hide-collapsed">Archived</span>
            </Button>
          ) : null}
          {canManageDeleted ? <Button variant="ghost"
            type="button"
            className="hx-trash"
            data-on={includeDeleted ? '1' : '0'}
            aria-pressed={includeDeleted}
            onClick={() => onToggleIncludeDeleted(!includeDeleted)}
          >
            <Trash2 size={14} />
            <span className="hx-hide-collapsed">Trash</span>
            <div style={{ flex: 1 }} className="hx-hide-collapsed" />
            {trashCount !== null ? <span className="cx-meta figures hx-hide-collapsed">{trashCount}</span> : null}
          </Button> : null}
        </div>
      ) : null}
    </aside>
  )
}
