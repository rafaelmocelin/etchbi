/**
 * Datasets index — the pure derivation layer behind the datasets page.
 *
 * Search matching, filter predicates, sort comparators, group assembly,
 * relative-time and row-count formatting, the attention roll-up, and the
 * deterministic card sparkline all live here as I/O-free functions so they can
 * be unit-tested directly. `DatasetsListPage` owns only view state + wiring.
 */

import type { DatasetListItem } from './api'

// ── vocabulary ──────────────────────────────────────────────────────────────

export type DatasetGrouping = 'connection' | 'none' | 'status'
export type DatasetView = 'rows' | 'cards'
export type DatasetFilterKey = 'all' | 'attention' | 'recent' | 'samples'
export type DatasetSortKey = 'name' | 'rows' | 'uses' | 'recent' | 'status'

/** Cycle order for the `G` shortcut. */
export const DATASET_GROUPINGS: readonly DatasetGrouping[] = [
  'connection',
  'none',
  'status',
] as const

export const DATASET_FILTERS: readonly DatasetFilterKey[] = [
  'all',
  'attention',
  'recent',
  'samples',
] as const

export function isDatasetGrouping(value: unknown): value is DatasetGrouping {
  return (
    value === 'connection' || value === 'none' || value === 'status'
  )
}

export function isDatasetView(value: unknown): value is DatasetView {
  return value === 'rows' || value === 'cards'
}

/** "Recent" means opened within the last 48 hours (matches the design comp). */
export const RECENT_WINDOW_MS = 48 * 60 * 60 * 1000

// ── identity ────────────────────────────────────────────────────────────────

interface DatasetIdentity {
  table_name: string
  display_name?: string
  engine?: string
  connection_name?: string
  file_source?: { name: string } | null
}

/** Keep access to conversation history while directing first clicks to usable Reports. */
export function preferChat(dataset: { can_chat: boolean; model_setup?: string }): boolean {
  return dataset.can_chat && !dataset.model_setup
}

/** Old file responses had the chosen title on the source or its managed connection. */
export function datasetTitle(dataset: DatasetIdentity): string {
  return dataset.display_name || dataset.file_source?.name ||
    (dataset.engine === 'file' && dataset.connection_name) || dataset.table_name
}

export function qualifiedName(dataset: DatasetIdentity & { schema_name: string }): string {
  return dataset.engine === 'file' || dataset.display_name
    ? datasetTitle(dataset)
    : `${dataset.schema_name}.${dataset.table_name}`
}

function sample(dataset: DatasetListItem): boolean {
  return dataset.is_sample || !!dataset.is_starter
}

export function sourceLabel(dataset: DatasetListItem): string {
  return dataset.engine === 'file' ? 'File snapshot' : dataset.connection_name
}

/**
 * A dataset needs attention when the schema drifted or the configurator has
 * not reached `ready`. This is the single definition the filter segment, the
 * status grouping, and the attention strip all share.
 */
export function needsAttention(dataset: DatasetListItem): boolean {
  return dataset.has_drift || dataset.configurator_state !== 'ready'
}

// ── search ──────────────────────────────────────────────────────────────────

export function normalizeQuery(query: string): string {
  return query.trim().toLowerCase()
}

/** Matches qualified table name, connection name, or any profiled column. */
export function matchesSearch(dataset: DatasetListItem, query: string): boolean {
  const needle = normalizeQuery(query)
  if (!needle) return true
  if (qualifiedName(dataset).toLowerCase().includes(needle)) return true
  if (dataset.is_starter && dataset.table_name.toLowerCase().includes(needle)) return true
  if (sourceLabel(dataset).toLowerCase().includes(needle)) return true
  if (dataset.engine === 'file' && dataset.table_name.toLowerCase().includes(needle)) return true
  return dataset.column_names.some((column) =>
    column.toLowerCase().includes(needle),
  )
}

export interface HighlightSegment {
  text: string
  match: boolean
}

