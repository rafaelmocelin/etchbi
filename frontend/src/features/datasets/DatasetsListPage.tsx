import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { Select } from '@/components/ui/select'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip'
import type { ReactElement } from 'react'
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  ChevronDown,
  Database,
  LayoutGrid,
  MessageSquare,
  MoreHorizontal,
  Bookmark,
  Plug,
  Plus,
  Rows3,
  Search,
  Settings,
  Table2,
  X,
} from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'

import { fileImportPath } from '@/features/imports/importModel'
import { OfflineViewerLink } from '@/features/imports/OfflineViewerLink'
import type { DatasetListItem, SharedDashboardListItem } from './api'
import { listDatasets, listSharedDashboards, provisionSampleDataset } from './api'
import type {
  DatasetFilterKey,
  DatasetGroup,
  DatasetGrouping,
  DatasetSortKey,
  DatasetView,
  HighlightSegment,
} from './datasetIndex'
import {
  DATASET_FILTERS,
  DATASET_GROUPINGS,
  attentionPrimaryAction,
  attentionSummary,
  buildDatasetIndex,
  canContinueConfiguration,
  datasetTitle,
  formatRelativeOpened,
  formatRowCount,
  highlightSegments,
  isDatasetGrouping,
  isDatasetView,
  preferChat,
  qualifiedName,
  sourceLabel,
  sparkBars,
  statusPills,
  subtitleLine,
} from './datasetIndex'
import type { CapabilityString } from '@/lib/capabilities'
import { resolveDatasetPrimaryDestination, routePath } from '@/lib/routePolicy'
import { useCapabilities } from '@/lib/useCapabilities'

interface DatasetsListPageProps {
  workspaceId: string
}

const FILTER_LABELS: Record<DatasetFilterKey, string> = {
  all: 'All',
  attention: 'Needs attention',
  recent: 'Recent',
  samples: 'Samples',
}

const GROUPING_LABELS: Record<DatasetGrouping, string> = {
  connection: 'Group: connection',
  none: 'Group: none',
  status: 'Group: status',
}

const SORT_LABELS: Record<DatasetSortKey, string> = {
  name: 'Dataset name',
  rows: 'Rows',
  uses: 'Reports + kept answers',
  recent: 'Last opened',
  status: 'Status',
}

const GROUPING_OPTIONS = DATASET_GROUPINGS.map((key) => ({ value: key, label: GROUPING_LABELS[key] }))
const SORT_OPTIONS = Object.entries(SORT_LABELS).map(([value, label]) => ({ value, label }))

// ── persistence (grouping + view, per workspace) ─────────────────────────────

function prefKey(workspaceId: string, name: string): string {
  return `etchbi.datasets.${name}.${workspaceId}`
}

function readStored(store: 'local' | 'session', key: string): string | null {
  try {
    const target = store === 'local' ? window.localStorage : window.sessionStorage
    return target?.getItem(key) ?? null
  } catch {
    // Storage can be unavailable (private browsing, blocked cookies) — the page
    // simply falls back to its defaults.
    return null
  }
}

function writeStored(store: 'local' | 'session', key: string, value: string): void {
  try {
    const target = store === 'local' ? window.localStorage : window.sessionStorage
    target?.setItem(key, value)
  } catch {
    // Same as above — persistence is a nicety, never a requirement.
  }
}

// ── small presentational pieces ─────────────────────────────────────────────

function Highlighted({ text, query }: { text: string; query: string }) {
  const segments: HighlightSegment[] = highlightSegments(text, query)
  return (
    <>
      {segments.map((segment, index) =>
        segment.match ? (
          <span className="dsi-mark" key={index}>
            {segment.text}
          </span>
        ) : (
          <Fragment key={index}>{segment.text}</Fragment>
        ),
      )}
    </>
  )
}

function UsesStat({ kind, count }: { kind: 'dashboards' | 'pins'; count: number }) {
  return (
    <span className="dsi-use">
      {kind === 'dashboards' ? <LayoutGrid aria-hidden="true" /> : <Bookmark aria-hidden="true" />}
      <span>{count}</span>
    </span>
  )
}

