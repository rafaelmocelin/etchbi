import { useContext, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'

import { Breadcrumbs } from '@/components/Breadcrumbs'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { Input } from '@/components/ui/input'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { listDashboards, type Dashboard } from '@/features/dashboards/api'
import { CapabilityContext } from '@/lib/useCapabilities'
import { useDatasetContext } from '@/lib/useDatasetContext'
import { routePath } from '@/lib/routePolicy'
import type { KeptAnswerGroup, Pin, SavedAnswerItem } from './api'
import {
  archiveKeptAnswer,
  archivePin,
  deleteKeptAnswer,
  getKeptAnswer,
  getPin,
  listPinDependencies,
  permanentlyErasePin,
  pinErrorDetail,
  listSavedAnswers,
  refreshKeptAnswer,
  restoreKeptAnswer,
  restorePin,
  setPinRefreshPaused,
  softDeletePin,
  triggerRefresh,
  unarchivePin,
  unarchiveKeptAnswer,
} from './api'
import { KeptAnswerInspector } from './KeptAnswerInspector'
import { PinLibraryCard } from './PinLibraryCard'
import { SavedAnswerCard, SavedAnswerDetail } from './SavedAnswer'
import {
  REFRESH_STALLED_AFTER_MS,
  deriveFreshness,
  filterKeptAnswerGroups,
  filterPins,
  formatRelativeAge,
  groupPinsByDashboard,
  groupStatusSummary,
  pinLocationLabel,
  resolveLinkedAnswer,
  sortPins,
  sortKeptAnswerGroups,
  widgetTypeLabel,
  type PinGroup,
  type SortMode,
} from './pinLibrary'

interface PinsPageProps {
  workspaceId: string
}

const SORT_LABELS: Record<SortMode, string> = {
  recent: 'Recent',
  title: 'Title A–Z',
  attention: 'Needs attention',
}

type LibraryView = 'active' | 'archived' | 'trash'

export function PinsPage({ workspaceId }: PinsPageProps) {
  const { datasetId } = useParams<{ datasetId: string }>()
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const capabilities = useContext(CapabilityContext)
  const canVerify = capabilities?.hasCapability('edit_semantic_layer') ?? true
  const canViewTrash = capabilities?.hasCapability('view_trace') ?? true
  const canManageWorkspace = capabilities?.hasCapability('manage_workspace') ?? true
  const datasetContext = useDatasetContext()

  const [pins, setPins] = useState<Pin[] | null>(null)
  const [groups, setGroups] = useState<KeptAnswerGroup[] | null>(null)
  const [dashboards, setDashboards] = useState<Dashboard[]>([])
  const [error, setError] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)

  const [query, setQuery] = useState(() => searchParams.get('q') ?? '')
  const linkedQuery = searchParams.get('q')
  useEffect(() => {
    if (linkedQuery !== null) setQuery(linkedQuery)
  }, [linkedQuery])
  const [viewMode, setViewMode] = useState<LibraryView>('active')
  const [groupBy, setGroupBy] = useState<'dashboard' | 'all'>('dashboard')
  const [sortMode, setSortMode] = useState<SortMode>('recent')
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set())
  const [refreshing, setRefreshing] = useState<Set<string>>(new Set())
  const [groupRefreshing, setGroupRefreshing] = useState<Set<string>>(new Set())
  const [groupRefreshErrors, setGroupRefreshErrors] = useState<Record<string, string>>({})
  const [groupItemRefreshErrors, setGroupItemRefreshErrors] = useState<Record<string, Record<string, string>>>({})
  const [inspectingGroup, setInspectingGroup] = useState<KeptAnswerGroup | null>(null)
  const [groupBusy, setGroupBusy] = useState<Set<string>>(new Set())
  const [inspecting, setInspecting] = useState<Pin | null>(null)
  const linkedPinId = searchParams.get('pin')
  const linkedAnswerId = searchParams.get('answer')
  const linkedVisual = searchParams.get('visual')
  const handledLinkedPin = useRef<string | null>(null)
  useEffect(() => {
    if (!linkedPinId || !pins || handledLinkedPin.current === linkedPinId) return
    const found = pins.find((pin) => pin.id === linkedPinId)
    if (!found) return
    handledLinkedPin.current = linkedPinId
    setInspecting(found)
  }, [linkedPinId, pins])
  // No "already handled" ref: under StrictMode the effect runs twice in dev, and a
  // ref guard would skip the second run after the first run's fetch was cancelled.
  useEffect(() => {
    if (!linkedAnswerId) return
    let cancelled = false
    getKeptAnswer(workspaceId, linkedAnswerId).then((answer) => {
      if (cancelled) return
      const target = resolveLinkedAnswer(answer, datasetId, linkedVisual)
      if (target.kind === 'unavailable') {
        setActionError(target.message)
        return
      }
      setInspectingGroup(target.kind === 'answer' ? target.answer : null)
      setInspecting(target.kind === 'visual' ? target.pin : null)
    }).catch(() => {
      if (!cancelled) setActionError('Could not open this saved Answer.')
    })
    return () => { cancelled = true }
  }, [linkedAnswerId, linkedVisual, workspaceId, datasetId])
  // Captured once per data load so freshness + grouping memos stay stable
  // between renders instead of churning on every `new Date()`.
  const [now, setNow] = useState(() => new Date())

  useEffect(() => {
    if (!datasetId) return
    let cancelled = false
    Promise.all([
      listSavedAnswers(
        workspaceId,
        datasetId,
        viewMode === 'trash'
          ? { includeDeleted: true, includeArchived: true }
          : viewMode === 'archived'
            ? { includeArchived: true }
            : undefined,
      ),
      // Dashboards drive client-side grouping but must never block the pins
      // list — tolerate a failure (or a non-array) and fall back to no groups.
      Promise.resolve(listDashboards(workspaceId, datasetId)).catch(() => [] as Dashboard[]),
    ])
      .then(([loadedItems, loadedDashboards]) => {
        if (cancelled) return
        setError(null)
        setNow(new Date())
        const items: SavedAnswerItem[] = Array.isArray(loadedItems) ? loadedItems : []
        const allGroups = items.filter((item): item is KeptAnswerGroup => item.kind === 'answer')
        const ownedPinIds = new Set(allGroups.flatMap((group) => group.items.map((item) => item.pin_id)))
        const allPins = items.flatMap((item) => item.kind === 'visual' ? [item.pin] : [])
          .filter((pin) => !ownedPinIds.has(pin.id) && pin.origin !== 'kept_answer_group')
        setGroups(allGroups.filter((group) => {
          if (viewMode === 'archived') return group.archived_at !== null
          if (viewMode === 'trash') return Boolean(group.soft_deleted_at)
          return group.archived_at === null && !group.soft_deleted_at
        }))
        setPins(
          allPins.filter((pin) => {
            if (viewMode === 'trash') return pin.soft_deleted_at !== null
            if (viewMode === 'archived') {
              return pin.soft_deleted_at === null && pin.archived_at != null
            }
            return pin.soft_deleted_at === null && pin.archived_at == null
          }),
        )
        setDashboards(Array.isArray(loadedDashboards) ? loadedDashboards : [])
      })
      .catch(() => {
        if (!cancelled) setError('Could not load Kept Answers.')
      })
    return () => {
      cancelled = true
    }
  }, [workspaceId, datasetId, viewMode])

  // Whole-library summary (unaffected by the current search).
  const librarySummary = useMemo(() => {
    const all = pins ?? []
    const grouped = groupPinsByDashboard(all, dashboards, now)
    return {
      total: all.length + (groups?.length ?? 0),
      dashboardCount: grouped.dashboardCount,
      notUsed: grouped.staging.length,
    }
  }, [pins, groups, dashboards, now])

  const filtered = useMemo(() => filterPins(pins ?? [], query), [pins, query])
  const filteredGroups = useMemo(() => sortKeptAnswerGroups(filterKeptAnswerGroups(groups ?? [], query), sortMode, now), [groups, query, sortMode, now])
  const grouped = useMemo(
    () => groupPinsByDashboard(filtered, dashboards, now),
    [filtered, dashboards, now],
  )
  const flatPins = useMemo(() => sortPins(filtered, sortMode, now), [filtered, sortMode, now])

  function toggleCollapsed(dashboardId: string) {
    setCollapsed((prev) => {
      const next = new Set(prev)
      if (next.has(dashboardId)) next.delete(dashboardId)
      else next.add(dashboardId)
      return next
    })
  }

  /**
   * Trigger a refresh and then actually wait for the answer.
   *
   * The previous version stamped `last_refresh_started_at` locally and stopped
   * there, so the card said "Refreshing…" until the page was reloaded by
   * hand — on success as much as on failure, and forever when no worker was
   * consuming the queue. Enqueueing is not the outcome; the refreshed pin is.
   */
  async function handleRefresh(pinId: string) {
    setActionError(null)
    setRefreshing((prev) => new Set(prev).add(pinId))
    const startedAt = new Date().toISOString()
    try {
      await triggerRefresh(workspaceId, pinId)
      setPins((prev) =>
        prev
          ? prev.map((p) =>
              p.id === pinId
                ? { ...p, last_refresh_started_at: startedAt, last_refresh_error: null }
                : p,
            )
          : prev,
      )
      const settled = await pollUntilRefreshed(workspaceId, pinId, startedAt)
      if (settled) {
        setPins((prev) => (prev ? prev.map((p) => (p.id === pinId ? settled : p)) : prev))
        setInspecting((current) => (current?.id === pinId ? settled : current))
      }
      // No `else`: the freshness derivation turns an unanswered refresh into
      // "Refresh did not finish" on its own once the start stamp ages out, so
      // there is nothing to invent here.
    } catch {
      setActionError('Could not start refresh.')
    } finally {
      setRefreshing((prev) => {
        const next = new Set(prev)
        next.delete(pinId)
        return next
      })
    }
  }

  /**
   * Stop or restart the background refresh for one Pin.
   *
   * This is the decision that used to be demanded up front, as three
   * time-reference modes that did nothing. It belongs here instead: pin the
   * answer first, then decide whether it should keep moving.
   */
  async function handleTogglePause(pinId: string, paused: boolean) {
    setActionError(null)
    try {
      const updated = await setPinRefreshPaused(workspaceId, pinId, paused)
      setPins((prev) => (prev ? prev.map((p) => (p.id === pinId ? updated : p)) : prev))
      setInspecting((current) => (current?.id === pinId ? updated : current))
    } catch {
      setActionError(paused ? 'Could not pause refresh.' : 'Could not resume refresh.')
    }
  }

  async function handleDelete(pinId: string) {
    setActionError(null)
    try {
      await softDeletePin(workspaceId, pinId)
      setPins((prev) => (prev ? prev.filter((p) => p.id !== pinId) : prev))
      setInspecting(null)
    } catch {
      setActionError('Could not move this Kept Answer to Trash.')
    }
  }

  async function handleOpenSource(pinId: string) {
    if (!datasetId) return
    const sourceId = pins?.find((pin) => pin.id === pinId)?.conversation_id
      ?? groups?.flatMap((group) => group.items).find((item) => item.pin_id === pinId)?.pin.conversation_id
      ?? (inspecting?.id === pinId ? inspecting.conversation_id : null)
    if (!sourceId) return
    navigate(routePath('datasetConversation', { datasetId, conversationId: sourceId }))
  }

  async function handleArchive(pinId: string) {
    setActionError(null)
    try {
      await archivePin(workspaceId, pinId)
      setPins((prev) => (prev ? prev.filter((pin) => pin.id !== pinId) : prev))
      setInspecting(null)
    } catch (caught) {
      const message = pinErrorDetail(caught) ?? 'Could not archive this Kept Answer.'
      setActionError(message)
      throw caught
    }
  }

  async function handleUnarchive(pinId: string) {
    setActionError(null)
    try {
      await unarchivePin(workspaceId, pinId)
      setPins((prev) => (prev ? prev.filter((pin) => pin.id !== pinId) : prev))
      setInspecting(null)
    } catch (caught) {
      setActionError(pinErrorDetail(caught) ?? 'Could not unarchive this Kept Answer.')
      throw caught
    }
  }

  async function handleRestore(pinId: string) {
    setActionError(null)
    try {
      await restorePin(workspaceId, pinId)
      setPins((prev) => (prev ? prev.filter((pin) => pin.id !== pinId) : prev))
    } catch (caught) {
      setActionError(pinErrorDetail(caught) ?? 'Could not restore this Kept Answer.')
    }
  }

  async function handlePermanentErase(pin: Pin) {
    setActionError(null)
    try {
      const dependencies = await listPinDependencies(workspaceId, pin.id)
      const dependencyWarning =
        dependencies.length === 0
          ? ''
          : ` It will also be removed from ${dependencies.length} ${dependencies.length === 1 ? 'report' : 'reports'}: ${dependencies.map((item) => item.title).join(', ')}.`
      if (
        !window.confirm(
          `Permanently erase “${pin.title}”?${dependencyWarning} This cannot be undone.`,
        )
      ) {
        return
      }
      await permanentlyErasePin(workspaceId, pin.id)
      setPins((prev) => (prev ? prev.filter((item) => item.id !== pin.id) : prev))
    } catch (caught) {
      setActionError(pinErrorDetail(caught) ?? 'Could not permanently erase this Kept Answer.')
    }
  }

  async function handleGroupRefresh(groupId: string) {
    setGroupRefreshErrors((prev) => ({ ...prev, [groupId]: '' }))
    setGroupRefreshing((prev) => new Set(prev).add(groupId))
    try {
      const response = await refreshKeptAnswer(workspaceId, groupId)
      const failures = response.items.filter((item) => item.status !== 'refreshed')
      setGroupItemRefreshErrors((prev) => ({
        ...prev,
        [groupId]: Object.fromEntries(failures.map((item) => [item.visual_id, item.error ?? 'Refresh failed.'])),
      }))
      setGroups((prev) => prev?.map((group) => group.id !== groupId ? group : {
        ...group,
        items: group.items.map((child) => {
          const outcome = response.items.find((item) => item.visual_id === child.visual_id)
          return outcome?.pin ? { ...child, pin: outcome.pin } : child
        }),
      }) ?? null)
      setInspectingGroup((current) => current?.id !== groupId ? current : {
        ...current,
        items: current.items.map((child) => {
          const outcome = response.items.find((item) => item.visual_id === child.visual_id)
          return outcome?.pin ? { ...child, pin: outcome.pin } : child
        }),
      })
      if (failures.length > 0 || response.status !== 'refreshed') {
        setGroupRefreshErrors((prev) => ({
          ...prev,
          [groupId]: `${failures.length} of ${response.items.length} visuals could not be refreshed. ${failures.map((item) => item.error).filter(Boolean).join(' ')}`,
        }))
      }
    } catch {
      setGroupRefreshErrors((prev) => ({ ...prev, [groupId]: 'Could not refresh this saved Answer.' }))
    } finally {
      setGroupRefreshing((prev) => { const next = new Set(prev); next.delete(groupId); return next })
    }
  }

  async function handleGroupLifecycle(groupId: string, action: 'archive' | 'unarchive' | 'restore' | 'delete') {
    setActionError(null)
    setGroupBusy((prev) => new Set(prev).add(groupId))
    try {
      if (action === 'archive') await archiveKeptAnswer(workspaceId, groupId)
      else if (action === 'unarchive') await unarchiveKeptAnswer(workspaceId, groupId)
      else if (action === 'restore') await restoreKeptAnswer(workspaceId, groupId)
      else await deleteKeptAnswer(workspaceId, groupId)
      setGroups((prev) => prev?.filter((group) => group.id !== groupId) ?? null)
      setInspectingGroup((current) => current?.id === groupId ? null : current)
    } catch (caught) {
      setActionError(pinErrorDetail(caught) ?? `Could not ${action} this saved Answer.`)
    } finally {
      setGroupBusy((prev) => { const next = new Set(prev); next.delete(groupId); return next })
    }
  }

  function updatePinInLibrary(updated: Pin) {
    setPins((prev) => (prev ? prev.map((pin) => (pin.id === updated.id ? updated : pin)) : prev))
    setInspecting(updated)
  }

  function openDashboard(dashboardId: string) {
    if (!datasetId) return
    navigate(routePath('dashboardDetail', { datasetId, dashboardId }))
  }

  return (
    <div className="kept-answers-page">
      {/* ── header ── */}
      <div className="kept-answers-header">
        <Breadcrumbs
          labels={datasetId && datasetContext?.name ? { [datasetId]: datasetContext.name } : {}}
        />
        <h1 className="kept-answers-title">
          Kept Answers
        </h1>
        {pins !== null && (pins.length > 0 || (groups?.length ?? 0) > 0) && (
          <p className="kept-answers-summary">
            {viewMode === 'active'
              ? summaryLine(librarySummary)
              : `${pins.length} ${viewMode === 'archived' ? 'archived' : 'deleted'} ${pins.length === 1 ? 'answer' : 'answers'}`}
          </p>
        )}
      </div>

      <LibraryViewTabs
        value={viewMode}
        canViewTrash={canViewTrash}
        onChange={(next) => {
          setViewMode(next)
          setPins(null)
          setGroups(null)
          setQuery('')
          setInspecting(null)
          setActionError(null)
        }}
      />

      {error && <p className="kept-answers-error">{error}</p>}

      {viewMode === 'active' && pins !== null && (pins.length > 0 || (groups?.length ?? 0) > 0) && (
        <Toolbar
          query={query}
          onQuery={setQuery}
          groupBy={groupBy}
          onGroupBy={setGroupBy}
          sortMode={sortMode}
          onSortMode={setSortMode}
        />
      )}

      {/* ── body ── */}
      {pins === null && !error && (
        <p className="kept-answers-loading">Loading…</p>
      )}

      {pins !== null && pins.length === 0 && (groups?.length ?? 0) === 0 && (
        <EmptyState
          data-testid="pins-empty-state"
          className="kept-answers-empty"
          title={viewMode === 'active'
              ? 'No Kept Answers yet'
              : viewMode === 'archived'
                ? 'No archived Kept Answers.'
                : 'Trash is empty.'}
          description={viewMode === 'active'
              ? 'Keep an Answer from a conversation to find it here and refresh it later.'
              : viewMode === 'archived'
                ? 'Archived answers stay out of active refresh and reuse until restored.'
                : 'Deleted answers remain recoverable until they are permanently erased.'}
        />
      )}

      {pins !== null && (pins.length > 0 || (groups?.length ?? 0) > 0) && filtered.length === 0 && filteredGroups.length === 0 && (
        <div
          data-testid="pins-no-matches"
          className="kept-answers-no-matches"
        >
          <p>No Kept Answers match “{query.trim()}”.</p>
        </div>
      )}

      {viewMode === 'active' && pins !== null && filtered.length > 0 && groupBy === 'dashboard' && (
        <div className="kept-answers-groups">
          {grouped.staging.length > 0 && (
            <StagingShelf
              pins={grouped.staging}
              now={now}
              refreshing={refreshing}
              onRefresh={handleRefresh}
              onTogglePause={handleTogglePause}
              onDelete={handleDelete}
              onInspect={setInspecting}
              onOpenChat={handleOpenSource}
            />
          )}
          {grouped.groups.map((group) => (
            <DashboardGroupBlock
              key={group.dashboardId}
              group={group}
              now={now}
              collapsed={collapsed.has(group.dashboardId)}
              onToggleCollapsed={() => toggleCollapsed(group.dashboardId)}
              refreshing={refreshing}
              onRefresh={handleRefresh}
              onTogglePause={handleTogglePause}
              onDelete={handleDelete}
              onInspect={setInspecting}
              onOpenChat={handleOpenSource}
              onOpenDashboard={() => openDashboard(group.dashboardId)}
            />
          ))}
        </div>
      )}

      {viewMode === 'active' && filteredGroups.length > 0 && (
        <section className="saved-answer-library" aria-label="Complete saved Answers">
          <h2>Complete Answers</h2>
          <div className="saved-answer-library__grid">
            {filteredGroups.map((group) => (
              <div key={group.id}>
                <SavedAnswerCard
                  answer={group}
                  datasetName={datasetContext?.name ?? 'Dataset'}
                  lifecycle="active"
                  busy={groupBusy.has(group.id) || groupRefreshing.has(group.id)}
                  onOpen={() => setInspectingGroup(group)}
                  onRefresh={() => void handleGroupRefresh(group.id)}
                  onArchive={() => void handleGroupLifecycle(group.id, 'archive')}
                  onUnarchive={() => void handleGroupLifecycle(group.id, 'unarchive')}
                  onRestore={() => void handleGroupLifecycle(group.id, 'restore')}
                  onDelete={() => void handleGroupLifecycle(group.id, 'delete')}
                />
                {groupRefreshErrors[group.id] ? <p role="alert" className="saved-answer-refresh-error">{groupRefreshErrors[group.id]}</p> : null}
              </div>
            ))}
          </div>
        </section>
      )}

      {viewMode === 'active' && pins !== null && filtered.length > 0 && groupBy === 'all' && (
        <div
          className="kept-answers-flat-grid"
        >
          {flatPins.map((pin) => (
            <PinLibraryCard
              key={pin.id}
              pin={pin}
              freshness={deriveFreshness(pin, now)}
              eyebrow={widgetTypeLabel(pin)}
              previewHeight={92}
              selectable={false}
              onRetryRefresh={() => handleRefresh(pin.id)}
              footerAction={
                <span
                  className={`kept-answers-location${pinLocationLabel(pin, dashboards) === 'Unused' ? ' is-unused' : ''}`}
                >
                  {pinLocationLabel(pin, dashboards)}
                </span>
              }
              menuSlot={
                <CardMenu
                  pinTitle={pin.title}
                  onInspect={() => setInspecting(pin)}
                  refreshing={refreshing.has(pin.id)}
                  onOpenChat={pin.conversation_id ? () => void handleOpenSource(pin.id) : null}
                  onRefresh={() => handleRefresh(pin.id)}
                  paused={pin.refresh_paused}
                  onTogglePause={() => handleTogglePause(pin.id, !pin.refresh_paused)}
                  onDelete={() => handleDelete(pin.id)}
                />
              }
            />
          ))}
        </div>
      )}

      {viewMode !== 'active' && pins !== null && (filtered.length > 0 || filteredGroups.length > 0) && (
        <LifecycleGrid
          pins={flatPins}
          now={now}
          mode={viewMode}
          canManageWorkspace={canManageWorkspace}
          onInspect={setInspecting}
          onUnarchive={handleUnarchive}
          onRestore={handleRestore}
          onDelete={handleDelete}
          onPermanentErase={handlePermanentErase}
        />
      )}

      {viewMode !== 'active' && filteredGroups.length > 0 ? (
        <section className="saved-answer-library" aria-label="Complete saved Answers">
          <div className="saved-answer-library__grid">
            {filteredGroups.map((group) => (
              <SavedAnswerCard
                key={group.id}
                answer={group}
                datasetName={datasetContext?.name ?? 'Dataset'}
                lifecycle={viewMode}
                busy={groupBusy.has(group.id)}
                onOpen={() => setInspectingGroup(group)}
                onRefresh={() => void handleGroupRefresh(group.id)}
                onArchive={() => void handleGroupLifecycle(group.id, 'archive')}
                onUnarchive={() => void handleGroupLifecycle(group.id, 'unarchive')}
                onRestore={() => void handleGroupLifecycle(group.id, 'restore')}
                onDelete={() => void handleGroupLifecycle(group.id, 'delete')}
              />
            ))}
          </div>
        </section>
      ) : null}

      {actionError && (
        <p role="alert" className="kept-answers-error kept-answers-action-error">
          {actionError}
        </p>
      )}
      <KeptAnswerInspector
        open={inspecting !== null}
        workspaceId={workspaceId}
        pin={inspecting}
        canVerify={canVerify}
        onOpenChange={(open) => {
          if (!open) setInspecting(null)
        }}
        onPinChanged={updatePinInLibrary}
        onRefresh={handleRefresh}
        onTogglePause={handleTogglePause}
        onArchived={handleArchive}
        onUnarchived={handleUnarchive}
        onDeleted={handleDelete}
        onOpenSource={inspecting?.conversation_id ? handleOpenSource : null}
      />
      <SavedAnswerDetail
        answer={inspectingGroup}
        datasetName={datasetContext?.name ?? 'Dataset'}
        open={inspectingGroup !== null}
        refreshing={Boolean(inspectingGroup && groupRefreshing.has(inspectingGroup.id))}
        itemErrors={inspectingGroup ? groupItemRefreshErrors[inspectingGroup.id] ?? {} : {}}
        onOpenChange={(open) => { if (!open) setInspectingGroup(null) }}
        onInspectPin={(pin) => { setInspectingGroup(null); setInspecting(pin) }}
        onOpenSource={(pin) => {
          if (datasetId && pin.conversation_id) {
            navigate(routePath('datasetConversation', { datasetId, conversationId: pin.conversation_id }))
          }
        }}
      />
    </div>
  )
}

