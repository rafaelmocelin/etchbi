import {
  Fragment,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
} from 'react'
import {
  AlertTriangle,
  ChevronDown,
  Database,
  Info,
  KeyRound,
  LayoutGrid,
  Plug,
  Plus,
  RefreshCw,
  Search,
  Table2,
  Trash2,
  X,
  type LucideIcon,
} from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { StatusDot } from '@/components/ui/status-dot'
import type { ConnectionSummary } from '@/features/connections/api'
import {
  deleteConnection,
  fetchPrivilegeSnippet,
  listConnections,
  testConnection,
} from '@/features/connections/api'
import { diagnoseConnection } from '@/features/connections/connectionDiagnosis'
import { engineLabel, grantRequest } from '@/features/connections/connectionEngine'
import type {
  ConnectionFilterKey,
  ConnectionGroup,
  ConnectionGrouping,
  ConnectionSortKey,
  HighlightSegment,
} from '@/features/connections/connectionIndex'
import {
  CONNECTION_FILTERS,
  CONNECTION_GROUPINGS,
  SAMPLE_GROUP_KEY,
  attentionSummary,
  buildConnectionIndex,
  dsn,
  formatLatency,
  formatRelativeQuery,
  healthPresentation,
  highlightSegments,
  isConnectionGrouping,
  needsAttention,
  remedyLabel,
  rowBlastRadiusLine,
  subtitleLine,
} from '@/features/connections/connectionIndex'
import type { RemoveConnectionTarget } from '@/features/connections/RemoveConnectionDialog'
import { RemoveConnectionDialog } from '@/features/connections/RemoveConnectionDialog'
import type { RotateCredentialsTarget } from '@/features/connections/RotateCredentialsDialog'
import { RotateCredentialsDialog } from '@/features/connections/RotateCredentialsDialog'
import { provisionSampleDataset } from '@/features/datasets/api'
import { getActiveWorkspaceId } from '@/lib/auth'
import { routePath } from '@/lib/routePolicy'
import { useCapabilities } from '@/lib/useCapabilities'

const FILTER_LABELS: Record<ConnectionFilterKey, string> = {
  all: 'All',
  attention: 'Needs attention',
  unused: 'Unused',
  samples: 'Samples',
}

const GROUPING_LABELS: Record<ConnectionGrouping, string> = {
  origin: 'Group: origin',
  none: 'Group: none',
  health: 'Group: health',
  host: 'Group: host',
}

const GROUPING_OPTIONS = CONNECTION_GROUPINGS.map((key) => ({ value: key, label: GROUPING_LABELS[key] }))

interface SortColumn {
  key: ConnectionSortKey
  label: string
  direction: 'ascending' | 'descending'
}

/** Local to the page — sort isn't part of the derivation layer's vocabulary
 * exports, same as `SORT_COLUMNS` on the datasets index. */
const SORT_COLUMNS: readonly SortColumn[] = [
  { key: 'name', label: 'Connection', direction: 'ascending' },
  { key: 'uses', label: 'Used by', direction: 'descending' },
  { key: 'recent', label: 'Last query', direction: 'descending' },
  { key: 'health', label: 'Health', direction: 'descending' },
]

function isConnectionSortKey(value: unknown): value is ConnectionSortKey {
  return SORT_COLUMNS.some((column) => column.key === value)
}

// ── persistence (grouping + sort, per workspace) ─────────────────────────────

function prefKey(workspaceId: string, name: string): string {
  return `etchbi.connections.${name}.${workspaceId}`
}

function readStored(store: 'local' | 'session', key: string): string | null {
  try {
    const target = store === 'local' ? window.localStorage : window.sessionStorage
    return target?.getItem(key) ?? null
  } catch {
    // Storage can be unavailable (private browsing, blocked cookies) — the
    // page simply falls back to its defaults.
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
          <span className="cxi-mark" key={index}>
            {segment.text}
          </span>
        ) : (
          <Fragment key={index}>{segment.text}</Fragment>
        ),
      )}
    </>
  )
}

const DSN_TOKEN = /([@:/])/

/** Same highlight splitting as `Highlighted`, plus every `@`, `:`, `/` gets
 * wrapped in `.cxi-dsn-punct` so the punctuation dims regardless of match
 * state — the DSN reads as `user`@`host`:`port`/`database`, not one blob. */