/** Splits `text` into alternating plain / matched segments for `.mark` shading. */
export function highlightSegments(
  text: string,
  query: string,
): HighlightSegment[] {
  const needle = normalizeQuery(query)
  if (!needle) return [{ text, match: false }]

  const haystack = text.toLowerCase()
  const segments: HighlightSegment[] = []
  let cursor = 0

  for (;;) {
    const at = haystack.indexOf(needle, cursor)
    if (at < 0) break
    if (at > cursor) segments.push({ text: text.slice(cursor, at), match: false })
    segments.push({ text: text.slice(at, at + needle.length), match: true })
    cursor = at + needle.length
  }

  if (cursor < text.length) {
    segments.push({ text: text.slice(cursor), match: false })
  }
  return segments.length > 0 ? segments : [{ text, match: false }]
}

// ── filters ─────────────────────────────────────────────────────────────────

function openedAtMs(dataset: DatasetListItem): number | null {
  if (!dataset.last_opened_at) return null
  const parsed = Date.parse(dataset.last_opened_at)
  return Number.isNaN(parsed) ? null : parsed
}

export function passesFilter(
  dataset: DatasetListItem,
  filter: DatasetFilterKey,
  now: number = Date.now(),
): boolean {
  switch (filter) {
    case 'attention':
      return needsAttention(dataset)
    case 'samples':
      return sample(dataset)
    case 'recent': {
      const opened = openedAtMs(dataset)
      return opened !== null && now - opened <= RECENT_WINDOW_MS
    }
    default:
      return true
  }
}

export type DatasetFilterCounts = Record<DatasetFilterKey, number>

/**
 * Segment counts are computed against the *search-matched* set so the numbers
 * describe what each segment would actually show.
 */
export function filterCounts(
  datasets: readonly DatasetListItem[],
  now: number = Date.now(),
): DatasetFilterCounts {
  const counts: DatasetFilterCounts = {
    all: 0,
    attention: 0,
    recent: 0,
    samples: 0,
  }
  for (const filter of DATASET_FILTERS) {
    counts[filter] = datasets.filter((dataset) =>
      passesFilter(dataset, filter, now),
    ).length
  }
  return counts
}

// ── sorting ─────────────────────────────────────────────────────────────────

function nameKey(dataset: DatasetListItem): string {
  return `${qualifiedName(dataset)} ${dataset.connection_name}`
}

function usesWeight(dataset: DatasetListItem): number {
  // Dashboards are the heavier dependency — a broken dataset breaks a whole
  // dashboard, where a pin is a single tile.
  return dataset.dashboard_count * 2 + dataset.pin_count
}

/** Higher = louder. Drives the `status` sort and the "Needs attention" group. */
export function attentionRank(dataset: DatasetListItem): number {
  if (dataset.configurator_state === 'failed') return 4
  if (dataset.has_drift) return 3
  if (
    dataset.configurator_state === 'clarifying' ||
    dataset.configurator_state === 'profiling' ||
    dataset.configurator_state === 'pending'
  ) {
    return 2
  }
  return dataset.configurator_state === 'ready' ? 0 : 1
}

export function sortDatasets(
  datasets: readonly DatasetListItem[],
  sort: DatasetSortKey,
): DatasetListItem[] {
  const byName = (a: DatasetListItem, b: DatasetListItem) =>
    nameKey(a).localeCompare(nameKey(b))

  return [...datasets].sort((a, b) => {
    switch (sort) {
      case 'rows': {
        const left = a.row_count ?? -1
        const right = b.row_count ?? -1
        return right - left || byName(a, b)
      }
      case 'uses':
        return usesWeight(b) - usesWeight(a) || byName(a, b)
      case 'recent': {
        // Most recently opened first; never-opened always last.
        const left = openedAtMs(a) ?? Number.NEGATIVE_INFINITY
        const right = openedAtMs(b) ?? Number.NEGATIVE_INFINITY
        return right - left || byName(a, b)
      }
      case 'status':
        return attentionRank(b) - attentionRank(a) || byName(a, b)
      default:
        return byName(a, b)
    }
  })
}

// ── grouping ────────────────────────────────────────────────────────────────

export interface DatasetGroup {
  /** Stable key for collapse state. */
  key: string
  /** `null` for the single implicit group under `Group: none`. */
  label: string | null
  tag: string | null
  meta: string | null
  datasets: DatasetListItem[]
}

export const SAMPLE_GROUP_KEY = 'samples'

function plural(count: number, singular: string, pluralForm?: string): string {
  return `${count} ${count === 1 ? singular : (pluralForm ?? `${singular}s`)}`
}

