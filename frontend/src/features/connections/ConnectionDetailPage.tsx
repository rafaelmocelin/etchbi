import { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Eye,
  KeyRound,
  LayoutGrid,
  MessageSquare,
  Bookmark as PinIcon,
  RefreshCw,
  Search,
  Settings,
  Table2,
  Trash2,
  type LucideIcon,
} from 'lucide-react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { StatusDot } from '@/components/ui/status-dot'
import { SectionLabel } from '@/components/ui/section-label'
import { Chip } from '@/components/ui/chip'
import { Breadcrumbs } from '@/components/Breadcrumbs'
import type { RotateCredentialsTarget } from '@/features/connections/RotateCredentialsDialog'
import { RotateCredentialsDialog } from '@/features/connections/RotateCredentialsDialog'
import type {
  ConnectionActivityEvent,
  ConnectionDatasetSummary,
  ConnectionDetail,
  ConnectionSummary,
} from '@/features/connections/api'
import {
  ConnectionsApiError,
  deleteConnection,
  fetchPrivilegeSnippet,
  getConnectionDetail,
  refreshConnectionPins,
  testConnection,
} from '@/features/connections/api'
import type {
  ConnectionVerdict,
  DatasetRoute,
  FactCell,
  KeyboardShortcut,
  RelationFilterKey,
  RelationIndexResult,
  RelationRow,
  SparklineResult,
  VerdictActionId,
  VerdictTone,
} from '@/features/connections/connectionDetail'
import {
  buildFacts,
  buildRelationIndex,
  buildSparkline,
  buildVerdict,
  CONNECTION_DETAIL_KEYBOARD_MAP,
  datasetChatRoute,
  datasetRoute,
  datasetStatus,
  describedColumnsLabel,
  filterVerdictActions,
  formatLastRefresh,
  RELATION_FILTERS,
  relationPreviewSql,
} from '@/features/connections/connectionDetail'
import { diagnoseConnection } from '@/features/connections/connectionDiagnosis'
import { engineLabel, grantRequest } from '@/features/connections/connectionEngine'
import { useConnectionSchema, type ColumnPeekState } from './useConnectionSchema'
import { hasConnectionFailure } from '@/lib/connectionHealth'
import {
  dsn,
  formatLatency,
  healthPresentation,
  highlightSegments,
} from '@/features/connections/connectionIndex'
import type { RemoveConnectionTarget } from '@/features/connections/RemoveConnectionDialog'
import { RemoveConnectionDialog } from '@/features/connections/RemoveConnectionDialog'
import { routePath } from '@/lib/routePolicy'
import { useCapabilities } from '@/lib/useCapabilities'

// ── view-only types (no business meaning lives here — see connectionDetail.ts) ──

type LoadStatus = 'loading' | 'ready' | 'error'
type LoadErrorKind = 'not-found' | 'forbidden' | 'other'

interface LoadError {
  kind: LoadErrorKind
  message: string
}

type ActiveTab = 'datasets' | 'tables' | 'activity'

const RELATION_FILTER_LABELS: Record<RelationFilterKey, string> = {
  notcfg: 'Not configured',
  cfg: 'Configured',
  all: 'All',
}

// ── error classification ────────────────────────────────────────────────
//
// The whole point of the rewrite: "gone", "not yours" and "the request
// failed" are three different answers, and the old page gave all three the
// same words ("Connection not found."), so a lapsed session told the user
// their database had been deleted.
//
// Branch on the HTTP status, not the error code — a bare 404 carries no
// `code`, so code-matching alone would sweep a 500 or a 503 into "this
// connection is gone". A dropped request never reaches `readJson` at all and
// surfaces as a plain `Error`, landing in "other" with a retry.
function classifyLoadError(error: unknown): LoadError {
  if (error instanceof ConnectionsApiError) {
    if (error.status === 403) return { kind: 'forbidden', message: error.message }
    if (error.status === 404) return { kind: 'not-found', message: error.message }
    return { kind: 'other', message: error.message }
  }
  return {
    kind: 'other',
    message: error instanceof Error ? error.message : 'Could not load this connection.',
  }
}

function messageOf(error: unknown): string {
  if (error instanceof Error) return error.message
  return 'Something went wrong.'
}

function shortcutKeys(map: readonly KeyboardShortcut[], substring: string): string | null {
  const found = map.find((shortcut) => shortcut.label.toLowerCase().includes(substring))
  return found ? found.keys.join(' ') : null
}

// ── small presentational pieces ─────────────────────────────────────────

const DSN_TOKEN = /([@:/])/

function DsnLine({ text }: { text: string }) {
  return (
    <>
      {text.split(DSN_TOKEN).map((part, index) =>
        part === '@' || part === ':' || part === '/' ? (
          <span className="cxd-dsn-punct" key={index}>
            {part}
          </span>
        ) : (
          <span key={index}>{part}</span>
        ),
      )}
    </>
  )
}

function HeaderHealthChip({ connection }: { connection: ConnectionSummary }) {
  const presentation = healthPresentation(connection.health)
  if (presentation.kind === 'dot') {
    return (
      <span className="cxd-hchip">
        <StatusDot
          className={`cxd-dot is-${presentation.tone}`}
          status={
            presentation.tone === 'ok'
              ? 'positive'
              : presentation.tone === 'warn'
                ? 'warning'
                : 'muted'
          }
        />
        {formatLatency(connection.latency_ms)}
      </span>
    )
  }
  const dotTone =
    presentation.tone === 'failed' ? 'bad' : presentation.tone === 'drift' ? 'warn' : 'idle'
  return (
    <span className={`cxd-hchip cxd-hchip--${presentation.tone}`}>
      <StatusDot
        className={`cxd-dot is-${dotTone}`}
        status={dotTone === 'bad' ? 'negative' : dotTone === 'warn' ? 'warning' : 'muted'}
      />
      {presentation.label}
    </span>
  )
}

function HighlightedText({ text, query }: { text: string; query: string }) {
  const segments = highlightSegments(text, query)
  return (
    <>
      {segments.map((segment, index) =>
        segment.match ? (
          <span className="cxd-mark" key={index}>
            {segment.text}
          </span>
        ) : (
          <span key={index}>{segment.text}</span>
        ),
      )}
    </>
  )
}

/**
 * `buildFailedBlast` always returns exactly 3 phrases in a fixed order
 * (datasets, dashboards, pin refreshes); `buildHealthyBlast` always ends
 * with dataset/dashboard counts, with latency/version optionally prepended.
 * Both contracts are documented on those functions, so this can pair icons
 * positionally without re-deciding what each phrase means.
 */