function DsnHighlighted({ text, query }: { text: string; query: string }) {
  const segments: HighlightSegment[] = highlightSegments(text, query)
  let key = 0
  return (
    <>
      {segments.map((segment) =>
        segment.text.split(DSN_TOKEN).map((part) => {
          if (part === '') return null
          const partKey = key++
          if (part === '@' || part === ':' || part === '/') {
            return (
              <span className="cxi-dsn-punct" key={partKey}>
                {part}
              </span>
            )
          }
          return segment.match ? (
            <span className="cxi-mark" key={partKey}>
              {part}
            </span>
          ) : (
            <Fragment key={partKey}>{part}</Fragment>
          )
        }),
      )}
    </>
  )
}

function UseStat({ icon: Icon, count, label }: { icon: LucideIcon; count: number; label: string }) {
  return (
    <span className={count > 0 ? 'cxi-use' : 'cxi-use is-zero'} title={`${count} ${label}`}>
      <Icon aria-hidden="true" />
      <span>{count > 0 ? count : '—'}</span>
    </span>
  )
}

function HealthNode({ connection }: { connection: ConnectionSummary }) {
  const presentation = healthPresentation(connection.health)
  if (presentation.kind === 'dot') {
    return (
      <span className="cxi-health">
        <StatusDot
          className={`cxi-dot is-${presentation.tone}`}
          status={
            presentation.tone === 'ok'
              ? 'positive'
              : presentation.tone === 'warn'
                ? 'warning'
                : 'muted'
          }
        />
        <span>{formatLatency(connection.latency_ms)}</span>
      </span>
    )
  }
  return (
    <span className="cxi-health">
      <span className={`cxi-pill cxi-pill--${presentation.tone}`}>{presentation.label}</span>
    </span>
  )
}

// ── row ─────────────────────────────────────────────────────────────────────

interface RowProps {
  connection: ConnectionSummary
  query: string
  now: number
  isCursor: boolean
  isExpanded: boolean
  /** `manage_connections` — every action in the row's action cluster, plus the
   * in-row remedy, resolves to a `MANAGE_CONNECTIONS` endpoint (test, credential
   * update, removal, privilege snippet). */
  canManageConnections: boolean
  /** `run_configurator` — the New dataset link opens `/datasets/new`, whose own
   * route rule and backend configurator endpoints require it. */
  canConfigureDataset: boolean
  onToggleExpand: (connectionId: string) => void
  onRemedy: (connection: ConnectionSummary) => void
  onTestOne: (connectionId: string) => void
  onOpenCredentials: (connection: ConnectionSummary) => void
  onRemove: (connection: ConnectionSummary, trigger: HTMLElement) => void
  registerRef: (connectionId: string, node: HTMLDivElement | null) => void
}