function summaryLine(s: { total: number; dashboardCount: number; notUsed: number }): string {
  const parts = [`${s.total} saved ${s.total === 1 ? 'answer' : 'answers'}`]
  if (s.dashboardCount > 0) {
    parts[0] += ` across ${s.dashboardCount} ${s.dashboardCount === 1 ? 'report' : 'reports'}`
  }
  if (s.notUsed > 0) {
    parts.push(`${s.notUsed} not yet used`)
  }
  return parts.join(' · ')
}

function LibraryViewTabs({
  value,
  canViewTrash,
  onChange,
}: {
  value: LibraryView
  canViewTrash: boolean
  onChange: (view: LibraryView) => void
}) {
  const choices: Array<{ value: LibraryView; label: string }> = [
    { value: 'active', label: 'Active' },
    { value: 'archived', label: 'Archived' },
  ]
  if (canViewTrash) choices.push({ value: 'trash', label: 'Trash' })
  return (
    <div
      aria-label="Kept Answer lifecycle"
      role="tablist"
      className="kept-answers-tabs"
    >
      {choices.map((choice) => (
        <button
          key={choice.value}
          type="button"
          role="tab"
          aria-selected={value === choice.value}
          onClick={() => onChange(choice.value)}
          className="kept-answers-tab"
        >
          {choice.label}
        </button>
      ))}
    </div>
  )
}