function blastIcon(tone: VerdictTone, index: number, total: number): LucideIcon | null {
  if (tone === 'failed') {
    return [Table2, LayoutGrid, PinIcon][index] ?? null
  }
  if (tone === 'healthy') {
    const fromEnd = total - index
    if (fromEnd === 2) return Table2
    if (fromEnd === 1) return LayoutGrid
  }
  return null
}

// ── verdict block ────────────────────────────────────────────────────────

function VerdictBlock({
  verdict,
  spark,
  isBusy,
  grantSql,
  showGrantSql,
  onAction,
  verdictRef,
  isPulsing,
}: {
  verdict: ConnectionVerdict
  spark: SparklineResult
  isBusy: boolean
  grantSql: string | null
  showGrantSql: boolean
  onAction: (id: VerdictActionId) => void
  verdictRef: React.RefObject<HTMLDivElement>
  isPulsing: boolean
}) {
  const toneClass =
    verdict.tone === 'failed'
      ? 'is-failed'
      : verdict.tone === 'warn'
        ? 'is-warn'
        : verdict.tone === 'untested'
          ? 'is-untested'
          : 'is-healthy'

  return (
    <div
      ref={verdictRef}
      className={`cxd-verdict ${toneClass}${isPulsing ? ' is-pulsing' : ''}`}
      data-testid="connection-verdict"
    >
      <div className="cxd-verdict-left">
        <div className="cxd-verdict-top">
          {verdict.tone === 'healthy' || verdict.tone === 'untested' ? (
            <CheckCircle2 aria-hidden="true" />
          ) : (
            <AlertTriangle aria-hidden="true" />
          )}
          <span className="cxd-verdict-title">{verdict.title}</span>
          <span className="cxd-verdict-since">{verdict.sinceLine}</span>
        </div>

        {verdict.driverError && <p className="cxd-verdict-err">{verdict.driverError}</p>}

        {verdict.tone === 'warn' && (
          <>
            {verdict.note && <p className="cxd-verdict-warn-note">{verdict.note}</p>}
            {showGrantSql && <pre className="cxd-sql-box">{grantSql ?? 'Loading grant SQL…'}</pre>}
          </>
        )}

        {verdict.blast.length > 0 && (
          <div className="cxd-verdict-blast">
            {verdict.blast.map((phrase, index) => {
              const Icon = blastIcon(verdict.tone, index, verdict.blast.length)
              return (
                <span key={phrase}>
                  {Icon && <Icon aria-hidden="true" />}
                  {phrase}
                </span>
              )
            })}
          </div>
        )}

        {verdict.actions.length > 0 && (
          <div className="cxd-verdict-acts">
            {verdict.actions.map((action) => {
              const isRefreshAction =
                action.id === 'retry' || action.id === 'retest' || action.id === 'test-now'
              return (
                <Button
                  variant="ghost"
                  size={null}
                  key={action.id}
                  type="button"
                  className={action.tone === 'primary' ? 'cxd-btn cxd-btn--brand' : 'cxd-btn'}
                  disabled={isRefreshAction && isBusy}
                  onClick={() => onAction(action.id)}
                >
                  {isRefreshAction && (
                    <RefreshCw aria-hidden="true" className={isBusy ? 'is-spinning' : ''} />
                  )}
                  {action.label}
                </Button>
              )
            })}
          </div>
        )}
      </div>

      <div className="cxd-verdict-right">
        <SectionLabel className="cxd-verdict-rlbl">24 h probe history</SectionLabel>
        {spark.hasHistory ? (
          <>
            <div className="cxd-spark" role="img" aria-label="24 hour probe history">
              {spark.bars.map((bar, index) => (
                <i
                  key={index}
                  className={`cxd-spark-bar is-${bar.tone}`}
                  style={{ height: `${Math.max(bar.heightRatio * 26, 2)}px` }}
                />
              ))}
            </div>
            <div className="cxd-spark-axis">
              <span>{spark.axisStart}</span>
              <span>{spark.axisEnd}</span>
            </div>
          </>
        ) : (
          <p className="cxd-spark-empty">No probe history yet.</p>
        )}
        {verdict.note && verdict.tone !== 'warn' && (
          <p className="cxd-verdict-rnote">{verdict.note}</p>
        )}
      </div>
    </div>
  )
}

// ── facts strip ──────────────────────────────────────────────────────────

function FactsStrip({
  facts,
  canManageConnection,
  onUsedByClick,
}: {
  facts: FactCell[]
  /** "see blast radius" only leads anywhere useful for a role that can act
   * on what it finds there (open the remove dialog) — otherwise it renders
   * as plain, non-interactive text rather than a link to a dead end. */
  canManageConnection: boolean
  onUsedByClick: (trigger: HTMLElement) => void
}) {
  return (
    <div className="cxd-facts">
      {facts.map((fact) => (
        <div className="cxd-fact" key={fact.label}>
          <span className="cxd-fact-lbl">{fact.label}</span>
          <span className={`cxd-fact-val is-${fact.tone}`}>{fact.value}</span>
          {fact.sub &&
            (fact.label === 'Used by' && canManageConnection ? (
              <Button
                variant="ghost"
                size={null}
                type="button"
                className="cxd-fact-sub cxd-fact-sub--link"
                onClick={(event) => onUsedByClick(event.currentTarget)}
              >
                {fact.sub}
              </Button>
            ) : (
              <span className="cxd-fact-sub">{fact.sub}</span>
            ))}
        </div>
      ))}
    </div>
  )
}

// ── datasets tab ─────────────────────────────────────────────────────────