export function groupDatasets(
  datasets: readonly DatasetListItem[],
  grouping: DatasetGrouping,
): DatasetGroup[] {
  if (grouping === 'none') {
    return [
      { key: 'all', label: null, tag: null, meta: null, datasets: [...datasets] },
    ]
  }

  if (grouping === 'status') {
    const attention = datasets.filter(needsAttention)
    const ready = datasets.filter((dataset) => !needsAttention(dataset))
    return [
      {
        key: 'attention',
        label: 'Needs attention',
        tag: null,
        meta: plural(attention.length, 'dataset'),
        datasets: attention,
      },
      {
        key: 'ready',
        label: 'Ready',
        tag: null,
        meta: plural(ready.length, 'dataset'),
        datasets: ready,
      },
    ].filter((group) => group.datasets.length > 0)
  }

  // grouping === 'connection': real connections keep their own group; every
  // auto-provisioned sample dataset collapses into one roll-up group.
  const groups: DatasetGroup[] = []
  const byConnection = new Map<string, DatasetListItem[]>()
  const files: DatasetListItem[] = []
  const samples: DatasetListItem[] = []

  for (const dataset of datasets) {
    if (dataset.engine === 'file') {
      files.push(dataset)
      continue
    }
    if (sample(dataset)) {
      samples.push(dataset)
      continue
    }
    const bucket = byConnection.get(dataset.connection_id)
    if (bucket) bucket.push(dataset)
    else byConnection.set(dataset.connection_id, [dataset])
  }

  for (const [connectionId, items] of byConnection) {
    groups.push({
      key: `connection:${connectionId}`,
      label: items[0].connection_name,
      tag: null,
      meta: plural(items.length, 'dataset'),
      datasets: items,
    })
  }

  if (files.length > 0) {
    groups.push({
      key: 'files',
      label: 'File snapshots',
      tag: null,
      meta: plural(files.length, 'dataset'),
      datasets: files,
    })
  }

  if (samples.length > 0) {
    const connections = new Set(samples.map((dataset) => dataset.connection_id))
    groups.push({
      key: SAMPLE_GROUP_KEY,
      label: 'Sample connections',
      tag: 'Auto-provisioned',
      meta: `${plural(samples.length, 'dataset')} from ${plural(
        connections.size,
        'connection',
      )}`,
      datasets: samples,
    })
  }

  return groups
}

// ── the whole derivation ────────────────────────────────────────────────────

export interface DatasetIndexState {
  query: string
  filter: DatasetFilterKey
  grouping: DatasetGrouping
  sort: DatasetSortKey
  collapsedGroups?: ReadonlySet<string>
  now?: number
}

export interface DatasetIndexResult {
  groups: DatasetGroup[]
  /** Everything that survived search + filter, in sort order. */
  visible: DatasetListItem[]
  /** Cursor targets — excludes datasets inside collapsed groups. */
  cursorable: DatasetListItem[]
  visibleCount: number
  totalCount: number
  /** `"9"` when nothing is hidden, `"3 / 9"` when search or a filter narrows it. */
  countLabel: string
  counts: DatasetFilterCounts
  isFiltered: boolean
}

export function buildDatasetIndex(
  datasets: readonly DatasetListItem[],
  state: DatasetIndexState,
): DatasetIndexResult {
  const now = state.now ?? Date.now()
  const collapsed = state.collapsedGroups ?? new Set<string>()

  const matched = datasets.filter((dataset) => matchesSearch(dataset, state.query))
  const visible = sortDatasets(
    matched.filter((dataset) => passesFilter(dataset, state.filter, now)),
    state.sort,
  )
  const groups = groupDatasets(visible, state.grouping)
  const cursorable = groups.flatMap((group) =>
    collapsed.has(group.key) ? [] : group.datasets,
  )

  return {
    groups,
    visible,
    cursorable,
    visibleCount: visible.length,
    totalCount: datasets.length,
    countLabel:
      visible.length === datasets.length
        ? `${datasets.length}`
        : `${visible.length} / ${datasets.length}`,
    counts: filterCounts(matched, now),
    isFiltered: normalizeQuery(state.query) !== '' || state.filter !== 'all',
  }
}

// ── formatting ──────────────────────────────────────────────────────────────

