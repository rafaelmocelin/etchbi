import { preferChat, datasetTitle, sourceLabel } from '@/features/datasets/datasetIndex'
import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { listConversations, type ConversationSummary } from '@/features/chat/api'
import {
  listDashboards,
  type Dashboard,
} from '@/features/dashboards/api'
import { listDatasets, type DatasetListItem } from '@/features/datasets/api'
import { listPins, type Pin } from '@/features/pins/api'
import { getActiveWorkspaceId } from '@/lib/auth'
import type { CapabilityString } from '@/lib/capabilities'
import { resolveDatasetPrimaryDestination, routePath } from '@/lib/routePolicy'
import { useCapabilities } from '@/lib/useCapabilities'
import {
  commandPaletteFilter,
  type PaletteGroupResult,
  type PaletteItem,
} from '@/components/commandPaletteFilter'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Button } from '@/components/ui/button'

const RECENTS_STORAGE_KEY = 'etchbi.palette.recents'
const MAX_RECENTS = 20

interface CommandPaletteProps {
  currentDatasetId: string | null
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function CommandPalette(props: CommandPaletteProps) {
  if (!props.open) return null
  // Keep the field mounted while a Dataset route finishes opening. Never
  // carry a query across workspace changes or after closing the dialog.
  const workspaceId = getActiveWorkspaceId()
  return <PaletteSession key={workspaceId} {...props} workspaceId={workspaceId} />
}

function PaletteSession({
  workspaceId, currentDatasetId, onOpenChange,
}: CommandPaletteProps & { workspaceId: string }) {
  const navigate = useNavigate()
  const inputRef = useRef<HTMLInputElement>(null)
  const listId = useId()
  const [query, setQuery] = useState('')
  const [attempt, setAttempt] = useState(0)
  const { hasCapability } = useCapabilities()
  const canChatWorkspace = hasCapability('chat_dataset')
  const request = useMemo(
    () => ({ workspaceId, currentDatasetId, hasCapability, attempt }),
    [workspaceId, currentDatasetId, hasCapability, attempt],
  )
  const [response, setResponse] = useState<{ request: typeof request; data: WorkspacePaletteLoad } | null>(null)
  // Drop stale options immediately, even before the new request starts.
  const results = response?.request === request ? response.data : null

  useEffect(() => {
    inputRef.current?.focus()
    let cancelled = false
    void loadWorkspaceItems(request.workspaceId, request.hasCapability, request.currentDatasetId).then((data) => {
      if (!cancelled) setResponse({ request, data })
    })

    return () => {
      cancelled = true
    }
  }, [request])

  const recentIds = readRecentIds()
  const recentRanks = new Map(recentIds.map((id, index) => [id, index]))
  const currentDatasetCanChat =
    currentDatasetId === null ? canChatWorkspace : results?.chatDatasetIds.has(currentDatasetId) === true
  const items = [
    ...(results?.items ?? []),
    ...buildActionItems(currentDatasetId, currentDatasetCanChat, hasCapability),
  ].map((item) => ({
    ...item,
    recentRank: recentRanks.get(item.id),
  }))

  const groups = commandPaletteFilter(items, query)
  const visibleItems = flattenGroups(groups)
  const [activeIndex, setActiveIndex] = useState(0)
  const activeItem = visibleItems[activeIndex] ?? visibleItems[0]
  const activeId = activeItem && listId + '-' + activeItem.id

  useEffect(() => {
    if (activeId) document.getElementById(activeId)?.scrollIntoView?.({ block: 'nearest' })
  }, [activeId])

  function retry() {
    setActiveIndex(0)
    setAttempt((n) => n + 1)
  }

  async function handleSelect(item: PaletteItem) {
    onOpenChange(false)

    if (item.type === 'action') {
      await runAction(item.actionId ?? '', currentDatasetId, navigate)
      return
    }

    if (item.href) {
      writeRecentId(item.id)
      navigate(item.href)
    }
  }

  function handleKeyDown(event: React.KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing) return
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      if (visibleItems.length === 0) return
      setActiveIndex((index) => (index + 1) % visibleItems.length)
      return
    }