function DatasetRow({
  dataset,
  now,
  connectionDown,
  justRecovered,
  canChat,
  canRefresh,
  onActivate,
  onChat,
  onSemantic,
  onRefresh,
}: {
  dataset: ConnectionDatasetSummary
  now: number
  connectionDown: boolean
  justRecovered: boolean
  /** chat_dataset — Viewer lacks it, Member/Admin have it. */
  canChat: boolean
  /** pin_create — matches the backend's own gate on the refresh-pins endpoint. */
  canRefresh: boolean
  onActivate: (forceChat: boolean) => void
  onChat: () => void
  onSemantic: () => void
  onRefresh: () => void
}) {
  const status = datasetStatus(dataset, { connectionDown, justRecovered })
  const described = describedColumnsLabel(dataset)
  const lastRefresh = formatLastRefresh(dataset.last_refreshed_at, now)
  const rowsLabel =
    dataset.row_estimate === null ? 'not analyzed' : `${dataset.row_estimate.toLocaleString()} rows`

  return (
    <div className="cxd-rowwrap">
      <div
        className="cxd-row cxd-row--datasets"
        role="button"
        tabIndex={0}
        data-testid="connection-dataset-row"
        aria-label={`${dataset.schema_name}.${dataset.table_name}`}
        onClick={(event) => onActivate(event.shiftKey)}
        onKeyDown={(event) => {
          if (event.key !== 'Enter') return
          event.preventDefault()
          onActivate(event.shiftKey)
        }}
      >
        <span className="cxd-row-ico">
          <Table2 aria-hidden="true" />
        </span>
        <span className="cxd-row-name">
          <span className="cxd-row-title">
            <span className="cxd-row-title-sch">{dataset.schema_name}.</span>
            {dataset.table_name}
          </span>
          <span className="cxd-row-sub">{rowsLabel}</span>
        </span>
        <span className={described === 'not described' ? 'cxd-num is-dim' : 'cxd-num'}>
          {described}
        </span>
        <span className={lastRefresh === 'never' ? 'cxd-num is-dim' : 'cxd-num'}>
          {lastRefresh}
        </span>
        <span>
          <span className={`cxd-pill cxd-pill--${status.tone}`}>{status.label}</span>
        </span>
        <span className="cxd-uses">
          {dataset.dashboard_count > 0 && (
            <span className="cxd-use">
              <LayoutGrid aria-hidden="true" />
              {dataset.dashboard_count}
            </span>
          )}
          {dataset.pin_count > 0 && (
            <span className="cxd-use">
              <PinIcon aria-hidden="true" />
              {dataset.pin_count}
            </span>
          )}
          {dataset.dashboard_count === 0 && dataset.pin_count === 0 && (
            <span className="cxd-use is-zero">unused</span>
          )}
        </span>
        <span aria-hidden="true" />
      </div>
      <span className="cxd-row-acts">
        {canChat && (
          <Button
            variant="ghost"
            size={null}
            type="button"
            className="cxd-ibtn cxd-ibtn--plain"
            aria-label={`Open chat on ${dataset.schema_name}.${dataset.table_name}`}
            title="Open chat"
            onClick={(event) => {
              event.stopPropagation()
              onChat()
            }}
          >
            <MessageSquare aria-hidden="true" />
          </Button>
        )}
        <Button
          variant="ghost"
          size={null}
          type="button"
          className="cxd-ibtn cxd-ibtn--plain"
          aria-label={`Semantic layer for ${dataset.schema_name}.${dataset.table_name}`}
          title="Semantic layer"
          onClick={(event) => {
            event.stopPropagation()
            onSemantic()
          }}
        >
          <Settings aria-hidden="true" />
        </Button>
        {canRefresh && (
          <Button
            variant="ghost"
            size={null}
            type="button"
            className="cxd-ibtn cxd-ibtn--plain"
            aria-label={`Refresh ${dataset.schema_name}.${dataset.table_name}`}
            title="Refresh now"
            onClick={(event) => {
              event.stopPropagation()
              onRefresh()
            }}
          >
            <RefreshCw aria-hidden="true" />
          </Button>
        )}
      </span>
    </div>
  )
}

function DatasetsPane({
  datasets,
  now,
  connectionDown,
  justRecovered,
  canChat,
  canRefresh,
  onActivate,
  onChat,
  onSemantic,
  onRefresh,
}: {
  datasets: ConnectionDatasetSummary[]
  now: number
  connectionDown: boolean
  justRecovered: boolean
  canChat: boolean
  canRefresh: boolean
  onActivate: (dataset: ConnectionDatasetSummary, forceChat: boolean) => void
  onChat: (dataset: ConnectionDatasetSummary) => void
  onSemantic: (dataset: ConnectionDatasetSummary) => void
  onRefresh: (dataset: ConnectionDatasetSummary) => void
}) {
  if (datasets.length === 0) {
    return (
      <div className="cxd-empty">
        <h4>No datasets on this connection yet</h4>
        <p>Configure a table from the Tables tab to give this connection its first dataset.</p>
      </div>
    )
  }

  return (
    <div className="cxd-list">
      <div className="cxd-colhead cxd-colhead--datasets" role="row">
        <span />
        <SectionLabel className="cxd-ch">Dataset</SectionLabel>
        <SectionLabel className="cxd-ch">Semantic layer</SectionLabel>
        <SectionLabel className="cxd-ch">Last refresh</SectionLabel>
        <SectionLabel className="cxd-ch">Status</SectionLabel>
        <span className="cxd-ch cxd-ch--r">Used by</span>
        <span />
      </div>
      {datasets.map((dataset) => (
        <DatasetRow
          key={dataset.id}
          dataset={dataset}
          now={now}
          connectionDown={connectionDown}
          justRecovered={justRecovered}
          canChat={canChat && dataset.can_chat}
          canRefresh={canRefresh}
          onActivate={(forceChat) => onActivate(dataset, forceChat)}
          onChat={() => onChat(dataset)}
          onSemantic={() => onSemantic(dataset)}
          onRefresh={() => onRefresh(dataset)}
        />
      ))}
    </div>
  )
}

// ── tables tab ───────────────────────────────────────────────────────────

function RelationPeek({
  peek,
  canConfigure,
  onConfigure,
  onCopySelect,
}: {
  peek: ColumnPeekState | undefined
  /** run_configurator — matches the `/datasets/new` route this button opens. */
  canConfigure: boolean
  onConfigure: () => void
  onCopySelect: () => void
}) {
  return (
    <div className="cxd-peek">
      <div>
        <div className="cxd-peek-lbl">
          {peek?.status === 'ready'
            ? `${peek.columns.length} columns · from the catalog, not profiled`
            : peek?.status === 'error'
              ? 'Could not load columns'
              : 'Loading columns…'}
        </div>
        {peek?.status === 'ready' && (
          <div className="cxd-peek-cols">
            {peek.columns.map((column) => (
              <span className="cxd-pcol" key={column.name}>
                {column.name}
                <i>{column.data_type}</i>
              </span>
            ))}
          </div>
        )}
        {peek?.status === 'error' && (
          <p className="cxd-inline-error" role="alert">
            {peek.error}
          </p>
        )}
      </div>
      <div className="cxd-peek-side">
        <p className="cxd-peek-note">
          No row counts, distincts or ranges until it&apos;s profiled — that&apos;s a ~40s job, not
          a page load.
        </p>
        <div className="cxd-verdict-acts">
          {canConfigure && (
            <Button
              variant="ghost"
              size={null}
              type="button"
              className="cxd-btn cxd-btn--brand"
              onClick={onConfigure}
            >
              Configure as dataset
            </Button>
          )}
          <Button
            variant="ghost"
            size={null}
            type="button"
            className="cxd-btn"
            onClick={onCopySelect}
          >
            Copy SELECT
          </Button>
        </div>
      </div>
    </div>
  )
}