function StatusPills({ dataset }: { dataset: DatasetListItem }) {
  const pills = statusPills(dataset)
  if (pills.length === 0) return null
  return (
    <>
      {pills.map((pill) => (
        <span
          key={pill.key}
          data-testid={pill.testId}
          className={`dsi-pill dsi-pill--${pill.tone}`}
        >
          {pill.label}
        </span>
      ))}
    </>
  )
}

function DatasetIconTooltip({ label, children }: { label: string; children: ReactElement }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>{children}</TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  )
}

// ── row ─────────────────────────────────────────────────────────────────────

interface RowProps {
  dataset: DatasetListItem
  query: string
  now: number
  isCursor: boolean
  isMenuOpen: boolean
  hasCapability: (capability: CapabilityString) => boolean
  onToggleMenu: (datasetId: string) => void
  registerRef: (datasetId: string, node: HTMLElement | null) => void
}

function DatasetRow({
  dataset,
  query,
  now,
  isCursor,
  isMenuOpen,
  hasCapability,
  onToggleMenu,
  registerRef,
}: RowProps) {
  const name = qualifiedName(dataset)
  const lastOpened = formatRelativeOpened(dataset.last_opened_at, now)
  const wrapClasses = ['dsi-rowwrap']
  if (isCursor) wrapClasses.push('is-cursor')
  if (isMenuOpen) wrapClasses.push('is-menu-open')
  // UX-006 Slice C item 1: the primary destination is capability-derived —
  // Admin/Member land on Chat, but a Viewer (no chat_dataset) lands on
  // Dashboards instead, never on a route the forbidden screen would just
  // bounce them straight back out of.
  const primary = resolveDatasetPrimaryDestination(
    dataset.id,
    hasCapability,
    preferChat(dataset),
  )
  const canChat = hasCapability('chat_dataset') && dataset.can_chat
  const canViewDashboards = hasCapability('dashboard_view')
  const canViewSettings = hasCapability('view_dataset')
  const canViewConnection = dataset.engine !== 'file' && hasCapability('view_connections')
  const canViewPins = hasCapability('pin_create')
  const canContinue = canContinueConfiguration(
    dataset,
    hasCapability('run_configurator'),
  )

  return (
    <tr
      className={wrapClasses.join(' ')}
      ref={(node) => registerRef(dataset.id, node)}
    >
      <td className="dsi-name-cell">
        <Link
          className={isCursor ? 'dsi-row is-cursor' : 'dsi-row'}
          data-testid="dataset-card"
          to={primary.path}
          aria-label={`${name} on ${sourceLabel(dataset)} — ${primary.verb}`}
        >
          <span className="dsi-row-name">
          <span className="dsi-row-table">
            <Highlighted text={name} query={query} />
          </span>
          <StatusPills dataset={dataset} />
          <span className="dsi-row-src">
            <span className="dsi-row-conn">
              <Highlighted text={sourceLabel(dataset)} query={query} />
            </span>
            <span>· {dataset.column_count ?? '—'} columns</span>
          </span>
          </span>
        </Link>
      </td>
      <td className={dataset.row_count === null ? 'dsi-num is-dim' : 'dsi-num'}>
          {formatRowCount(dataset.row_count)}
      </td>
      <td className="dsi-num">{dataset.dashboard_count}</td>
      <td className="dsi-num">{dataset.pin_count}</td>
      <td
          className={
            lastOpened === 'never'
              ? 'dsi-num dsi-num--left is-dim'
              : 'dsi-num dsi-num--left'
          }
        >
          {lastOpened}
      </td>

      {/* Kept outside the row anchor: interactive controls must not nest inside
          a link, and this is also why they never trigger row navigation. */}
      <td className="dsi-row-acts-cell">
      <span className="dsi-row-acts">
        {canChat && (
          <DatasetIconTooltip label={dataset.model_setup ? 'Open conversations' : 'Ask a question'}>
            <Link
              className="dsi-ibtn"
              to={routePath('datasetChat', { datasetId: dataset.id })}
              aria-label={dataset.model_setup ? `Conversations for ${name}` : `Ask a question about ${name}`}
            >
              <MessageSquare aria-hidden="true" />
            </Link>
          </DatasetIconTooltip>
        )}
        {canViewDashboards && (
          <DatasetIconTooltip label="View reports">
            <Link
              className="dsi-ibtn"
              to={routePath('datasetDashboards', { datasetId: dataset.id })}
              aria-label={`Reports for ${name}`}
            >
              <LayoutGrid aria-hidden="true" />
            </Link>
          </DatasetIconTooltip>
        )}
        {canViewSettings && (
          <DatasetIconTooltip label="Dataset settings">
            <Link
              className="dsi-ibtn"
              to={routePath('datasetSettings', { datasetId: dataset.id })}
              aria-label={`Settings for ${name}`}
            >
              <Settings aria-hidden="true" />
            </Link>
          </DatasetIconTooltip>
        )}
        <DatasetIconTooltip label="More actions">
          <Button variant="ghost"
            type="button"
            className="dsi-ibtn"
            aria-label={`More actions for ${name}`}
            aria-haspopup="menu"
            aria-expanded={isMenuOpen}
            onClick={() => onToggleMenu(dataset.id)}
          >
            <MoreHorizontal aria-hidden="true" />
          </Button>
        </DatasetIconTooltip>
      </span>

      {isMenuOpen && (
        <div className="dsi-menu" role="menu" aria-label={`More actions for ${name}`}>
          {canContinue && (
            <Link
              role="menuitem"
              className="dsi-menu-item"
              to={routePath('datasetConfigure', { datasetId: dataset.id })}
            >
              Continue configuration
            </Link>
          )}
          {canViewConnection && (
            <Link
              role="menuitem"
              className="dsi-menu-item"
              to={routePath('connectionDetail', { connectionId: dataset.connection_id })}
            >
              Open connection
            </Link>
          )}
          {canViewPins && (
            <Link
              role="menuitem"
              className="dsi-menu-item"
              to={routePath('datasetPins', { datasetId: dataset.id })}
            >
              View Kept Answers
            </Link>
          )}
          <button
            type="button"
            role="menuitem"
            className="dsi-menu-item"
            onClick={() => {
              void navigator.clipboard?.writeText(dataset.id)
              onToggleMenu(dataset.id)
            }}
          >
            Copy dataset id
          </button>
        </div>
      )}
      </td>
    </tr>
  )
}