    if (event.key === 'ArrowUp') {
      event.preventDefault()
      if (visibleItems.length === 0) return
      setActiveIndex((index) => (index - 1 + visibleItems.length) % visibleItems.length)
      return
    }

    if (event.key === 'Enter') {
      event.preventDefault()
      if (activeItem) void handleSelect(activeItem)
      return
    }

    if (event.key === 'Escape') {
      event.preventDefault()
      onOpenChange(false)
    }
  }

  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent
        aria-describedby={undefined}
        className="shell-command-dialog"
        style={{
          maxWidth: 720,
          padding: 0,
          overflow: 'hidden',
        }}
      >
        <DialogHeader className="shell-command-header">
          <DialogTitle className="shell-command-title">
            Search and actions
          </DialogTitle>
        </DialogHeader>

        <div style={{ padding: 20, paddingTop: 12 }}>
          <Input
            ref={inputRef}
            role="combobox"
            aria-label="Search commands"
            aria-expanded="true"
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={activeId}
            autoComplete="off"
            placeholder="Search conversations, Kept Answers, reports, or actions"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value)
              setActiveIndex(0)
            }}
            onKeyDown={handleKeyDown}
          />

          {!results ? (
            <p role="status" className="shell-command-empty">Loading results…</p>
          ) : results.partial ? (
            <div className="shell-command-empty">
              <span role="status">Some results couldn’t load.</span>
              <Button type="button" variant="ghost" onClick={retry}>Try again</Button>
            </div>
          ) : groups.length === 0 ? (
            <p role="status" className="shell-command-empty">
              {query.trim() ? 'No matches found.' : 'Type to search this workspace.'}
            </p>
          ) : null}
          <div
            id={listId}
            role="listbox"
            aria-label="Command results"
            aria-busy={results === null}
            style={{
              marginTop: 14,
              maxHeight: 'min(420px, 50dvh)',
              overflowY: 'auto',
              display: 'flex',
              flexDirection: 'column',
              gap: 14,
            }}
          >
            {groups.map((group) => (
              <PaletteGroup
                key={group.key}
                listId={listId}
                group={group}
                activeItemId={activeItem?.id ?? null}
                onSelect={handleSelect}
              />
            ))}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}

function PaletteGroup({
  listId,
  group,
  activeItemId,
  onSelect,
}: {
  listId: string
  group: PaletteGroupResult
  activeItemId: string | null
  onSelect: (item: PaletteItem) => void | Promise<void>
}) {
  return (
    <section role="group" aria-label={group.label}>
      <p
        className="shell-command-group-label"
        style={{
          margin: '0 0 8px',
          padding: '0 4px',
        }}
      >
        {group.label}
      </p>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        {group.items.map((item) => {
          const selected = item.id === activeItemId
          return (
            <button
              key={item.id}
              id={listId + '-' + item.id}
              tabIndex={-1}
              role="option"
              aria-selected={selected}
              className={`shell-command-option${selected ? ' is-selected' : ''}`}
              onClick={() => {
                void onSelect(item)
              }}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 12,
                width: '100%',
                padding: '12px 14px',
                textAlign: 'left',
              }}
            >
              <span className="shell-command-option-title">
                {item.label}
              </span>
              {item.parentDatasetName ? (
                <span className="shell-command-option-meta">
                  {item.parentDatasetName}
                </span>
              ) : null}
            </button>
          )
        })}
      </div>
    </section>
  )
}

interface WorkspacePaletteLoad {
  items: PaletteItem[]
  chatDatasetIds: ReadonlySet<string>
  partial: boolean
}