function LifecycleGrid({
  pins,
  now,
  mode,
  canManageWorkspace,
  onInspect,
  onUnarchive,
  onRestore,
  onDelete,
  onPermanentErase,
}: {
  pins: Pin[]
  now: Date
  mode: Exclude<LibraryView, 'active'>
  canManageWorkspace: boolean
  onInspect: (pin: Pin) => void
  onUnarchive: (pinId: string) => void
  onRestore: (pinId: string) => void
  onDelete: (pinId: string) => void
  onPermanentErase: (pin: Pin) => void
}) {
  return (
    <CardGrid>
      {pins.map((pin) => {
        const changedAt = mode === 'archived' ? pin.archived_at : pin.soft_deleted_at
        return (
          <PinLibraryCard
            key={pin.id}
            pin={pin}
            freshness={deriveFreshness(pin, now)}
            eyebrow={widgetTypeLabel(pin)}
            selectable={false}
            footerAction={
            <span className="kept-answers-lifecycle-meta">
                {mode === 'archived' ? 'Archived' : 'Deleted'}
                {changedAt ? ` ${formatRelativeAge(changedAt, now)}` : ''}
              </span>
            }
            menuSlot={
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button variant="ghost"
                    type="button"
                    aria-label={`Actions for ${pin.title}`}
                    className="kept-answers-menu-trigger"
                  >
                    ⋯
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  {mode === 'archived' ? (
                    <>
                      <DropdownMenuItem onSelect={() => onInspect(pin)}>Inspect</DropdownMenuItem>
                      <DropdownMenuItem onSelect={() => onUnarchive(pin.id)}>
                        Unarchive
                      </DropdownMenuItem>
                      <DropdownMenuSeparator />
                      <DropdownMenuItem onSelect={() => onDelete(pin.id)}>
                        Move to Trash
                      </DropdownMenuItem>
                    </>
                  ) : (
                    <>
                      <DropdownMenuItem onSelect={() => onRestore(pin.id)}>
                        Restore
                      </DropdownMenuItem>
                      {canManageWorkspace ? (
                        <DropdownMenuItem onSelect={() => onPermanentErase(pin)}>
                          Permanently erase
                        </DropdownMenuItem>
                      ) : null}
                    </>
                  )}
                </DropdownMenuContent>
              </DropdownMenu>
            }
          />
        )
      })}
    </CardGrid>
  )
}