// ── card ────────────────────────────────────────────────────────────────────

function DatasetCard({
  dataset,
  query,
  now,
  isCursor,
  hasCapability,
  registerRef,
}: Omit<RowProps, 'isMenuOpen' | 'onToggleMenu'>) {
  const name = qualifiedName(dataset)
  const lastOpened = formatRelativeOpened(dataset.last_opened_at, now)
  const bars = sparkBars(dataset.id)
  const primary = resolveDatasetPrimaryDestination(
    dataset.id,
    hasCapability,
    preferChat(dataset),
  )

  return (
    <div ref={(node) => registerRef(dataset.id, node)}>
      <Link
        className={isCursor ? 'dsi-card is-cursor' : 'dsi-card'}
        data-testid="dataset-card"
        to={primary.path}
        aria-label={`${name} on ${sourceLabel(dataset)} — ${primary.verb}`}
      >
        <span className="dsi-card-top">
          <span className="dsi-row-ico">
            <Table2 aria-hidden="true" />
          </span>
          <span className="dsi-card-ident">
            <span className="dsi-row-table">
              {dataset.engine !== 'file' && !dataset.display_name && (
                <span className="dsi-row-schema">
                  <Highlighted text={`${dataset.schema_name}.`} query={query} />
                </span>
              )}
              <span className="dsi-row-tablename">
                <Highlighted text={datasetTitle(dataset)} query={query} />
              </span>
            </span>
            <span className="dsi-row-src">
              <span className="dsi-row-conn">
                <Highlighted text={sourceLabel(dataset)} query={query} />
              </span>
            </span>
          </span>
        </span>
        <span className="dsi-card-mid">
          {/* Decoration derived from the dataset id — not a metric. */}
          <span className="dsi-spark" aria-hidden="true">
            {bars.map((height, index) => (
              <i key={index} style={{ height: `${Math.round(height * 22)}px` }} />
            ))}
          </span>
          <span className="dsi-num">{formatRowCount(dataset.row_count)} rows</span>
        </span>
        <span className="dsi-card-foot">
          <span className="dsi-uses">
            <UsesStat kind="dashboards" count={dataset.dashboard_count} />
            <UsesStat kind="pins" count={dataset.pin_count} />
          </span>
          <span className="dsi-card-foot-right">
            <StatusPills dataset={dataset} />
            <span className={lastOpened === 'never' ? 'dsi-num is-dim' : 'dsi-num'}>
              {lastOpened}
            </span>
          </span>
        </span>
      </Link>
    </div>
  )
}