export function formatRowCount(count: number | null): string {
  if (count === null) return '—'
  if (count >= 1_000_000) return `${(count / 1_000_000).toFixed(1)}M`
  if (count >= 1_000) return `${Math.round(count / 1_000)}K`
  return `${count}`
}

/** "just now" · "12 min ago" · "3 hr ago" · "yesterday" · "5 days ago" · "never" */
export function formatRelativeOpened(
  lastOpenedAt: string | null,
  now: number = Date.now(),
): string {
  if (!lastOpenedAt) return 'never'
  const parsed = Date.parse(lastOpenedAt)
  if (Number.isNaN(parsed)) return 'never'

  const minutes = Math.floor((now - parsed) / 60_000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes} min ago`
  if (minutes < 1_440) return `${Math.round(minutes / 60)} hr ago`
  if (minutes < 2_880) return 'yesterday'
  return `${Math.round(minutes / 1_440)} days ago`
}

export function connectionCount(datasets: readonly DatasetListItem[]): number {
  return new Set(datasets
    .filter((dataset) => dataset.engine !== 'file' && !sample(dataset))
    .map((dataset) => dataset.connection_id)).size
}

/** Managed upload storage and sample readers are not user-configured connections. */
export function subtitleLine(datasets: readonly DatasetListItem[]): string {
  const connections = connectionCount(datasets)
  const files = datasets.filter((dataset) => dataset.engine === 'file').length
  const samples = datasets.filter(sample).length
  const attention = datasets.filter(needsAttention).length
  const parts: string[] = []
  if (connections) {
    parts.push(files || samples ? plural(connections, 'connection') : `Across ${plural(connections, 'connection')}`)
  }
  if (files) parts.push(plural(files, 'file snapshot'))
  if (samples) parts.push(plural(samples, 'sample'))
  if (attention) parts.push(`${attention} ${attention === 1 ? 'needs' : 'need'} attention`)
  else if (connections && !files && !samples) parts.push('all healthy')
  return parts.join(' · ')
}

// ── status pills ────────────────────────────────────────────────────────────

export type StatusTone = 'drift' | 'failed' | 'pending'

export interface StatusPill {
  key: string
  label: string
  tone: StatusTone
  /** Kept stable for the e2e + unit suites. */
  testId: 'drift-badge' | 'configurator-badge'
}

function configuratorLabel(state: string): string {
  switch (state) {
    case 'pending':
      return 'Pending'
    case 'clarifying':
      return 'Clarifying'
    case 'profiling':
      return 'Profiling'
    case 'failed':
      return 'Failed'
    default:
      return state.charAt(0).toUpperCase() + state.slice(1)
  }
}

/**
 * A `ready` dataset with no drift renders **no pill at all** — "Ready" is the
 * default and defaults shouldn't shout (comp §03 status vocabulary).
 */
export function statusPills(dataset: DatasetListItem): StatusPill[] {
  const pills: StatusPill[] = []
  if (dataset.has_drift) {
    pills.push({
      key: 'drift',
      label: 'Drift',
      tone: 'drift',
      testId: 'drift-badge',
    })
  }
  if (dataset.configurator_state !== 'ready') {
    pills.push({
      key: 'configurator',
      label: configuratorLabel(dataset.configurator_state),
      tone: dataset.configurator_state === 'failed' ? 'failed' : 'pending',
      testId: 'configurator-badge',
    })
  }
  return pills
}

// ── attention roll-up ───────────────────────────────────────────────────────

export interface AttentionSummary {
  total: number
  drift: number
  failed: number
  clarifying: number
  profiling: number
  headline: string
  detail: string
  /** Set only when exactly one dataset needs attention. */
  single: DatasetListItem | null
}

/** Headline verb phrase for the one-dataset case: "1 dataset <phrase>". */
function singleHeadlinePhrase(dataset: DatasetListItem): string {
  if (dataset.configurator_state === 'failed') return 'failed to profile'
  if (dataset.has_drift) return 'drifted'
  if (dataset.configurator_state === 'clarifying') return 'is waiting on answers'
  if (dataset.configurator_state === 'profiling') return 'is still profiling'
  return 'is not profiled yet'
}

function singleDetailSentence(dataset: DatasetListItem): string {
  const where = dataset.engine === 'file'
    ? datasetTitle(dataset)
    : `${qualifiedName(dataset)} on ${dataset.connection_name}`
  if (dataset.configurator_state === 'failed') {
    return `${where} could not be profiled.`
  }
  if (dataset.has_drift) return `${where} changed shape since it was profiled.`
  if (dataset.configurator_state === 'clarifying') {
    return `${where} is waiting on configurator answers.`
  }
  if (dataset.configurator_state === 'profiling') {
    return `${where} is still being profiled.`
  }
  return `${where} has not been profiled yet.`
}

function dependencyPhrase(dataset: DatasetListItem): string {
  const parts: string[] = []
  if (dataset.dashboard_count > 0) {
    parts.push(plural(dataset.dashboard_count, 'dashboard'))
  }
  if (dataset.pin_count > 0) parts.push(plural(dataset.pin_count, 'pin'))
  if (parts.length === 0) return 'Nothing depends on it yet.'
  const total = dataset.dashboard_count + dataset.pin_count
  return `${parts.join(' and ')} ${total === 1 ? 'depends' : 'depend'} on it.`
}

/** `null` when every dataset is healthy — the strip renders only when non-null. */
export function attentionSummary(
  datasets: readonly DatasetListItem[],
): AttentionSummary | null {
  const affected = datasets.filter(needsAttention)
  if (affected.length === 0) return null

  const countState = (state: string) =>
    affected.filter((dataset) => dataset.configurator_state === state).length

  const drift = affected.filter((dataset) => dataset.has_drift).length
  const failed = countState('failed')
  const clarifying = countState('clarifying')
  const profiling = countState('profiling')
  const single = affected.length === 1 ? affected[0] : null

  if (single) {
    return {
      total: 1,
      drift,
      failed,
      clarifying,
      profiling,
      headline: `1 dataset ${singleHeadlinePhrase(single)}`,
      detail: `${singleDetailSentence(single)} ${dependencyPhrase(single)}`,
      single,
    }
  }

  const parts: string[] = []
  if (drift > 0) parts.push(`${drift} drifted`)
  if (failed > 0) parts.push(`${failed} failed to profile`)
  if (clarifying > 0) parts.push(`${clarifying} waiting on answers`)
  if (profiling > 0) parts.push(`${profiling} still profiling`)

  return {
    total: affected.length,
    drift,
    failed,
    clarifying,
    profiling,
    headline: `${affected.length} datasets need attention`,
    detail: `${
      parts.length > 0
        ? `${parts.join(', ')}. `
        : ''
    }Filter to Needs attention to work through them.`,
    single: null,
  }
}

export type AttentionPrimaryAction = {
  label: string
  routeId: 'datasetConfigure' | 'datasetSettings'
}

/**
 * The attention strip's single-dataset CTA.
 * Drift still goes to Settings. An unfinished configurator goes to Continue
 * when the actor can run it; otherwise Settings (read-only / waiting on admin).
 */
export function attentionPrimaryAction(
  dataset: DatasetListItem,
  canRunConfigurator: boolean,
): AttentionPrimaryAction {
  if (dataset.has_drift) {
    return { label: 'Review drift', routeId: 'datasetSettings' }
  }
  if (canRunConfigurator && dataset.configurator_state !== 'ready') {
    return { label: 'Continue configuration', routeId: 'datasetConfigure' }
  }
  return { label: 'Review dataset', routeId: 'datasetSettings' }
}

export function canContinueConfiguration(
  dataset: DatasetListItem,
  canRunConfigurator: boolean,
): boolean {
  return canRunConfigurator && dataset.configurator_state !== 'ready'
}

// ── card sparkline ──────────────────────────────────────────────────────────

/**
 * Deterministic decorative bar heights (0–1) derived from the dataset id, so a
 * card looks the same on every render. This is **decoration, not data** — the
 * card renders it without an axis, tooltip, or metric label.
 */
export function sparkBars(seed: string, count = 7): number[] {
  let hash = 2166136261
  const bars: number[] = []
  for (let index = 0; index < count; index += 1) {
    const chunk = `${seed}:${index}`
    for (let position = 0; position < chunk.length; position += 1) {
      hash ^= chunk.charCodeAt(position)
      hash = Math.imul(hash, 16777619)
    }
    bars.push(0.32 + ((hash >>> 9) % 69) / 100)
  }
  return bars
}