function ConnectionRow({
  connection,
  query,
  now,
  isCursor,
  isExpanded,
  canManageConnections,
  canConfigureDataset,
  onToggleExpand,
  onRemedy,
  onTestOne,
  onOpenCredentials,
  onRemove,
  registerRef,
}: RowProps) {
  const isDatabase = connection.engine !== 'file'
  const isBad = needsAttention(connection)
  const lastQuery = formatRelativeQuery(connection.last_query_at, now)
  const remedy = remedyLabel(connection.health)
  // Cause first, in plain language, then this row's own blast radius, and
  // only then the verbatim driver error — comp 1a's reading order. Computed
  // even when the row isn't expanded; it's cheap and keeps the row's JSX
  // below simple.
  const diagnosis = isBad
    ? diagnoseConnection({
        health: connection.health,
        error_detail: connection.error_detail,
        username: connection.username,
        database_name: connection.database_name,
        engine: connection.engine,
      })
    : null

  const wrapClasses = ['cxi-rowwrap']
  if (isCursor) wrapClasses.push('is-cursor')
  if (isBad && isExpanded) wrapClasses.push('is-expanded')

  function handleRowClick(event: ReactMouseEvent<HTMLAnchorElement>) {
    // Broken rows explain themselves in place first — the detail page is one
    // more click away. Keyboard Enter also opens the details directly.
    if (!isBad || isExpanded) return
    event.preventDefault()
    onToggleExpand(connection.id)
  }

  return (
    <div className={wrapClasses.join(' ')} ref={(node) => registerRef(connection.id, node)}>
      <Link
        className={isCursor ? 'cxi-row is-cursor' : 'cxi-row'}
        data-testid="connection-row"
        to={routePath('connectionDetail', { connectionId: connection.id })}
        aria-label={connection.name}
        aria-expanded={isBad ? isExpanded : undefined}
        onClick={handleRowClick}
      >
        <span className={isBad ? 'cxi-row-ico is-bad' : 'cxi-row-ico'}>
          <Plug aria-hidden="true" />
        </span>
        <span className="cxi-row-name">
          <span className="cxi-row-title">
            <Highlighted text={connection.name} query={query} />
          </span>
          <span className="cxi-row-dsn">
            {isDatabase && `${engineLabel(connection.engine)} · `}
            <DsnHighlighted text={dsn(connection)} query={query} />
          </span>
        </span>
        <span className="cxi-uses">
          <UseStat icon={Table2} count={connection.dataset_count} label="datasets" />
          <UseStat icon={LayoutGrid} count={connection.dashboard_count} label="dashboards" />
        </span>
        <span className={lastQuery === 'never' ? 'cxi-num is-dim' : 'cxi-num'}>{lastQuery}</span>
        {isDatabase ? <HealthNode connection={connection} /> : <span />}
        <span aria-hidden="true" />

        {isBad && isExpanded && diagnosis && (
          <div className="cxi-row-why">
            <AlertTriangle aria-hidden="true" />
            <span className="cxi-row-why-text">
              <span className="cxi-row-why-cause">
                {diagnosis.headline}. {rowBlastRadiusLine(connection)}
              </span>
              <code>{connection.error_detail ?? 'No further detail from the driver.'}</code>
            </span>
            {remedy && canManageConnections && (
              <Button
                variant="ghost"
                size={null}
                type="button"
                className="cxi-row-why-fix"
                onClick={(event) => {
                  // Stop this from also bubbling into the anchor's own click
                  // handler, which would just re-toggle the panel shut.
                  event.preventDefault()
                  event.stopPropagation()
                  onRemedy(connection)
                }}
              >
                {remedy}
              </Button>
            )}
          </div>
        )}
      </Link>

      {/* Kept outside the row anchor: interactive controls must not nest
          inside a link, and this is also why they never trigger navigation.
          Omitted entirely — rather than rendered empty — when the session holds
          none of these capabilities, so a read-only row has no dangling action
          cluster or tab stop. */}
      {isDatabase && ((canConfigureDataset && !isBad) || canManageConnections) && (
        <span className="cxi-row-acts">
          {canConfigureDataset && !isBad && (
            <Link
              className="cxi-ibtn"
              to={{
                pathname: routePath('datasetNew'),
                search: `?${new URLSearchParams({ connection: connection.id }).toString()}`,
              }}
              aria-label={`New dataset on ${connection.name}`}
            >
              <Plus aria-hidden="true" />
            </Link>
          )}
          {canManageConnections && (
            <>
              <Button
                variant="ghost"
                size={null}
                type="button"
                className="cxi-ibtn"
                aria-label={`Test ${connection.name}`}
                onClick={() => onTestOne(connection.id)}
              >
                <RefreshCw aria-hidden="true" />
              </Button>
              <Button
                variant="ghost"
                size={null}
                type="button"
                className="cxi-ibtn"
                aria-label={`Update credentials for ${connection.name}`}
                onClick={() => onOpenCredentials(connection)}
              >
                <KeyRound aria-hidden="true" />
              </Button>
              <Button
                variant="ghost"
                size={null}
                type="button"
                className="cxi-ibtn"
                aria-label={`Remove ${connection.name}`}
                onClick={(event) => onRemove(connection, event.currentTarget)}
              >
                <Trash2 aria-hidden="true" />
              </Button>
            </>
          )}
        </span>
      )}
    </div>
  )
}

// ── page ────────────────────────────────────────────────────────────────────