// ── page ────────────────────────────────────────────────────────────────────

export function DatasetsListPage({ workspaceId }: DatasetsListPageProps) {
  const [datasets, setDatasets] = useState<DatasetListItem[] | null>(null)
  const [sharedDashboards, setSharedDashboards] = useState<
    SharedDashboardListItem[] | null
  >(null)
  const [error, setError] = useState<string | null>(null)
  const [isProvisioningSample, setIsProvisioningSample] = useState(false)

  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<DatasetFilterKey>('all')
  const [sort, setSort] = useState<DatasetSortKey>('recent')
  const [grouping, setGrouping] = useState<DatasetGrouping>(() => {
    const stored = readStored('local', prefKey(workspaceId, 'grouping'))
    return isDatasetGrouping(stored) ? stored : 'none'
  })
  const [view, setView] = useState<DatasetView>(() => {
    const stored = readStored('local', prefKey(workspaceId, 'view'))
    return isDatasetView(stored) ? stored : 'rows'
  })
  const [collapsedGroups, setCollapsedGroups] = useState<ReadonlySet<string>>(
    () => new Set<string>(),
  )
  const [cursorId, setCursorId] = useState<string | null>(null)
  const [openMenuId, setOpenMenuId] = useState<string | null>(null)
  const [searchFocused, setSearchFocused] = useState(false)
  const [attentionDismissed, setAttentionDismissed] = useState(
    () => readStored('session', prefKey(workspaceId, 'attn-dismissed')) === 'true',
  )

  const navigate = useNavigate()
  const searchRef = useRef<HTMLInputElement | null>(null)
  const rowRefs = useRef(new Map<string, HTMLElement>())
  const { hasCapability } = useCapabilities()

  useEffect(() => {
    Promise.all([listDatasets(workspaceId), listSharedDashboards(workspaceId)])
      .then(([loadedDatasets, loadedSharedDashboards]) => {
        setDatasets(loadedDatasets)
        setSharedDashboards(loadedSharedDashboards)
      })
      .catch(() => setError('Could not load datasets.'))
  }, [workspaceId])

  const hasSharedDashboards = (sharedDashboards?.length ?? 0) > 0
  const hasDatasets = (datasets?.length ?? 0) > 0
  const allDatasets = useMemo(() => datasets ?? [], [datasets])

  // One "now" per page visit so relative timestamps don't jitter between renders.
  const [now] = useState(() => Date.now())

  const index = useMemo(
    () =>
      buildDatasetIndex(allDatasets, {
        query,
        filter,
        grouping,
        sort,
        collapsedGroups,
        now,
      }),
    [allDatasets, query, filter, grouping, sort, collapsedGroups, now],
  )

  const attention = useMemo(() => attentionSummary(allDatasets), [allDatasets])
  const attentionAction = useMemo(() => {
    if (attention?.single === null || attention?.single === undefined) return null
    return attentionPrimaryAction(
      attention.single,
      hasCapability('run_configurator'),
    )
  }, [attention, hasCapability])

  const registerRef = useCallback((datasetId: string, node: HTMLElement | null) => {
    if (node) rowRefs.current.set(datasetId, node)
    else rowRefs.current.delete(datasetId)
  }, [])

  function persistGrouping(next: DatasetGrouping) {
    setGrouping(next)
    setCursorId(null)
    writeStored('local', prefKey(workspaceId, 'grouping'), next)
  }

  function persistView(next: DatasetView) {
    setView(next)
    writeStored('local', prefKey(workspaceId, 'view'), next)
  }

  function dismissAttention() {
    setAttentionDismissed(true)
    writeStored('session', prefKey(workspaceId, 'attn-dismissed'), 'true')
  }

  function toggleGroup(key: string) {
    setCollapsedGroups((previous) => {
      const next = new Set(previous)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  function toggleMenu(datasetId: string) {
    setOpenMenuId((previous) => (previous === datasetId ? null : datasetId))
  }

  function clearSearchAndFilters() {
    setQuery('')
    setFilter('all')
    setCursorId(null)
  }

  async function handleTrySample() {
    setIsProvisioningSample(true)
    setError(null)
    try {
      const { dataset_id } = await provisionSampleDataset(workspaceId)
      navigate(routePath('datasetChat', { datasetId: dataset_id }))
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Could not set up the sample dataset.',
      )
      setIsProvisioningSample(false)
    }
  }

  // ── keyboard map (comp §03) ──────────────────────────────────────────────
  const cursorable = index.cursorable

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented) return
      const target = event.target as HTMLElement | null
      const inSearch = target !== null && target === searchRef.current
      const isTyping =
        target !== null &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)

      if (event.key === '/' && !isTyping) {
        event.preventDefault()
        searchRef.current?.focus()
        return
      }

      if (event.key === 'Escape') {
        clearSearchAndFilters()
        setOpenMenuId(null)
        if (inSearch) searchRef.current?.blur()
        return
      }

      // Never hijack keys while the user types — except the arrows and enter,
      // which drive the cursor straight from the search box.
      if (isTyping && !inSearch) return
      if (event.metaKey || event.ctrlKey) return

      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        if (cursorable.length === 0) return
        event.preventDefault()
        const current = cursorable.findIndex((dataset) => dataset.id === cursorId)
        const next =
          event.key === 'ArrowDown'
            ? Math.min(cursorable.length - 1, current + 1)
            : Math.max(0, current <= 0 ? 0 : current - 1)
        setCursorId(cursorable[next].id)
        return
      }

      if (event.key === 'Enter' && cursorId !== null) {
        const dataset = cursorable.find((item) => item.id === cursorId)
        if (!dataset) return
        event.preventDefault()
        if (event.shiftKey) navigate(routePath('datasetSettings', { datasetId: dataset.id }))
        // No "latest dashboard" field exists — fall back to the dataset's
        // dashboards list, which is one click from the latest one.
        else if (event.altKey) navigate(routePath('datasetDashboards', { datasetId: dataset.id }))
        // Plain enter matches the row's own primary destination — never a
        // hardcoded Chat that could 403 a role the row itself now avoids.
        else {
          navigate(
            resolveDatasetPrimaryDestination(
              dataset.id,
              hasCapability,
              preferChat(dataset),
            ).path,
          )
        }
        return
      }

      if (inSearch || event.altKey) return

      const key = event.key.toLowerCase()
      if (key === 'g') {
        event.preventDefault()
        const position = DATASET_GROUPINGS.indexOf(grouping)
        persistGrouping(
          DATASET_GROUPINGS[(position + 1) % DATASET_GROUPINGS.length],
        )
      } else if (key === 'v') {
        event.preventDefault()
        persistView(view === 'rows' ? 'cards' : 'rows')
      }
    }

    document.addEventListener('keydown', handleKeyDown)
    return () => document.removeEventListener('keydown', handleKeyDown)
  })

  // Keep the cursor row in view as the keyboard walks the list.
  useEffect(() => {
    if (cursorId === null) return
    const node = rowRefs.current.get(cursorId)
    if (node && typeof node.scrollIntoView === 'function') {
      node.scrollIntoView({ block: 'nearest' })
    }
  }, [cursorId])

  // Dismiss the row menu on any outside press.
  useEffect(() => {
    if (openMenuId === null) return
    function handlePointerDown(event: MouseEvent) {
      const target = event.target as HTMLElement | null
      if (target?.closest('.dsi-menu, .dsi-row-acts')) return
      setOpenMenuId(null)
    }
    document.addEventListener('mousedown', handlePointerDown)
    return () => document.removeEventListener('mousedown', handlePointerDown)
  }, [openMenuId])

  const showEmptyState =
    datasets !== null && datasets.length === 0 && !hasSharedDashboards
  const showHeader = hasDatasets || hasSharedDashboards
  const showAttention = hasDatasets && attention !== null && !attentionDismissed

  function renderCardsGroup(group: DatasetGroup) {
    return (
      <div className="dsi-grp-body dsi-grp-body--cards">
        {group.datasets.map((dataset) =>
          <DatasetCard
            key={dataset.id}
            dataset={dataset}
            query={query}
            now={now}
            isCursor={cursorId === dataset.id}
            hasCapability={hasCapability}
            registerRef={registerRef}
          />,
        )}
      </div>
    )
  }

  function renderRowTable() {
    return (
      <table className="dsi-table">
        <colgroup>
          <col className="dsi-col-dataset" />
          <col className="dsi-col-rows" />
          <col className="dsi-col-reports" />
          <col className="dsi-col-kept" />
          <col className="dsi-col-opened" />
          <col className="dsi-col-actions" />
        </colgroup>
        <thead>
          <tr>
            <th scope="col">Dataset</th>
            <th scope="col">Rows</th>
            <th scope="col">Reports</th>
            <th scope="col">Kept answers</th>
            <th scope="col">Last opened</th>
            <th scope="col">Actions</th>
          </tr>
        </thead>
        {index.groups.map((group) => {
          const closed = collapsedGroups.has(group.key)
          return (
            <tbody
              key={group.key}
              className={closed ? 'dsi-grp-body is-closed' : 'dsi-grp-body'}
            >
              {group.label !== null && (
                <tr className="dsi-group-row">
                  <td colSpan={6}>
                    <button
                      type="button"
                      className="dsi-grp-head"
                      data-testid="dataset-group-header"
                      aria-expanded={!closed}
                      onClick={() => toggleGroup(group.key)}
                    >
                      <ChevronDown className="dsi-grp-chev" aria-hidden="true" />
                      <Database className="dsi-grp-ico" aria-hidden="true" />
                      <span className="dsi-grp-name">{group.label}</span>
                      {group.tag !== null && <span className="dsi-tag">{group.tag}</span>}
                      {group.meta !== null && <span className="dsi-grp-meta">{group.meta}</span>}
                    </button>
                  </td>
                </tr>
              )}
              {!closed && group.datasets.map((dataset) => (
                <DatasetRow
                  key={dataset.id}
                  dataset={dataset}
                  query={query}
                  now={now}
                  isCursor={cursorId === dataset.id}
                  isMenuOpen={openMenuId === dataset.id}
                  hasCapability={hasCapability}
                  onToggleMenu={toggleMenu}
                  registerRef={registerRef}
                />
              ))}
            </tbody>
          )
        })}
      </table>
    )
  }

  return (
    <TooltipProvider delayDuration={300}>
    <main aria-label="Datasets page" className="dsi-page">
      {error && (
        <p className="dsi-error" role="alert">
          {error}
        </p>
      )}

      {datasets === null && !error && <p className="dsi-loading">Loading datasets…</p>}

      {hasSharedDashboards && (
        <section className="dsi-shared" aria-label="Shared dashboards">
          <div className="dsi-shared-head">
            <h2 className="dsi-shared-title">Shared with you</h2>
            <p className="dsi-shared-sub">
              Reopen dashboards you can view even when their datasets are not in your
              workspace list.
            </p>
          </div>
          <div className="dsi-shared-grid">
            {sharedDashboards?.map((dashboard) => (
              <Link
                key={dashboard.id}
                data-testid="shared-dashboard-card"
                className="dsi-shared-card"
                to={routePath('dashboardDetail', {
                  datasetId: dashboard.dataset_id,
                  dashboardId: dashboard.id,
                })}
              >
                <p className="dsi-shared-card-title">{dashboard.title}</p>
                <p className="dsi-shared-card-src">From {dashboard.table_name}</p>
                <div className="dsi-shared-card-foot">
                  <span className="dsi-tag">Read-only</span>
                  <span className="dsi-num">v{dashboard.version}</span>
                </div>
              </Link>
            ))}
          </div>
        </section>
      )}

      {showHeader && (
        <div className="dsi-head">
          <div className="dsi-head-titles">
            <h1 className="dsi-title">
              Datasets
              {hasDatasets && (
                <span className="dsi-title-count">{index.countLabel}</span>
              )}
            </h1>
            <p className="dsi-sub">
              {hasDatasets ? subtitleLine(allDatasets) : 'No datasets in this workspace'}
            </p>
          </div>
          <div className="dsi-head-acts">
            <OfflineViewerLink className="dsi-btn" />
            {hasCapability('view_connections') && (
              <Link className="dsi-btn" to={routePath('connections')}>
                <Plug aria-hidden="true" />
                Connections
              </Link>
            )}
            {hasCapability('run_configurator') && (
              <Link className="dsi-btn dsi-btn--brand" to={routePath('datasetNew')}>
                <Plus aria-hidden="true" />
                New dataset
              </Link>
            )}
          </div>
        </div>
      )}

      {hasDatasets && (
        <section aria-label="Datasets list">
          <div className="dsi-toolbar">
            <label className="dsi-search">
              <Search aria-hidden="true" />
              <input
                ref={searchRef}
                type="search"
                value={query}
                aria-label="Search datasets"
                placeholder="Search datasets…"
                onChange={(event) => {
                  setQuery(event.target.value)
                  setCursorId(null)
                }}
                onFocus={() => setSearchFocused(true)}
                onBlur={() => setSearchFocused(false)}
              />
              {/* Hidden rather than unmounted so focusing doesn't shift the field. */}
              <span
                className={searchFocused ? 'dsi-kbd is-hidden' : 'dsi-kbd'}
                aria-hidden="true"
              >
                /
              </span>
            </label>

            <div className="dsi-segs" role="group" aria-label="Filter datasets">
              {DATASET_FILTERS.map((key) => (
                <button
                  key={key}
                  type="button"
                  className={filter === key ? 'dsi-seg is-on' : 'dsi-seg'}
                  aria-pressed={filter === key}
                  onClick={() => {
                    setFilter(key)
                    setCursorId(null)
                  }}
                >
                  {key === 'attention' && index.counts.attention > 0 && (
                    <span className="dsi-seg-dot" aria-hidden="true" />
                  )}
                  {FILTER_LABELS[key]}
                  <span className="dsi-seg-count">{index.counts[key]}</span>
                </button>
              ))}
            </div>

            <Select
              aria-label="Group datasets"
              size="compact"
              options={GROUPING_OPTIONS}
              value={grouping}
              onValueChange={(next) => {
                if (isDatasetGrouping(next)) persistGrouping(next)
              }}
            />

            <label className="dsi-sort-control" htmlFor="dataset-sort-select">Sort by
              <Select id="dataset-sort-select" aria-label="Sort datasets" size="compact" options={SORT_OPTIONS} value={sort} onValueChange={(next) => {
                setSort(next as DatasetSortKey)
                setCursorId(null)
              }} />
            </label>

            <div className="dsi-viewtoggle" role="group" aria-label="Dataset view">
              <DatasetIconTooltip label="Rows view">
                <button
                  type="button"
                  className={view === 'rows' ? 'dsi-vbtn is-on' : 'dsi-vbtn'}
                  aria-label="Rows view"
                  aria-pressed={view === 'rows'}
                  onClick={() => persistView('rows')}
                >
                  <Rows3 aria-hidden="true" />
                </button>
              </DatasetIconTooltip>
              <DatasetIconTooltip label="Cards view">
                <button
                  type="button"
                  className={view === 'cards' ? 'dsi-vbtn is-on' : 'dsi-vbtn'}
                  aria-label="Cards view"
                  aria-pressed={view === 'cards'}
                  onClick={() => persistView('cards')}
                >
                  <LayoutGrid aria-hidden="true" />
                </button>
              </DatasetIconTooltip>
            </div>
          </div>

          {showAttention && attention && (
            <section
              className="dsi-attn"
              aria-label="Needs attention"
              data-testid="datasets-attention-strip"
            >
              <span className="dsi-attn-ico">
                <AlertTriangle aria-hidden="true" />
              </span>
              <div className="dsi-attn-txt">
                <b className="dsi-attn-headline">{attention.headline}</b>
                <p className="dsi-attn-detail">{attention.detail}</p>
              </div>
              {attention.single && attentionAction ? (
                <Link
                  className="dsi-btn"
                  to={routePath(attentionAction.routeId, {
                    datasetId: attention.single.id,
                  })}
                >
                  {attentionAction.label}
                </Link>
              ) : (
                <Button variant="ghost"
                  type="button"
                  className="dsi-btn"
                  onClick={() => {
                    setFilter('attention')
                    setCursorId(null)
                  }}
                >
                  Show them
                </Button>
              )}
              <DatasetIconTooltip label="Dismiss attention summary">
                <Button variant="ghost"
                  type="button"
                  className="dsi-ibtn"
                  aria-label="Dismiss attention summary"
                  onClick={dismissAttention}
                >
                  <X aria-hidden="true" />
                </Button>
              </DatasetIconTooltip>
            </section>
          )}

          <div className="dsi-list">
            {index.visibleCount === 0 ? (
              <div className="dsi-empty" data-testid="datasets-no-results">
                <h3 className="dsi-empty-title">
                  {query.trim()
                    ? `Nothing matches “${query.trim()}”`
                    : 'Nothing matches this filter'}
                </h3>
                <p className="dsi-empty-body">
                  Search covers table names, connections, and profiled column names.
                  {filter !== 'all' &&
                    ` Clearing the ${FILTER_LABELS[filter]} filter would show ${
                      index.counts.all
                    } more.`}
                </p>
                <div className="dsi-empty-acts">
                  <Button variant="ghost"
                    type="button"
                    className="dsi-btn"
                    onClick={clearSearchAndFilters}
                  >
                    Clear search &amp; filters
                  </Button>
                </div>
              </div>
            ) : view === 'rows' ? (
              renderRowTable()
            ) : (
              index.groups.map((group) => {
                const closed = collapsedGroups.has(group.key)
                return (
                  <div
                    key={group.key}
                    className={closed ? 'dsi-grp is-closed' : 'dsi-grp'}
                  >
                    {group.label !== null && (
                      <button
                        type="button"
                        className="dsi-grp-head"
                        data-testid="dataset-group-header"
                        aria-expanded={!closed}
                        onClick={() => toggleGroup(group.key)}
                      >
                        <ChevronDown className="dsi-grp-chev" aria-hidden="true" />
                        <span className="dsi-grp-ico">
                          <Database aria-hidden="true" />
                        </span>
                        <span className="dsi-grp-name">{group.label}</span>
                        {group.tag !== null && (
                          <span className="dsi-tag">{group.tag}</span>
                        )}
                        {group.meta !== null && (
                          <span className="dsi-grp-meta">{group.meta}</span>
                        )}
                      </button>
                    )}
                    {!closed && renderCardsGroup(group)}
                  </div>
                )
              })
            )}
          </div>
        </section>
      )}

      {showEmptyState && (
        <EmptyState
          className="dsi-empty"
          data-testid="datasets-empty-state"
          title={hasCapability('run_configurator') ? 'Create your first dataset' : 'No datasets shared yet'}
          description={hasCapability('run_configurator')
            ? 'Import a file, choose a database table or explore sample data.'
            : 'Ask a workspace admin for dataset access. You can also open an approved .etchbi.json file in the offline viewer.'}
          action={(
            <div className="dsi-empty-acts">
              {hasCapability('manage_datasets') ? (
                <Link className="dsi-btn" to={fileImportPath()}>Import a file</Link>
              ) : <OfflineViewerLink className="dsi-btn dsi-btn--brand" />}
              {hasCapability('run_configurator') && (
                <Link className="dsi-btn dsi-btn--brand" to={routePath('datasetNew')}>
                  New dataset
                </Link>
              )}
              {hasCapability('manage_datasets') && (
                <Button variant="ghost"
                  type="button"
                  className="dsi-btn"
                  onClick={() => void handleTrySample()}
                  disabled={isProvisioningSample}
                >
                  {isProvisioningSample ? 'Setting up…' : 'Try the sample dataset'}
                </Button>
              )}
              {hasCapability('view_connections') && (
                <Link className="dsi-btn" to={routePath('connections')}>
                  Connections
                </Link>
              )}
            </div>
          )}
        />
      )}
    </main>
    </TooltipProvider>
  )
}