function RelationRowView({
  row,
  query,
  peek,
  canConfigure,
  onActivate,
  onConfigure,
  onCopySelect,
}: {
  row: RelationRow
  query: string
  peek: ColumnPeekState | undefined
  canConfigure: boolean
  onActivate: () => void
  onConfigure: () => void
  onCopySelect: () => void
}) {
  return (
    <div>
      <div
        className={row.expanded ? 'cxd-row cxd-row--tables is-open' : 'cxd-row cxd-row--tables'}
        role="button"
        tabIndex={0}
        data-testid="connection-relation-row"
        aria-label={row.key}
        aria-expanded={row.configured ? undefined : row.expanded}
        onClick={onActivate}
        onKeyDown={(event) => {
          if (event.key !== 'Enter') return
          event.preventDefault()
          onActivate()
        }}
      >
        <span className="cxd-row-ico cxd-row-ico--sm">
          {row.kind === 'view' ? <Eye aria-hidden="true" /> : <Table2 aria-hidden="true" />}
        </span>
        <span className="cxd-row-title">
          <HighlightedText text={row.relationName} query={query} />
        </span>
        <span className="cxd-kind">{row.kind}</span>
        <span className={row.rowEstimateDim ? 'cxd-num is-dim' : 'cxd-num'}>
          {row.rowEstimateLabel}
        </span>
        {row.configured ? (
          <span className="cxd-cfg-done">
            <CheckCircle2 aria-hidden="true" />
            Dataset
          </span>
        ) : (
          <span className="cxd-cfg">{row.expanded ? 'Hide' : 'Preview'}</span>
        )}
      </div>
      {row.expanded && !row.configured && (
        <RelationPeek
          peek={peek}
          canConfigure={canConfigure}
          onConfigure={onConfigure}
          onCopySelect={onCopySelect}
        />
      )}
    </div>
  )
}

function TablesPane({
  blocked,
  errorMessage,
  index,
  query,
  canConfigure,
  onClearQuery,
  onRetry,
  peeks,
  onActivate,
  onConfigure,
  onCopySelect,
}: {
  blocked: boolean
  errorMessage: string | null
  index: RelationIndexResult | null
  query: string
  canConfigure: boolean
  onClearQuery: () => void
  onRetry: () => void
  peeks: Record<string, ColumnPeekState>
  onActivate: (row: RelationRow) => void
  onConfigure: (row: RelationRow) => void
  onCopySelect: (row: RelationRow) => void
}) {
  if (blocked) {
    return <p className="cxd-empty">Tables are unavailable until the connection passes a test.</p>
  }
  if (errorMessage !== null) {
    return (
      <div className="cxd-empty">
        <h4>Could not load the schema for this connection</h4>
        <p>{errorMessage}</p>
        <div className="cxd-empty-acts">
          <Button variant="ghost" size={null} type="button" className="cxd-btn" onClick={onRetry}>
            Retry
          </Button>
        </div>
      </div>
    )
  }
  if (index === null) {
    return <p className="cxd-loading">Loading tables…</p>
  }
  if (index.empty) {
    return (
      <div className="cxd-empty">
        <h4>No relation matches &quot;{index.empty.query}&quot;</h4>
        <p>Search covers schema and relation names across every relation the role can see.</p>
        <div className="cxd-empty-acts">
          <Button
            variant="ghost"
            size={null}
            type="button"
            className="cxd-btn"
            onClick={onClearQuery}
          >
            Clear search
          </Button>
        </div>
      </div>
    )
  }

  return (
    <div className="cxd-list">
      {index.groups.map((group) => (
        <div key={group.schemaName}>
          <div className="cxd-grpbar">
            <span className="cxd-grpname">{group.schemaName}</span>
            <span className="cxd-grpmeta">{group.rows.length} shown</span>
            <span className="cxd-grpline" />
          </div>
          <div className="cxd-colhead cxd-colhead--tables" role="row">
            <span />
            <SectionLabel className="cxd-ch">Relation</SectionLabel>
            <SectionLabel className="cxd-ch">Kind</SectionLabel>
            <SectionLabel className="cxd-ch">Approx. rows</SectionLabel>
            <span className="cxd-ch cxd-ch--r" />
          </div>
          {group.rows.map((row) => (
            <RelationRowView
              key={row.key}
              row={row}
              query={query}
              peek={peeks[row.key]}
              canConfigure={canConfigure}
              onActivate={() => onActivate(row)}
              onConfigure={() => onConfigure(row)}
              onCopySelect={() => onCopySelect(row)}
            />
          ))}
        </div>
      ))}
    </div>
  )
}

// ── activity tab ─────────────────────────────────────────────────────────

const ACTIVITY_MONTHS = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
]

/** `"17:34"` for events from today (local time), `"Mar 12"` otherwise. Mirrors
 * connectionDetail.ts's own (unexported) clock formatting convention without
 * reaching into its internals. */
function formatActivityTimestamp(iso: string): string {
  const at = new Date(iso)
  if (Number.isNaN(at.getTime())) return '—'
  const now = new Date()
  if (at.toDateString() === now.toDateString()) {
    return `${String(at.getHours()).padStart(2, '0')}:${String(at.getMinutes()).padStart(2, '0')}`
  }
  return `${ACTIVITY_MONTHS[at.getMonth()]} ${at.getDate()}`
}

function ActivityPane({ activity }: { activity: ConnectionActivityEvent[] }) {
  if (activity.length === 0) {
    return (
      <div className="cxd-empty">
        <h4>No activity yet</h4>
        <p>Probe results and credential or schema events will appear here as they happen.</p>
      </div>
    )
  }
  return (
    <div className="cxd-log">
      {activity.map((event, index) => (
        <div className="cxd-logrow" key={`${event.at}-${index}`}>
          <span className="cxd-logt">{formatActivityTimestamp(event.at)}</span>
          <StatusDot
            className={`cxd-logd is-${event.tone}`}
            status={event.tone === 'ok' ? 'positive' : event.tone === 'bad' ? 'negative' : 'muted'}
          />
          <span className="cxd-logtxt">
            <b>{event.headline}</b> <span className="cxd-logm">— {event.detail}</span>
          </span>
        </div>
      ))}
      <p className="cxd-caption">
        Probes are cached checks, not live queries — the strip in the verdict block is the same
        data. Credential and schema events are appended, never overwritten.
      </p>
    </div>
  )
}