async function loadWorkspaceItems(
  workspaceId: string,
  hasCapability: (capability: CapabilityString) => boolean,
  currentDatasetId: string | null,
): Promise<WorkspacePaletteLoad> {
  let partial = false
  async function safeLoad<T>(loader: () => Promise<T[]>): Promise<T[]> {
    try {
      return await loader()
    } catch {
      partial = true
      return []
    }
  }
  const datasets = await safeLoad(() => listDatasets(workspaceId))
  const canLoadConversations = hasCapability('chat_dataset')
  const canLoadPins = hasCapability('pin_create')
  const canLoadDashboards = hasCapability('dashboard_view')
  const nestedItems = await Promise.all(
    datasets.map(async (dataset) => {
      const [conversations, pins, dashboards] = await Promise.all([
        dataset.id === currentDatasetId && canLoadConversations
          ? safeLoad(() => listConversations(dataset.id))
          : Promise.resolve([]),
        dataset.id === currentDatasetId && canLoadPins
          ? safeLoad(() => listPins(workspaceId, dataset.id)) : Promise.resolve([]),
        dataset.id === currentDatasetId && canLoadDashboards
          ? safeLoad(() => listDashboards(workspaceId, dataset.id))
          : Promise.resolve([]),
      ])

      return buildDatasetItems(
        dataset,
        conversations,
        pins,
        dashboards,
        hasCapability,
      )
    }),
  )

  return {
    partial,
    items: nestedItems.flat(),
    chatDatasetIds: new Set(
      datasets.filter((dataset) => preferChat(dataset)).map((dataset) => dataset.id),
    ),
  }
}

function buildDatasetItems(
  dataset: DatasetListItem,
  conversations: ConversationSummary[] | [],
  pins: Pin[] | [],
  dashboards: Dashboard[] | [],
  hasCapability: (capability: CapabilityString) => boolean,
): PaletteItem[] {
  const primary = resolveDatasetPrimaryDestination(
    dataset.id,
    hasCapability,
    preferChat(dataset),
  )
  return [
    {
      id: `dataset:${dataset.id}`,
      type: 'dataset',
      label: datasetTitle(dataset),
      parentDatasetName: sourceLabel(dataset),
      href: primary.path,
    },
    ...conversations
      .filter((conversation) => !conversation.soft_deleted_at)
      .map((conversation) => ({
        id: `conversation:${conversation.id}`,
        type: 'conversation' as const,
        datasetId: dataset.id,
        label: conversation.title?.trim() || 'Untitled conversation',
        parentDatasetName: datasetTitle(dataset),
        href: routePath('datasetConversation', { datasetId: dataset.id, conversationId: conversation.id }),
      })),
    ...pins
      .filter((pin) => !pin.soft_deleted_at)
      .map((pin) => ({
        id: `pin:${pin.id}`,
        type: 'pin' as const,
        datasetId: dataset.id,
        label: pin.title,
        parentDatasetName: datasetTitle(dataset),
        href: `${routePath('datasetPins', { datasetId: dataset.id })}?q=${encodeURIComponent(pin.title)}&pin=${encodeURIComponent(pin.id)}`,
      })),
    ...dashboards
      .filter((dashboard) => !dashboard.soft_deleted_at)
      .map((dashboard) => ({
        id: `dashboard:${dashboard.id}`,
        type: 'dashboard' as const,
        datasetId: dataset.id,
        label: dashboard.title,
        parentDatasetName: datasetTitle(dataset),
        href: dashboard.authoring_conversation_id && preferChat(dataset) && hasCapability('chat_dataset')
          ? routePath('datasetConversation', {
              datasetId: dataset.id,
              conversationId: dashboard.authoring_conversation_id,
            })
          : routePath('dashboardDetail', { datasetId: dataset.id, dashboardId: dashboard.id }),
      })),
  ]
}