// ─── Toolbar ─────────────────────────────────────────────────────────────────

interface ToolbarProps {
  query: string
  onQuery: (q: string) => void
  groupBy: 'dashboard' | 'all'
  onGroupBy: (g: 'dashboard' | 'all') => void
  sortMode: SortMode
  onSortMode: (m: SortMode) => void
}

function Toolbar({
  query,
  onQuery,
  groupBy,
  onGroupBy,
  sortMode,
  onSortMode,
}: ToolbarProps) {
  return (
    <div
      className="kept-answers-toolbar"
    >
      <div className="kept-answers-search-wrap">
        <svg
          width="16"
          height="16"
          viewBox="0 0 24 24"
          fill="none"
          stroke="var(--muted)"
          strokeWidth="2"
          strokeLinecap="round"
          className="kept-answers-search-icon"
          aria-hidden="true"
        >
          <circle cx="11" cy="11" r="7" />
          <path d="M21 21l-4-4" />
        </svg>
        <Input
          type="search"
          aria-label="Search Kept Answers by title or question"
          placeholder="Search title or question…"
          value={query}
          onChange={(e) => onQuery(e.target.value)}
          className="kept-answers-search"
        />
      </div>

      <div
        role="group"
        aria-label="Group Kept Answers"
        className="kept-answers-segmented"
      >
        <button
          type="button"
          aria-pressed={groupBy === 'all'}
          className={`kept-answers-segment${groupBy === 'all' ? ' is-active' : ''}`}
          onClick={() => onGroupBy('all')}
        >
          All answers
        </button>
        <button
          type="button"
          aria-pressed={groupBy === 'dashboard'}
          className={`kept-answers-segment${groupBy === 'dashboard' ? ' is-active' : ''}`}
          onClick={() => onGroupBy('dashboard')}
        >
          By report
        </button>
      </div>

      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="outline"
            type="button"
            className="kept-answers-sort-trigger"
          >
            Sort: {SORT_LABELS[sortMode]}
            <svg
              width="12"
              height="12"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.4"
              strokeLinecap="round"
              aria-hidden="true"
            >
              <path d="M6 9l6 6 6-6" />
            </svg>
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start">
          {(Object.keys(SORT_LABELS) as SortMode[]).map((mode) => (
            <DropdownMenuItem key={mode} onSelect={() => onSortMode(mode)}>
              {SORT_LABELS[mode]}
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>

      <div className="kept-answers-toolbar-spacer" />

    </div>
  )
}

// ─── Staging shelf ───────────────────────────────────────────────────────────

interface ShelfProps {
  pins: Pin[]
  now: Date
  refreshing: Set<string>
  onRefresh: (id: string) => void
  onTogglePause: (id: string, paused: boolean) => void
  onDelete: (id: string) => void
  onInspect: (pin: Pin) => void
  onOpenChat: ((id: string) => void) | null
}

function StagingShelf({
  pins,
  now,
  refreshing,
  onRefresh,
  onTogglePause,
  onDelete,
  onInspect,
  onOpenChat,
}: ShelfProps) {
  return (
    <section
      aria-label="Not on any report"
      className="kept-answers-staging"
    >
      <div className="kept-answers-staging-heading">
        <svg
          width="16"
          height="16"
          viewBox="0 0 24 24"
          fill="none"
          stroke="var(--ink-soft)"
          strokeWidth="2"
          strokeLinecap="round"
          aria-hidden="true"
        >
          <path d="M4 7V5a2 2 0 0 1 2-2h2M20 7V5a2 2 0 0 0-2-2h-2M4 17v2a2 2 0 0 0 2 2h2M20 17v2a2 2 0 0 1-2 2h-2M9 12h6" />
        </svg>
        <span className="kept-answers-group-title">
          Not on any report
        </span>
        <span className="kept-answers-meta">
          {pins.length} Kept {pins.length === 1 ? 'Answer' : 'Answers'} · saved but not yet used
        </span>
        <div className="kept-answers-toolbar-spacer" />
      </div>
      <CardGrid>
        {pins.map((pin) => (
          <PinLibraryCard
            key={pin.id}
            pin={pin}
            freshness={deriveFreshness(pin, now)}
            eyebrow={widgetTypeLabel(pin)}
            selectable={false}
            onRetryRefresh={() => onRefresh(pin.id)}
            menuSlot={
              <CardMenu
                pinTitle={pin.title}
                onInspect={() => onInspect(pin)}
                refreshing={refreshing.has(pin.id)}
                onOpenChat={onOpenChat && pin.conversation_id ? () => onOpenChat(pin.id) : null}
                onRefresh={() => onRefresh(pin.id)}
                paused={pin.refresh_paused}
                onTogglePause={() => onTogglePause(pin.id, !pin.refresh_paused)}
                onDelete={() => onDelete(pin.id)}
              />
            }
          />
        ))}
      </CardGrid>
    </section>
  )
}

// ─── Dashboard group ─────────────────────────────────────────────────────────

interface GroupProps {
  group: PinGroup
  now: Date
  collapsed: boolean
  onToggleCollapsed: () => void
  refreshing: Set<string>
  onRefresh: (id: string) => void
  onTogglePause: (id: string, paused: boolean) => void
  onDelete: (id: string) => void
  onInspect: (pin: Pin) => void
  onOpenChat: ((id: string) => void) | null
  onOpenDashboard: () => void
}

function DashboardGroupBlock({
  group,
  now,
  collapsed,
  onToggleCollapsed,
  refreshing,
  onRefresh,
  onTogglePause,
  onDelete,
  onInspect,
  onOpenChat,
  onOpenDashboard,
}: GroupProps) {
  const status = groupStatusSummary(group)
  return (
    <section
      aria-label={group.dashboardTitle}
      className="kept-answers-group"
    >
      <div className="kept-answers-group-heading">
        <button
          type="button"
          onClick={onToggleCollapsed}
          aria-expanded={!collapsed}
          aria-label={`${collapsed ? 'Expand' : 'Collapse'} ${group.dashboardTitle}`}
          className={`kept-answers-collapse${collapsed ? ' is-collapsed' : ''}`}
        >
          <svg
            width="13"
            height="13"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.4"
            strokeLinecap="round"
            aria-hidden="true"
          >
            <path d="M6 9l6 6 6-6" />
          </svg>
        </button>
        <span className="kept-answers-group-dot" />
        <span className="kept-answers-group-title">
          {group.dashboardTitle}
        </span>
        <span className="kept-answers-meta">
          {group.pins.length} {group.pins.length === 1 ? 'answer' : 'answers'}
          {status ? ` · ${status}` : ''}
        </span>
        <div className="kept-answers-toolbar-spacer" />
        <Button variant="ghost"
          type="button"
          onClick={onOpenDashboard}
          className="kept-answers-open-report"
        >
          Open report
          <svg
            width="12"
            height="12"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            aria-hidden="true"
          >
            <path d="M7 17L17 7M9 7h8v8" />
          </svg>
        </Button>
      </div>
      {!collapsed && (
        <CardGrid>
          {group.pins.map((pin) => {
            const freshness = deriveFreshness(pin, now)
            return (
              <PinLibraryCard
                key={pin.id}
                pin={pin}
                freshness={freshness}
                eyebrow={widgetTypeLabel(pin)}
                selectable={false}
                onRetryRefresh={() => onRefresh(pin.id)}
                footerAction={
                  freshness.tier === 'stale' ? (
                    <Button variant="ghost"
                      type="button"
                      onClick={() => onRefresh(pin.id)}
                      disabled={refreshing.has(pin.id)}
                      className="kept-answers-refresh"
                    >
                      {refreshing.has(pin.id) ? 'Refreshing…' : 'Refresh'}
                    </Button>
                  ) : undefined
                }
                menuSlot={
                  <CardMenu
                    pinTitle={pin.title}
                    onInspect={() => onInspect(pin)}
                    refreshing={refreshing.has(pin.id)}
                    onOpenChat={onOpenChat && pin.conversation_id ? () => onOpenChat(pin.id) : null}
                    onRefresh={() => onRefresh(pin.id)}
                    paused={pin.refresh_paused}
                    onTogglePause={() => onTogglePause(pin.id, !pin.refresh_paused)}
                    onDelete={() => onDelete(pin.id)}
                  />
                }
              />
            )
          })}
        </CardGrid>
      )}
    </section>
  )
}

function CardGrid({ children }: { children: React.ReactNode }) {
  return (
    <div
      className="kept-answers-grid"
    >
      {children}
    </div>
  )
}

// ─── Refresh polling ─────────────────────────────────────────────────────────

/** How long to wait for a queued refresh before letting the card speak for
 * itself. Matches `REFRESH_STALLED_AFTER_MS` so the two never disagree. */
const REFRESH_POLL_TIMEOUT_MS = REFRESH_STALLED_AFTER_MS
const REFRESH_POLL_INTERVAL_MS = 1_500

/**
 * Re-read one pin until its refresh resolves, or give up and let the freshness
 * derivation report the stall.
 *
 * Returns the settled pin, or `null` if it never settled. "Settled" means the
 * worker touched it after we asked — a newer `last_refreshed_at`, or an error
 * to show. Both are answers; only silence is not.
 */
async function pollUntilRefreshed(
  workspaceId: string,
  pinId: string,
  startedAtIso: string,
): Promise<Pin | null> {
  const startedAt = Date.parse(startedAtIso)
  const deadline = Date.now() + REFRESH_POLL_TIMEOUT_MS
  while (Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, REFRESH_POLL_INTERVAL_MS))
    let pin: Pin
    try {
      pin = await getPin(workspaceId, pinId)
    } catch {
      return null
    }
    if (pin.last_refresh_error) return pin
    const refreshedAt = pin.last_refreshed_at ? Date.parse(pin.last_refreshed_at) : null
    if (refreshedAt !== null && refreshedAt >= startedAt) return pin
  }
  return null
}

// ─── Per-card menu ───────────────────────────────────────────────────────────

interface CardMenuProps {
  pinTitle: string
  onInspect: () => void
  refreshing: boolean
  onOpenChat: (() => void) | null
  onRefresh: () => void
  /** Whether this Pin's scheduled refresh is currently paused by a person. */
  paused: boolean
  onTogglePause: () => void
  onDelete: () => void
}

function CardMenu({
  pinTitle,
  onInspect,
  refreshing,
  onOpenChat,
  onRefresh,
  paused,
  onTogglePause,
  onDelete,
}: CardMenuProps) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" type="button" aria-label={`Actions for ${pinTitle}`} className="kept-answers-menu-trigger">
          ⋯
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuItem onSelect={() => onInspect()}>Inspect and use</DropdownMenuItem>
        {onOpenChat !== null && (
          <DropdownMenuItem onSelect={() => onOpenChat()}>
            Open source conversation
          </DropdownMenuItem>
        )}
        <DropdownMenuItem disabled={refreshing} onSelect={() => onRefresh()}>
          {refreshing ? 'Refreshing…' : 'Refresh now'}
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={() => onTogglePause()}>
          {paused ? 'Resume refresh' : 'Pause refresh'}
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => onDelete()}>Move to Trash</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