// ── load-error panel ─────────────────────────────────────────────────────

function ConnectionLoadErrorPanel({
  loadError,
  lastKnownConnection,
  onRetry,
}: {
  loadError: LoadError
  lastKnownConnection: ConnectionSummary | null
  onRetry: () => void
}) {
  if (loadError.kind === 'not-found') {
    return (
      <div className="cxd-load-error" role="alert">
        <h2>This connection is gone</h2>
        <p>It looks like it was removed while you were looking at it.</p>
        {lastKnownConnection && (
          <p className="cxd-load-error-dsn">
            <DsnLine text={dsn(lastKnownConnection)} />
            <Button
              variant="ghost"
              size={null}
              type="button"
              className="cxd-dsn-copy"
              onClick={() => void navigator.clipboard.writeText(dsn(lastKnownConnection))}
            >
              copy
            </Button>
          </p>
        )}
        <div className="cxd-empty-acts cxd-empty-acts--spaced">
          <Link className="cxd-btn cxd-btn--brand" to={routePath('connections')}>
            Back to connections
          </Link>
        </div>
      </div>
    )
  }

  if (loadError.kind === 'forbidden') {
    return (
      <div className="cxd-load-error" role="alert">
        <h2>You can see this connection exists, not its schema</h2>
        <p>{loadError.message}</p>
        <div className="cxd-empty-acts cxd-empty-acts--spaced">
          <Link className="cxd-btn" to={routePath('connections')}>
            Back to connections
          </Link>
        </div>
      </div>
    )
  }

  return (
    <div className="cxd-load-error" role="alert">
      <h2>Could not load this connection</h2>
      <p>{loadError.message}</p>
      <div className="cxd-empty-acts cxd-empty-acts--spaced">
        <Button variant="ghost" size={null} type="button" className="cxd-btn" onClick={onRetry}>
          Retry
        </Button>
      </div>
    </div>
  )
}

// ── page ─────────────────────────────────────────────────────────────────

export function ConnectionDetailPage() {
  const { connectionId } = useParams<{ connectionId: string }>()
  // React Router can keep the route mounted when only the id changes.
  // Never carry a dialog, schema or last known address to a different source.
  return connectionId ? <ConnectionView key={connectionId} connectionId={connectionId} /> : null
}