function buildActionItems(
  currentDatasetId: string | null,
  currentDatasetCanChat: boolean,
  hasCapability: (capability: CapabilityString) => boolean,
): PaletteItem[] {
  const candidates: Array<PaletteItem & {
    capability: CapabilityString
    resourceAllowed?: boolean
  }> = [
    {
      id: 'action:go-chat',
      type: 'action',
      label: 'New conversation',
      keywords: ['new conversation', 'go conversation'],
      actionId: 'go-chat',
      quickAction: true,
      capability: 'chat_dataset',
      resourceAllowed: currentDatasetCanChat,
    },
    {
      id: 'action:add-connection',
      type: 'action',
      label: 'Add connection',
      keywords: ['add connection', 'new connection'],
      actionId: 'add-connection',
      quickAction: true,
      capability: 'manage_connections',
    },
    {
      id: 'action:go-pins',
      type: 'action',
      label: 'Go to Kept Answers',
      keywords: ['kept answers'],
      actionId: 'go-pins',
      capability: 'pin_create',
    },
    {
      id: 'action:go-dashboards',
      type: 'action',
      label: 'Go to reports',
      keywords: ['reports'],
      actionId: 'go-dashboards',
      capability: 'dashboard_view',
    },
    {
      id: 'action:new-report',
      type: 'action',
      label: 'New report',
      keywords: ['new report'],
      actionId: 'new-report',
      capability: 'chat_dataset',
      resourceAllowed: currentDatasetCanChat && hasCapability('dashboard_edit'),
    },
    {
      id: 'action:switch-dataset',
      type: 'action',
      label: currentDatasetId ? 'Switch dataset' : 'Browse datasets',
      keywords: ['switch dataset'],
      actionId: 'switch-dataset',
      capability: 'view_dataset',
    },
  ]
  return candidates
    .filter(
      ({ capability, resourceAllowed = true }) =>
        resourceAllowed && hasCapability(capability),
    )
    .map(
      (candidate): PaletteItem => ({
        id: candidate.id,
        type: candidate.type,
        label: candidate.label,
        keywords: candidate.keywords,
        actionId: candidate.actionId,
        quickAction: candidate.quickAction,
      }),
    )
}

async function runAction(
  actionId: string,
  currentDatasetId: string | null,
  navigate: ReturnType<typeof useNavigate>,
): Promise<void> {
  if (actionId === 'go-chat') {
    navigate(currentDatasetId ? routePath('datasetChat', { datasetId: currentDatasetId }) : routePath('datasets'))
    return
  }

  if (actionId === 'add-connection') {
    navigate(routePath('connections'))
    return
  }

  if (actionId === 'go-pins') {
    navigate(currentDatasetId ? routePath('datasetPins', { datasetId: currentDatasetId }) : routePath('datasets'))
    return
  }

  if (actionId === 'go-dashboards') {
    navigate(currentDatasetId ? routePath('datasetDashboards', { datasetId: currentDatasetId }) : routePath('datasets'))
    return
  }

  if (actionId === 'new-report') {
    if (!currentDatasetId) {
      navigate(routePath('datasets'))
      return
    }

    navigate(routePath('datasetChat', { datasetId: currentDatasetId }))
    return
  }

  if (actionId === 'switch-dataset') {
    navigate(routePath('datasets'))
    return
  }

}

function flattenGroups(groups: PaletteGroupResult[]): PaletteItem[] {
  return groups.flatMap((group) => group.items)
}

function readRecentIds(): string[] {
  try {
    const raw = window.localStorage.getItem(RECENTS_STORAGE_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw) as unknown
    return Array.isArray(parsed) ? parsed.filter((value): value is string => typeof value === 'string') : []
  } catch {
    return []
  }
}

function writeRecentId(id: string): void {
  try {
    const next = [id, ...readRecentIds().filter((currentId) => currentId !== id)].slice(
      0,
      MAX_RECENTS,
    )
    window.localStorage.setItem(RECENTS_STORAGE_KEY, JSON.stringify(next))
  } catch {
    // localStorage is optional in some browser modes
  }
}