export function ConnectionsPage() {
  const workspaceId = getActiveWorkspaceId()

  // UX-006 Slice C.3/C.6. `view_connections` is granted to every role, so this
  // page is reachable by Members and Viewers; each capability below mirrors the
  // backend requirement of the endpoint the corresponding control calls:
  //   manage_connections → POST test, POST/PATCH credentials, DELETE, GET
  //                        privilege-snippet;
  //   run_configurator   → the /datasets/new route rule + configurator start;
  //   manage_datasets    → POST /sample-dataset.
  const { hasCapability } = useCapabilities()
  const canManageConnections = hasCapability('manage_connections')
  const canConfigureDataset = hasCapability('run_configurator')
  const canProvisionSample = hasCapability('manage_datasets')

  const [connections, setConnections] = useState<ConnectionSummary[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [isProvisioningSample, setIsProvisioningSample] = useState(false)
  const [isTestingAll, setIsTestingAll] = useState(false)
  const [toast, setToast] = useState<string | null>(null)

  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<ConnectionFilterKey>('all')
  const [sort, setSort] = useState<ConnectionSortKey>(() => {
    const stored = readStored('local', prefKey(workspaceId, 'sort'))
    return isConnectionSortKey(stored) ? stored : 'name'
  })
  const [grouping, setGrouping] = useState<ConnectionGrouping>(() => {
    const stored = readStored('local', prefKey(workspaceId, 'grouping'))
    return isConnectionGrouping(stored) ? stored : 'origin'
  })
  const [collapsedGroups, setCollapsedGroups] = useState<ReadonlySet<string>>(
    () => new Set<string>(),
  )
  const [cursorId, setCursorId] = useState<string | null>(null)
  const [expandedIds, setExpandedIds] = useState<ReadonlySet<string>>(() => new Set<string>())
  const [searchFocused, setSearchFocused] = useState(false)
  const [attentionDismissed, setAttentionDismissed] = useState(
    () => readStored('session', prefKey(workspaceId, 'attn-dismissed')) === 'true',
  )

  // Creating a new connection is now the full `/connections/new` page (comp
  // 1b/1c) — this dialog is rotate-credentials only.
  const [credentialsTarget, setCredentialsTarget] = useState<RotateCredentialsTarget | null>(null)
  const [removeTarget, setRemoveTarget] = useState<RemoveConnectionTarget | null>(null)
  // The control that opened the remove dialog, so focus can return to it on
  // cancel/failure rather than being dropped when the dialog's own content
  // changes or unmounts (Radix's automatic restore-on-close only fires for
  // its own managed open/close transitions, not this parent-driven unmount).
  const removeTriggerRef = useRef<HTMLElement | null>(null)

  const navigate = useNavigate()
  const searchRef = useRef<HTMLInputElement | null>(null)
  const rowRefs = useRef(new Map<string, HTMLDivElement>())

  // Runs once the dialog has actually finished unmounting (after this commit
  // — Radix's own focus trap is gone by then), not from inside the
  // `onOpenChange` handler itself: calling `.focus()` synchronously while the
  // dialog is still mounted races its focus trap, which snaps focus straight
  // back inside and leaves it stranded on `<body>` once the unmount lands a
  // tick later.
  useEffect(() => {
    if (removeTarget === null) {
      removeTriggerRef.current?.focus()
      removeTriggerRef.current = null
    }
  }, [removeTarget])

  // A settled mutation must not outlive the page. A role change, Workspace
  // switch, or route change unmounts this surface while a test/remove request
  // is still in flight, and its follow-up read would otherwise run — and write
  // into a replacement surface — under a different session. Re-armed on mount
  // so React Strict Mode's effect replay never retires the live page.
  const retiredRef = useRef(false)
  useEffect(() => {
    retiredRef.current = false
    return () => {
      retiredRef.current = true
    }
  }, [])

  useEffect(() => {
    listConnections()
      .then((loaded) => {
        if (!retiredRef.current) setConnections(loaded)
      })
      .catch(() => {
        if (!retiredRef.current) setError('Could not load workspace connections.')
      })
  }, [])

  const allConnections = useMemo(() => connections ?? [], [connections])
  const hasConnections = allConnections.length > 0
  const databaseConnections = allConnections.filter((connection) => connection.engine !== 'file')

  // One "now" per page visit so relative timestamps don't jitter on re-render.
  const [now] = useState(() => Date.now())

  const index = useMemo(
    () => buildConnectionIndex(allConnections, { query, filter, grouping, sort, collapsedGroups }),
    [allConnections, query, filter, grouping, sort, collapsedGroups],
  )

  const attention = useMemo(() => attentionSummary(allConnections), [allConnections])

  const registerRef = useCallback((connectionId: string, node: HTMLDivElement | null) => {
    if (node) rowRefs.current.set(connectionId, node)
    else rowRefs.current.delete(connectionId)
  }, [])

  function showToast(message: string) {
    setToast(message)
    window.setTimeout(() => setToast((current) => (current === message ? null : current)), 2400)
  }

  function persistGrouping(next: ConnectionGrouping) {
    setGrouping(next)
    setCursorId(null)
    writeStored('local', prefKey(workspaceId, 'grouping'), next)
  }

  function persistSort(next: ConnectionSortKey) {
    setSort(next)
    setCursorId(null)
    writeStored('local', prefKey(workspaceId, 'sort'), next)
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

  function toggleExpanded(connectionId: string) {
    setExpandedIds((previous) => {
      const next = new Set(previous)
      if (next.has(connectionId)) next.delete(connectionId)
      else next.add(connectionId)
      return next
    })
  }

  function clearSearchAndFilters() {
    setQuery('')
    setFilter('all')
    setCursorId(null)
  }

  async function refreshConnections(): Promise<ConnectionSummary[]> {
    if (retiredRef.current) return []
    const refreshed = await listConnections()
    if (retiredRef.current) return []
    setConnections(refreshed)
    return refreshed
  }

  // Every mutation below re-checks its own capability rather than trusting that
  // its control was hidden: a capability can drop mid-session (role change,
  // Workspace switch) while a keyboard handler or an in-flight closure still
  // holds a reference to the callback.
  async function handleTestOne(connectionId: string) {
    if (!canManageConnections || !databaseConnections.some(({ id }) => id === connectionId)) return
    try {
      await testConnection(connectionId)
      const refreshed = await refreshConnections()
      const tested = refreshed.find((connection) => connection.id === connectionId)
      if (tested) showToast(`Tested ${tested.name}.`)
    } catch {
      if (!retiredRef.current) setError('Could not test that connection.')
    }
  }

  async function handleTestAll() {
    if (!canManageConnections) return
    if (databaseConnections.length === 0 || isTestingAll) return
    setIsTestingAll(true)
    try {
      await Promise.all(
        databaseConnections.map((connection) => testConnection(connection.id).catch(() => null)),
      )
      await refreshConnections()
      if (!retiredRef.current) showToast('Tested all connections.')
    } catch {
      if (!retiredRef.current) setError('Could not test all connections.')
    } finally {
      if (!retiredRef.current) setIsTestingAll(false)
    }
  }

  async function handleCopyGrantSql(connection: ConnectionSummary) {
    if (!canManageConnections) return
    try {
      const sql = await fetchPrivilegeSnippet(grantRequest(connection, connection.health))
      await navigator.clipboard.writeText(sql)
      if (!retiredRef.current) showToast(`Copied grant SQL for ${connection.name}.`)
    } catch {
      if (!retiredRef.current) setError('Could not fetch the privilege snippet.')
    }
  }

  function handleRemedy(connection: ConnectionSummary) {
    if (!canManageConnections) return
    switch (connection.health) {
      case 'unreachable':
        void handleTestOne(connection.id)
        break
      case 'auth_failed':
        setCredentialsTarget({ connection })
        break
      case 'missing_select':
      case 'read_write':
        void handleCopyGrantSql(connection)
        break
      default:
        break
    }
  }

  function handleCredentialsRotated(connection: ConnectionSummary) {
    setConnections((current) => {
      const list = current ?? []
      const exists = list.some((item) => item.id === connection.id)
      return exists
        ? list.map((item) => (item.id === connection.id ? connection : item))
        : [connection, ...list]
    })
  }

  async function handleConfirmRemove(target: RemoveConnectionTarget) {
    if (!canManageConnections) return
    if (target.kind === 'single') {
      await deleteConnection(target.connection.id)
      if (retiredRef.current) return
      setConnections((current) =>
        (current ?? []).filter((item) => item.id !== target.connection.id),
      )
      showToast(`Removed ${target.connection.name}.`)
    } else {
      await Promise.all(target.connections.map((connection) => deleteConnection(connection.id)))
      if (retiredRef.current) return
      const removedIds = new Set(target.connections.map((connection) => connection.id))
      setConnections((current) => (current ?? []).filter((item) => !removedIds.has(item.id)))
      showToast(`Removed ${target.connections.length} unused connections.`)
    }
  }

  async function handleTrySample() {
    if (!canProvisionSample) return
    setIsProvisioningSample(true)
    setError(null)
    try {
      const { dataset_id } = await provisionSampleDataset(workspaceId)
      if (retiredRef.current) return
      navigate(routePath('datasetChat', { datasetId: dataset_id }))
    } catch (err) {
      if (retiredRef.current) return
      setError(err instanceof Error ? err.message : 'Could not set up the sample dataset.')
      setIsProvisioningSample(false)
    }
  }

  function handleReview() {
    setFilter('attention')
    setCursorId(null)
    setExpandedIds(
      new Set(allConnections.filter(needsAttention).map((connection) => connection.id)),
    )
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
        if (inSearch) searchRef.current?.blur()
        return
      }

      // Never hijack keys while the user types — except the arrows and
      // enter, which drive the cursor straight from the search box.
      if (isTyping && !inSearch) return
      if (event.metaKey || event.ctrlKey) return

      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        if (cursorable.length === 0) return
        event.preventDefault()
        const current = cursorable.findIndex((connection) => connection.id === cursorId)
        const next =
          event.key === 'ArrowDown'
            ? Math.min(cursorable.length - 1, current + 1)
            : Math.max(0, current <= 0 ? 0 : current - 1)
        setCursorId(cursorable[next].id)
        return
      }

      if (event.key === 'Enter' && cursorId !== null) {
        const connection = cursorable.find((item) => item.id === cursorId)
        if (!connection) return
        event.preventDefault()
        // Shift+Enter is the New dataset shortcut. Without `run_configurator`
        // that destination is denied at the route boundary, so the shortcut
        // falls back to plain Enter's own capability-permitted destination
        // rather than routing the user into a forbidden state.
        if (event.shiftKey && canConfigureDataset && connection.engine !== 'file' && !needsAttention(connection)) {
          navigate({
            pathname: routePath('datasetNew'),
            search: `?${new URLSearchParams({ connection: connection.id }).toString()}`,
          })
        } else {
          navigate(routePath('connectionDetail', { connectionId: connection.id }))
        }
        return
      }

      if (inSearch || event.altKey) return

      const key = event.key.toLowerCase()
      if (key === 'g') {
        event.preventDefault()
        const position = CONNECTION_GROUPINGS.indexOf(grouping)
        persistGrouping(CONNECTION_GROUPINGS[(position + 1) % CONNECTION_GROUPINGS.length])
      } else if (key === 't' && cursorId !== null && canManageConnections) {
        event.preventDefault()
        void handleTestOne(cursorId)
      } else if (
        (event.key === 'Backspace' || event.key === 'Delete') &&
        cursorId !== null &&
        canManageConnections
      ) {
        event.preventDefault()
        const connection = cursorable.find((item) => item.id === cursorId)
        if (connection && connection.engine !== 'file') {
          removeTriggerRef.current =
            document.activeElement instanceof HTMLElement ? document.activeElement : null
          setRemoveTarget({ kind: 'single', connection })
        }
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

  const showEmptyState = connections !== null && connections.length === 0
  const showAttention = hasConnections && attention !== null && !attentionDismissed

  function renderGroupBody(group: ConnectionGroup) {
    return (
      <div className="cxi-grp-body">
        {group.items.map((connection) => (
          <ConnectionRow
            key={connection.id}
            connection={connection}
            query={query}
            now={now}
            isCursor={cursorId === connection.id}
            isExpanded={expandedIds.has(connection.id)}
            canManageConnections={canManageConnections}
            canConfigureDataset={canConfigureDataset}
            onToggleExpand={toggleExpanded}
            onRemedy={handleRemedy}
            onTestOne={(connectionId) => void handleTestOne(connectionId)}
            onOpenCredentials={(target) => setCredentialsTarget({ connection: target })}
            onRemove={(target, trigger) => {
              removeTriggerRef.current = trigger
              setRemoveTarget({ kind: 'single', connection: target })
            }}
            registerRef={registerRef}
          />
        ))}
      </div>
    )
  }

  return (
    <main aria-label="Connections page" className="cxi-page">
      {error && (
        <p className="cxi-error" role="alert">
          {error}
        </p>
      )}

      {connections === null && !error && <p className="cxi-loading">Loading connections…</p>}

      {connections !== null && (
        <div className="cxi-head">
          <div className="cxi-head-titles">
            <h1 className="cxi-title">
              Connections
              <span className="cxi-title-count">{index.countLabel}</span>
            </h1>
            <p className="cxi-sub">{subtitleLine(allConnections)}</p>
          </div>
          {hasConnections && canManageConnections && (
            <div className="cxi-head-acts">
              {databaseConnections.length > 0 && (
                <Button
                  variant="ghost"
                  size={null}
                  type="button"
                  className={isTestingAll ? 'cxi-btn is-busy' : 'cxi-btn'}
                  disabled={isTestingAll}
                  onClick={() => void handleTestAll()}
                >
                  <RefreshCw aria-hidden="true" />
                  Test all
                </Button>
              )}
              <Button variant="ghost" size={null} asChild className="cxi-btn cxi-btn--brand">
                <Link to={routePath('connectionNew')}>
                  <Plus aria-hidden="true" />
                  Add connection
                </Link>
              </Button>
            </div>
          )}
        </div>
      )}

      {hasConnections && (
        <section aria-label="Connections list">
          <div className="cxi-toolbar">
            <label className="cxi-search" htmlFor="connections-search">
              <Search aria-hidden="true" />
              <Input
                ref={searchRef}
                id="connections-search"
                type="search"
                value={query}
                aria-label="Search connections"
                placeholder="Search name, host, database, or user…"
                onChange={(event) => {
                  setQuery(event.target.value)
                  setCursorId(null)
                }}
                onFocus={() => setSearchFocused(true)}
                onBlur={() => setSearchFocused(false)}
              />
              <span className={searchFocused ? 'cxi-kbd is-hidden' : 'cxi-kbd'} aria-hidden="true">
                /
              </span>
            </label>

            <div className="cxi-segs" role="group" aria-label="Filter connections">
              {CONNECTION_FILTERS.map((key) => (
                <Button
                  variant="ghost"
                  size={null}
                  key={key}
                  type="button"
                  className={filter === key ? 'cxi-seg is-on' : 'cxi-seg'}
                  aria-pressed={filter === key}
                  onClick={() => {
                    setFilter(key)
                    setCursorId(null)
                  }}
                >
                  {key === 'attention' && index.counts.attention > 0 && (
                    <StatusDot className="cxi-seg-dot" status="negative" />
                  )}
                  {FILTER_LABELS[key]}
                  <span className="cxi-seg-count">{index.counts[key]}</span>
                </Button>
              ))}
            </div>

            <Select
              aria-label="Group connections"
              className="cxi-group-select"
              size="compact"
              options={GROUPING_OPTIONS}
              value={grouping}
              onValueChange={(next) => {
                if (isConnectionGrouping(next)) persistGrouping(next)
              }}
            />
          </div>

          {showAttention && attention && (
            <section
              className="cxi-attn"
              aria-label="Needs attention"
              data-testid="connections-attention-strip"
            >
              <span className="cxi-attn-ico">
                <AlertTriangle aria-hidden="true" />
              </span>
              <div className="cxi-attn-txt">
                <b className="cxi-attn-headline">{attention.headline}</b>
                <p className="cxi-attn-detail">{attention.detail}</p>
              </div>
              <Button
                variant="ghost"
                size={null}
                type="button"
                className="cxi-btn"
                onClick={handleReview}
              >
                Review
              </Button>
              <Button
                variant="ghost"
                size={null}
                type="button"
                className="cxi-ibtn"
                aria-label="Dismiss attention summary"
                onClick={dismissAttention}
              >
                <X aria-hidden="true" />
              </Button>
            </section>
          )}

          <div className="cxi-list">
            {index.visibleCount > 0 && (
              <div className="cxi-colhead" role="row">
                <span />
                {SORT_COLUMNS.map((column) => (
                  <Button
                    variant="ghost"
                    size={null}
                    key={column.key}
                    type="button"
                    role="columnheader"
                    aria-sort={sort === column.key ? column.direction : 'none'}
                    className={sort === column.key ? 'cxi-ch is-sorted' : 'cxi-ch'}
                    onClick={() => persistSort(column.key)}
                  >
                    {column.label}
                    {sort === column.key && <ChevronDown aria-hidden="true" />}
                  </Button>
                ))}
              </div>
            )}

            {index.visibleCount === 0 ? (
              <div className="cxi-empty" data-testid="connections-no-results">
                <h4>
                  {query.trim()
                    ? `Nothing matches "${query.trim()}"`
                    : 'Nothing matches this filter'}
                </h4>
                <p>
                  Search covers connection names, hosts, databases, and usernames.
                  {filter !== 'all' &&
                    ` Clearing the ${FILTER_LABELS[filter]} filter would show ${index.counts.all} more.`}
                </p>
                <div className="cxi-empty-acts">
                  <Button
                    variant="ghost"
                    size={null}
                    type="button"
                    className="cxi-btn"
                    onClick={clearSearchAndFilters}
                  >
                    Clear search &amp; filters
                  </Button>
                </div>
              </div>
            ) : (
              index.groups.map((group) => {
                const closed = collapsedGroups.has(group.key)
                return (
                  <div key={group.key} className={closed ? 'cxi-grp is-closed' : 'cxi-grp'}>
                    {group.label !== null && (
                      <div
                        className="cxi-grp-head"
                        role="button"
                        tabIndex={0}
                        data-testid="connection-group-header"
                        aria-expanded={!closed}
                        onClick={() => toggleGroup(group.key)}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault()
                            toggleGroup(group.key)
                          }
                        }}
                      >
                        <ChevronDown className="cxi-grp-chev" aria-hidden="true" />
                        <span className="cxi-grp-ico">
                          <Database aria-hidden="true" />
                        </span>
                        <span className="cxi-grp-name">{group.label}</span>
                        {group.tag !== null && <span className="cxi-tag">{group.tag}</span>}
                        {group.meta !== null && <span className="cxi-grp-meta">{group.meta}</span>}
                        {canManageConnections &&
                          group.key === SAMPLE_GROUP_KEY &&
                          (group.cleanupCount ?? 0) > 0 && (
                            <Button
                              variant="ghost"
                              size={null}
                              type="button"
                              className="cxi-grp-act"
                              onClick={(event) => {
                                event.stopPropagation()
                                removeTriggerRef.current = event.currentTarget
                                setRemoveTarget({
                                  kind: 'bulk',
                                  connections: group.items.filter(
                                    (connection) => connection.dataset_count === 0,
                                  ),
                                })
                              }}
                            >
                              Remove {group.cleanupCount} unused
                            </Button>
                          )}
                      </div>
                    )}
                    {!closed && renderGroupBody(group)}
                  </div>
                )
              })
            )}
          </div>

          <p className="cxi-footnote">
            <Info aria-hidden="true" />
            <span>
              EtchBI connects with the read-only credentials you provide and only ever reads. Health
              is from the last test.
            </span>
          </p>
        </section>
      )}

      {showEmptyState && (
        <div className="cxi-empty" data-testid="connections-empty-state">
          {canManageConnections ? (
            <>
              <h2>Connect your database</h2>
              <p>
                Add a read-only database connection, then choose a table to create your first
                dataset.
              </p>
              <div className="cxi-empty-acts">
                <Button variant="ghost" size={null} asChild className="cxi-btn cxi-btn--brand">
                  <Link to={routePath('connectionNew')}>
                    <Plus aria-hidden="true" />
                    Add a connection
                  </Link>
                </Button>
              </div>
              {canProvisionSample && (
                <>
                  <Button
                    variant="ghost"
                    size={null}
                    type="button"
                    className="cxi-empty-sample"
                    onClick={() => void handleTrySample()}
                    disabled={isProvisioningSample}
                  >
                    {isProvisioningSample ? 'Setting up sample data…' : 'Try sample data instead'}
                  </Button>
                </>
              )}
            </>
          ) : (
            // Read-only sessions get the same named recovery shape as the rest
            // of the program: what the surface is, why it is empty, and who can
            // change that — never a CTA the server would reject.
            <>
              <h2>No connections yet</h2>
              <p>
                Connections are added by a workspace admin. Once one is connected and configured
                into a dataset, it will show up here.
              </p>
            </>
          )}
        </div>
      )}

      {/* Both dialogs drive `manage_connections` endpoints, so their open state
          is derived rather than read straight from local state: a capability
          lost mid-session (role change, Workspace switch) closes an already-open
          dialog instead of leaving a live Save/Remove the server would now
          reject. Deriving rather than clearing also keeps this out of an effect
          — and if the capability returns while the user never dismissed the
          dialog, restoring the interaction they started is the coherent
          outcome. */}
      <RotateCredentialsDialog
        target={canManageConnections ? credentialsTarget : null}
        onOpenChange={(open) => {
          if (!open) setCredentialsTarget(null)
        }}
        onSaved={handleCredentialsRotated}
      />

      <RemoveConnectionDialog
        target={canManageConnections ? removeTarget : null}
        onOpenChange={(open) => {
          if (!open) setRemoveTarget(null)
        }}
        onConfirm={handleConfirmRemove}
      />

      {toast && (
        <div className="cxi-toast" role="status">
          {toast}
        </div>
      )}
    </main>
  )
}