function ConnectionView({ connectionId }: { connectionId: string }) {
  const navigate = useNavigate()
  const { hasCapability } = useCapabilities()
  // UX-006 Slice C item 3: a role holding view_connections but not
  // manage_connections sees this whole page in its read-only shape — no
  // Test/Credentials/Remove, no verdict management action, no per-dataset
  // refresh, no "Configure as dataset". Backend routes for each of these
  // are listed on the constants/props they gate, so this stays in lockstep
  // with backend/api/routes/connections.py without restating the matrix.
  const canChat = hasCapability('chat_dataset')
  const canRefreshPins = hasCapability('pin_create')
  const canConfigureDataset = hasCapability('run_configurator')

  const [loadStatus, setLoadStatus] = useState<LoadStatus>('loading')
  const [loadError, setLoadError] = useState<LoadError | null>(null)
  const [detail, setDetail] = useState<ConnectionDetail | null>(null)
  const isDatabase = detail !== null && detail.connection.engine !== 'file'
  const canManageConnection = isDatabase && hasCapability('manage_connections')
  const [lastKnownConnection, setLastKnownConnection] = useState<ConnectionSummary | null>(null)
  const [now, setNow] = useState(() => Date.now())
  const [justRecovered, setJustRecovered] = useState(false)
  const [isTestingConnection, setIsTestingConnection] = useState(false)
  const [grantSql, setGrantSql] = useState<string | null>(null)
  const [toastMessage, setToastMessage] = useState<string | null>(null)
  const [reloadNonce, setReloadNonce] = useState(0)

  const [activeTab, setActiveTab] = useState<ActiveTab>('datasets')
  const schema = useConnectionSchema(
    loadStatus === 'ready' ? detail?.connection : undefined,
    activeTab === 'tables',
  )
  const { relations, expanded: expandedRelationKey } = schema
  const [relationsQuery, setRelationsQuery] = useState('')
  const [relationsFilter, setRelationsFilter] = useState<RelationFilterKey>('notcfg')

  const [credentialsTarget, setCredentialsTarget] = useState<RotateCredentialsTarget | null>(null)
  const [removeTarget, setRemoveTarget] = useState<RemoveConnectionTarget | null>(null)
  // Same purpose as its ConnectionsPage counterpart: the control that opened
  // the remove dialog, so focus returns there on cancel/failure.
  const removeTriggerRef = useRef<HTMLElement | null>(null)

  const [isPulsing, setIsPulsing] = useState(false)
  const verdictRef = useRef<HTMLDivElement>(null)
  const searchInputRef = useRef<HTMLInputElement | null>(null)
  const detailVersion = useRef(0)

  // Runs once the remove dialog has actually finished unmounting (after this
  // commit), not from inside its `onOpenChange` handler — calling `.focus()`
  // while the dialog is still mounted races its own focus trap, which snaps
  // focus straight back inside and strands it on `<body>` a tick later when
  // the unmount actually lands.
  useEffect(() => {
    if (removeTarget === null) {
      removeTriggerRef.current?.focus()
      removeTriggerRef.current = null
    }
  }, [removeTarget])

  function retryLoad() {
    setLoadStatus('loading')
    setLoadError(null)
    setJustRecovered(false)
    setGrantSql(null)
    setRelationsQuery('')
    setRelationsFilter('notcfg')
    setReloadNonce((current) => current + 1)
  }

  useEffect(() => {
    const version = ++detailVersion.current
    async function load() {
      try {
        const loaded = await getConnectionDetail(connectionId)
        if (version !== detailVersion.current) return
        // Guards a genuinely malformed response the same way the catch
        // branch guards a rejected one — never destructure a payload we
        // didn't actually get.
        if (!loaded || !loaded.connection) {
          setDetail(null)
          setLoadError({ kind: 'other', message: 'Received an empty response.' })
          setLoadStatus('error')
          return
        }
        // Only the initial load and explicit retry choose a tab. Refreshes
        // keep the user's selection, including after testing credentials.
        setActiveTab(loaded.connection.engine !== 'file' && loaded.datasets.length === 0 ? 'tables' : 'datasets')
        setDetail(loaded)
        setLastKnownConnection(loaded.connection)
        setNow(Date.now())
        setLoadStatus('ready')
      } catch (error) {
        if (version !== detailVersion.current) return
        setDetail(null)
        setLoadError(classifyLoadError(error))
        setLoadStatus('error')
      }
    }
    void load()

    return () => {
      detailVersion.current += 1
    }
  }, [connectionId, reloadNonce])

  // Grant SQL for an access problem — fetched once, not part
  // of ConnectionVerdict itself (that's copy, this is a live snippet).
  useEffect(() => {
    if (
      !canManageConnection ||
      !detail ||
      (detail.connection.health !== 'read_write' && detail.connection.health !== 'missing_select') ||
      grantSql !== null
    )
      return
    const connection = detail.connection
    let ignore = false
    async function load() {
      try {
        const sql = await fetchPrivilegeSnippet(grantRequest(connection, connection.health))
        if (!ignore && sql) setGrantSql(sql)
      } catch {
        // Left null — the SQL box shows its loading fallback text; the
        // "Copy grant SQL" action still retries the fetch on click.
      }
    }
    void load()
    return () => {
      ignore = true
    }
  }, [canManageConnection, detail, grantSql])

  const verdict = useMemo(
    () => (detail ? buildVerdict(detail, { now, justRecovered }) : null),
    [detail, now, justRecovered],
  )
  // The rendered verdict never offers an action this role's own capability
  // set can't complete — `verdict` itself (tone, blast, driverError) stays
  // untouched, since those describe the connection's real state regardless
  // of who is looking at it.
  const visibleVerdict = useMemo(
    () =>
      verdict
        ? { ...verdict, actions: filterVerdictActions(verdict.actions, hasCapability) }
        : null,
    [verdict, hasCapability],
  )
  const connectionDown = verdict?.tone === 'failed' || detail?.connection.health === 'missing_select'
  const spark = useMemo(() => (detail ? buildSparkline(detail.probes) : null), [detail])
  const facts = useMemo(() => (detail ? buildFacts(detail, { now }) : null), [detail, now])
  const relationIndex = useMemo(
    () =>
      relations
        ? buildRelationIndex(relations, detail?.datasets ?? [], {
            query: relationsQuery,
            filter: relationsFilter,
            expandedKey: expandedRelationKey,
          })
        : null,
    [relations, detail, relationsQuery, relationsFilter, expandedRelationKey],
  )

  function showToast(message: string) {
    setToastMessage(message)
    window.setTimeout(() => {
      setToastMessage((current) => (current === message ? null : current))
    }, 2400)
  }

  function pulseVerdict() {
    setIsPulsing(true)
    // Optional chaining on the method itself, not just the ref: jsdom (the
    // test environment) doesn't implement `scrollIntoView` at all.
    verdictRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
    window.setTimeout(() => setIsPulsing(false), 1100)
  }

  async function refreshDetail(version: number): Promise<ConnectionDetail | null> {
    if (version !== detailVersion.current) return null
    // A completed probe or rotation supersedes the previous account's catalog.
    setLoadStatus('loading')
    setGrantSql(null)
    try {
      const refreshed = await getConnectionDetail(connectionId)
      if (version !== detailVersion.current) return null
      setDetail(refreshed)
      setLastKnownConnection(refreshed.connection)
      setNow(Date.now())
      setLoadStatus('ready')
      return refreshed
    } catch (error) {
      if (version !== detailVersion.current) return null
      setDetail(null)
      setLoadError(classifyLoadError(error))
      setLoadStatus('error')
      return null
    }
  }

  async function handleTestNow() {
    if (!detail || isTestingConnection) return
    const version = ++detailVersion.current
    setIsTestingConnection(true)
    const previousTone = verdict?.tone
    try {
      const result = await testConnection(connectionId)
      const refreshed = await refreshDetail(version)
      if (!refreshed) return
      const recovered = result.ok && (previousTone === 'failed' || previousTone === 'warn')
      setJustRecovered(recovered)
      if (!result.ok) {
        showToast(diagnoseConnection({ ...result, engine: refreshed.connection.engine }).headline)
      } else {
        showToast(recovered ? 'Reachable again.' : 'Healthy.')
      }
    } catch (error) {
      if (version === detailVersion.current) showToast(messageOf(error))
    } finally {
      if (version === detailVersion.current) setIsTestingConnection(false)
    }
  }

  async function handleCopyGrantSql() {
    if (!detail) return
    const { connection } = detail
    try {
      const sql =
        grantSql ??
        (await fetchPrivilegeSnippet(grantRequest(connection, connection.health)))
      if (!grantSql) setGrantSql(sql)
      await navigator.clipboard.writeText(sql)
      showToast('Grant SQL copied.')
    } catch (error) {
      showToast(messageOf(error))
    }
  }

  function handleVerdictAction(id: VerdictActionId) {
    if (!detail) return
    switch (id) {
      case 'retry':
      case 'retest':
      case 'test-now':
        void handleTestNow()
        return
      case 'update-credentials':
        setCredentialsTarget({ connection: detail.connection })
        return
      case 'copy-error':
        if (detail.connection.error_detail) {
          void navigator.clipboard.writeText(detail.connection.error_detail)
          showToast('Driver error copied.')
        }
        return
      case 'copy-grant-sql':
        void handleCopyGrantSql()
        return
    }
  }

  async function handleCredentialsSaved() {
    const previousTone = verdict?.tone
    setIsTestingConnection(false)
    const refreshed = await refreshDetail(++detailVersion.current)
    if (!refreshed) return
    const nextTone = buildVerdict(refreshed, { now: Date.now() }).tone
    if (previousTone === 'failed' && nextTone === 'healthy') setJustRecovered(true)
    showToast('Credentials saved.')
  }

  async function handleRemoveConfirm(target: RemoveConnectionTarget) {
    if (target.kind !== 'single') return
    await deleteConnection(target.connection.id)
    navigate(routePath('connections'))
  }

  function handleCopyDsn() {
    if (!detail) return
    void navigator.clipboard.writeText(dsn(detail.connection))
    showToast('Connection string copied.')
  }

  function openRemoveDialog(trigger?: HTMLElement) {
    if (!detail) return
    removeTriggerRef.current =
      trigger ?? (document.activeElement instanceof HTMLElement ? document.activeElement : null)
    setRemoveTarget({ kind: 'single', connection: detail.connection })
  }

  function handleDatasetActivate(dataset: ConnectionDatasetSummary, forceChat: boolean) {
    if (!detail) return
    // A role without chat_dataset (e.g. Viewer) has no chat icon to click,
    // but Shift+Click on the row is a separate gesture — fall through to
    // the normal activation instead of forcing a route this role's own
    // ProtectedRoute would immediately deny.
    if (forceChat && canChat && dataset.can_chat) {
      const chat = datasetChatRoute(dataset, { connectionDown: Boolean(connectionDown) })
      if (chat.warning) showToast(chat.warning)
      navigate(chat.path)
      return
    }
    const status = datasetStatus(dataset, {
      connectionDown: Boolean(connectionDown),
      justRecovered,
    })
    const route: DatasetRoute | null = datasetRoute(dataset, status)
    if (!route) {
      pulseVerdict()
      showToast(
        `${dataset.schema_name}.${dataset.table_name} can't answer anything until the connection is back — fix the source first.`,
      )
      return
    }
    navigate({ pathname: route.path, hash: `#${route.hash}` })
  }

  function handleDatasetChatIcon(dataset: ConnectionDatasetSummary) {
    handleDatasetActivate(dataset, true)
  }

  function handleDatasetSemanticIcon(dataset: ConnectionDatasetSummary) {
    navigate({
      pathname: routePath('datasetSettings', { datasetId: dataset.id }),
      hash: '#semantic',
    })
  }

  /**
   * Both refresh paths go through the same endpoint, so "Refresh all" and a
   * single row's refresh can never disagree about what a refresh includes.
   * The worker does the work: we report jobs *queued*, never a completion we
   * haven't observed. Paused pins are excluded server-side and are counted
   * out of `queued`, so "0 queued" is an honest answer, not a silent no-op.
   */
  async function queuePinRefresh(datasetId: string | undefined, label: string) {
    if (connectionDown) {
      showToast("Can't refresh — the connection is unreachable.")
      return
    }
    try {
      const { queued } = await refreshConnectionPins(connectionId, datasetId)
      showToast(
        queued === 0
          ? `Nothing to refresh on ${label} — no active pins.`
          : `Queued ${queued} pin ${queued === 1 ? 'refresh' : 'refreshes'} on ${label}.`,
      )
    } catch (error) {
      showToast(error instanceof Error ? error.message : `Could not queue a refresh on ${label}.`)
    }
  }

  function handleDatasetRefreshIcon(dataset: ConnectionDatasetSummary) {
    void queuePinRefresh(dataset.id, `${dataset.schema_name}.${dataset.table_name}`)
  }

  function handleRefreshAllDatasets() {
    if (!detail) return
    void queuePinRefresh(undefined, detail.connection.name)
  }

  function handleRelationActivate(row: RelationRow) {
    if (row.configured && row.datasetId && detail) {
      const dataset = detail.datasets.find((item) => item.id === row.datasetId)
      if (dataset) {
        handleDatasetActivate(dataset, false)
        return
      }
    }
    void schema.toggle(row)
  }

  function handleConfigureRelation(row: RelationRow) {
    if (!detail || hasConnectionFailure(detail.connection.health)) return
    const params = new URLSearchParams({
      connection: connectionId,
      schema: row.schemaName,
      table: row.relationName,
    })
    navigate({
      pathname: routePath('datasetNew'),
      search: `?${params.toString()}`,
    })
  }

  function handleCopySelect(row: RelationRow) {
    const sql = relationPreviewSql(row, detail?.connection.engine)
    void navigator.clipboard.writeText(sql)
    showToast('SELECT copied.')
  }

  // ── keyboard map (CONNECTION_DETAIL_KEYBOARD_MAP) ───────────────────────
  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null
      const isTyping =
        target !== null &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)

      if (event.key === 'Escape') {
        if (expandedRelationKey !== null) {
          schema.collapse()
          return
        }
        if (isTyping) target?.blur()
        return
      }

      if (isTyping) return
      if (event.metaKey || event.ctrlKey || event.altKey) return

      if (event.key === '/') {
        if (!isDatabase) return
        event.preventDefault()
        setActiveTab('tables')
        window.setTimeout(() => searchInputRef.current?.focus(), 0)
        return
      }
      if (event.key === '1') {
        setActiveTab('datasets')
        return
      }
      if (event.key === '2') {
        if (isDatabase) setActiveTab('tables')
        return
      }
      if (event.key === '3') {
        setActiveTab('activity')
        return
      }
      if (event.key.toLowerCase() === 't') {
        // Mirrors the (now-hidden-for-this-role) "Test now" button — the
        // keyboard shortcut must not be a side door around the same gate.
        if (canManageConnection) void handleTestNow()
        return
      }
      if (event.key === 'Backspace') {
        event.preventDefault()
        if (canManageConnection) openRemoveDialog()
      }
    }

    document.addEventListener('keydown', handleKeyDown)
    return () => document.removeEventListener('keydown', handleKeyDown)
  })

  return (
    <main aria-label="Connection detail page" className="cxd-page">
      {loadStatus === 'loading' && <p className="cxd-loading">Loading connection…</p>}

      {loadStatus === 'error' && loadError && (
        <>
          <Breadcrumbs />
          <ConnectionLoadErrorPanel
            loadError={loadError}
            lastKnownConnection={lastKnownConnection}
            onRetry={retryLoad}
          />
        </>
      )}

      {loadStatus === 'ready' && detail && verdict && spark && facts && (
        <>
          <Breadcrumbs />
          <div className="cxd-head">
            <div className="cxd-head-titles">
              <h1 className="cxd-title">
                {detail.connection.name}
                {isDatabase && <HeaderHealthChip connection={detail.connection} />}
              </h1>
              <p className="cxd-dsn">
                {isDatabase ? (
                  <>
                    {engineLabel(detail.connection.engine)} ·{' '}
                    <DsnLine text={dsn(detail.connection)} />
                    <Button
                      variant="ghost"
                      size={null}
                      type="button"
                      className="cxd-dsn-copy"
                      onClick={handleCopyDsn}
                    >
                      copy
                    </Button>
                  </>
                ) : engineLabel(detail.connection.engine)}
              </p>
            </div>
            <div className="cxd-head-acts">
              {canManageConnection && (
                <>
                  <Button
                    variant="ghost"
                    size={null}
                    type="button"
                    className={isTestingConnection ? 'cxd-btn is-busy' : 'cxd-btn'}
                    disabled={isTestingConnection}
                    title={
                      shortcutKeys(CONNECTION_DETAIL_KEYBOARD_MAP, 'test connection')
                        ? `Test connection — ${shortcutKeys(CONNECTION_DETAIL_KEYBOARD_MAP, 'test connection')}`
                        : 'Test connection'
                    }
                    onClick={() => void handleTestNow()}
                  >
                    <RefreshCw aria-hidden="true" />
                    Test now
                  </Button>
                  <Button
                    variant="ghost"
                    size={null}
                    type="button"
                    className="cxd-btn"
                    onClick={() => setCredentialsTarget({ connection: detail.connection })}
                  >
                    <KeyRound aria-hidden="true" />
                    Credentials
                  </Button>
                  <Button
                    variant="ghost"
                    size={null}
                    type="button"
                    className="cxd-ibtn"
                    aria-label={`Remove ${detail.connection.name}`}
                    title="Remove connection"
                    onClick={(event) => openRemoveDialog(event.currentTarget)}
                  >
                    <Trash2 aria-hidden="true" />
                  </Button>
                </>
              )}
            </div>
          </div>

          {isDatabase && (
            <VerdictBlock
              verdict={visibleVerdict ?? verdict}
              spark={spark}
              isBusy={isTestingConnection}
              grantSql={grantSql}
              showGrantSql={canManageConnection}
              onAction={handleVerdictAction}
              verdictRef={verdictRef}
              isPulsing={isPulsing}
            />
          )}

          <FactsStrip
            facts={facts}
            canManageConnection={canManageConnection}
            onUsedByClick={(trigger) => openRemoveDialog(trigger)}
          />

          <div className="cxd-tabs" role="tablist">
            <Button
              variant="ghost"
              size={null}
              type="button"
              role="tab"
              aria-selected={activeTab === 'datasets'}
              className={activeTab === 'datasets' ? 'cxd-tab is-on' : 'cxd-tab'}
              onClick={() => setActiveTab('datasets')}
            >
              Datasets{' '}
              <span className={connectionDown ? 'cxd-tab-n is-bad' : 'cxd-tab-n'}>
                {detail.datasets.length}
              </span>
            </Button>
            {isDatabase && (
              <Button
                variant="ghost"
                size={null}
                type="button"
                role="tab"
                aria-selected={activeTab === 'tables'}
                className={activeTab === 'tables' ? 'cxd-tab is-on' : 'cxd-tab'}
                onClick={() => setActiveTab('tables')}
              >
                Tables {relations !== null && <span className="cxd-tab-n">{relations.length}</span>}
              </Button>
            )}
            <Button
              variant="ghost"
              size={null}
              type="button"
              role="tab"
              aria-selected={activeTab === 'activity'}
              className={activeTab === 'activity' ? 'cxd-tab is-on' : 'cxd-tab'}
              onClick={() => setActiveTab('activity')}
            >
              Activity
            </Button>

            <div className="cxd-tab-right">
              {activeTab === 'datasets' && canRefreshPins && (
                <Button
                  variant="ghost"
                  size={null}
                  type="button"
                  className="cxd-btn"
                  disabled={Boolean(connectionDown)}
                  title={connectionDown ? "Can't refresh while the connection is down" : undefined}
                  onClick={handleRefreshAllDatasets}
                >
                  <RefreshCw aria-hidden="true" />
                  Refresh all
                </Button>
              )}
              {isDatabase && activeTab === 'tables' && !schema.blocked && (
                <>
                  <label className="cxd-search">
                    <Search aria-hidden="true" />
                    <Input
                      ref={searchInputRef}
                      type="search"
                      aria-label="Search relations"
                      placeholder={
                        relations ? `Search ${relations.length} relations…` : 'Search relations…'
                      }
                      value={relationsQuery}
                      onChange={(event) => setRelationsQuery(event.target.value)}
                    />
                    <Chip className="cxd-kbd">
                      {shortcutKeys(CONNECTION_DETAIL_KEYBOARD_MAP, 'search relations') ?? '/'}
                    </Chip>
                  </label>
                  <div className="cxd-segs" role="group" aria-label="Filter relations">
                    {RELATION_FILTERS.map((key) => (
                      <Button
                        variant="ghost"
                        size={null}
                        key={key}
                        type="button"
                        className={relationsFilter === key ? 'cxd-seg is-on' : 'cxd-seg'}
                        aria-pressed={relationsFilter === key}
                        onClick={() => setRelationsFilter(key)}
                      >
                        {RELATION_FILTER_LABELS[key]}
                        <span className="cxd-seg-count">{relationIndex?.counts[key] ?? 0}</span>
                      </Button>
                    ))}
                  </div>
                </>
              )}
            </div>
          </div>

          <div className="cxd-pane" role="tabpanel">
            {activeTab === 'datasets' && (
              <DatasetsPane
                datasets={detail.datasets}
                now={now}
                connectionDown={Boolean(connectionDown)}
                justRecovered={justRecovered}
                canChat={canChat}
                canRefresh={canRefreshPins}
                onActivate={handleDatasetActivate}
                onChat={handleDatasetChatIcon}
                onSemantic={handleDatasetSemanticIcon}
                onRefresh={handleDatasetRefreshIcon}
              />
            )}
            {isDatabase && activeTab === 'tables' && (
              <TablesPane
                blocked={schema.blocked}
                errorMessage={schema.error}
                index={relationIndex}
                query={relationsQuery}
                canConfigure={canConfigureDataset && !hasConnectionFailure(detail.connection.health)}
                onClearQuery={() => setRelationsQuery('')}
                onRetry={schema.retry}
                peeks={schema.peeks}
                onActivate={handleRelationActivate}
                onConfigure={handleConfigureRelation}
                onCopySelect={handleCopySelect}
              />
            )}
            {activeTab === 'activity' && <ActivityPane activity={detail.activity} />}
          </div>
        </>
      )}

      <RotateCredentialsDialog
        target={credentialsTarget}
        onOpenChange={(open) => {
          if (!open) setCredentialsTarget(null)
        }}
        onSaved={() => void handleCredentialsSaved()}
      />

      <RemoveConnectionDialog
        target={removeTarget}
        onOpenChange={(open) => {
          if (!open) setRemoveTarget(null)
        }}
        onConfirm={handleRemoveConfirm}
      />

      {toastMessage && (
        <div className="cxd-toast" role="status">
          {toastMessage}
        </div>
      )}
    </main>
  )
}
