import { describe, expect, it } from 'vitest'

import type { DatasetListItem } from '@/features/datasets/api'
import {
  RECENT_WINDOW_MS,
  attentionPrimaryAction,
  attentionSummary,
  attentionRank,
  buildDatasetIndex,
  connectionCount,
  filterCounts,
  formatRelativeOpened,
  formatRowCount,
  groupDatasets,
  highlightSegments,
  isDatasetGrouping,
  isDatasetView,
  matchesSearch,
  needsAttention,
  passesFilter,
  qualifiedName,
  sourceLabel,
  sortDatasets,
  sparkBars,
  statusPills,
  subtitleLine,
} from '@/features/datasets/datasetIndex'

const NOW = Date.parse('2026-07-29T12:00:00.000Z')

function minutesAgo(minutes: number): string {
  return new Date(NOW - minutes * 60_000).toISOString()
}

function dataset(overrides: Partial<DatasetListItem> = {}): DatasetListItem {
  return {
    id: 'ds-1',
    connection_id: 'conn-1',
    table_name: 'orders',
    schema_name: 'public',
    connection_name: 'prod-db',
    configurator_state: 'ready',
    row_count: 42_000,
    has_drift: false,
    is_sample: false,
    column_count: 4,
    column_names: ['order_id', 'customer', 'total', 'status'],
    dashboard_count: 0,
    pin_count: 0,
    can_chat: true,
    last_opened_at: null,
    ...overrides,
  }
}

describe('datasetIndex — identity + attention', () => {
  it('builds the qualified name from schema and table', () => {
    expect(qualifiedName(dataset({ schema_name: 'gold', table_name: 'daily' }))).toBe(
      'gold.daily',
    )
  })

  it('treats drift or any non-ready configurator state as needing attention', () => {
    expect(needsAttention(dataset())).toBe(false)
    expect(needsAttention(dataset({ has_drift: true }))).toBe(true)
    expect(needsAttention(dataset({ configurator_state: 'clarifying' }))).toBe(true)
    expect(needsAttention(dataset({ configurator_state: 'failed' }))).toBe(true)
  })

  it('ranks failure loudest, then drift, then pending states', () => {
    expect(attentionRank(dataset({ configurator_state: 'failed' }))).toBeGreaterThan(
      attentionRank(dataset({ has_drift: true })),
    )
    expect(attentionRank(dataset({ has_drift: true }))).toBeGreaterThan(
      attentionRank(dataset({ configurator_state: 'profiling' })),
    )
    expect(attentionRank(dataset({ configurator_state: 'profiling' }))).toBeGreaterThan(
      attentionRank(dataset()),
    )
  })
})

describe('datasetIndex — search', () => {
  it('matches the qualified table name, the connection, and profiled columns', () => {
    const ds = dataset({ column_names: ['order_id', 'refund_rate'] })
    expect(matchesSearch(ds, 'public.ord')).toBe(true)
    expect(matchesSearch(ds, 'ORDERS')).toBe(true)
    expect(matchesSearch(ds, 'prod')).toBe(true)
    expect(matchesSearch(ds, 'refund_rate')).toBe(true)
    expect(matchesSearch(ds, 'nothing_here')).toBe(false)
  })

  it('matches everything for a blank query', () => {
    expect(matchesSearch(dataset(), '   ')).toBe(true)
  })

  it('splits highlight segments on every case-insensitive occurrence', () => {
    expect(highlightSegments('order_orders', 'ORDER')).toEqual([
      { text: 'order', match: true },
      { text: '_', match: false },
      { text: 'order', match: true },
      { text: 's', match: false },
    ])
  })

  it('returns one plain segment when there is no query', () => {
    expect(highlightSegments('orders', '')).toEqual([{ text: 'orders', match: false }])
  })
})

describe('datasetIndex — filters', () => {
  it('scopes the attention segment to drifted or non-ready datasets', () => {
    expect(passesFilter(dataset(), 'attention', NOW)).toBe(false)
    expect(passesFilter(dataset({ has_drift: true }), 'attention', NOW)).toBe(true)
  })

  it('scopes the samples segment to auto-provisioned datasets', () => {
    expect(passesFilter(dataset({ is_sample: true }), 'samples', NOW)).toBe(true)
    expect(passesFilter(dataset(), 'samples', NOW)).toBe(false)
  })

  it('scopes recent to datasets opened inside the window, excluding never-opened', () => {
    expect(passesFilter(dataset({ last_opened_at: minutesAgo(30) }), 'recent', NOW)).toBe(
      true,
    )
    expect(
      passesFilter(
        dataset({ last_opened_at: new Date(NOW - RECENT_WINDOW_MS - 1000).toISOString() }),
        'recent',
        NOW,
      ),
    ).toBe(false)
    expect(passesFilter(dataset({ last_opened_at: null }), 'recent', NOW)).toBe(false)
  })

  it('counts every segment against the same set', () => {
    const counts = filterCounts(
      [
        dataset({ id: 'a' }),
        dataset({ id: 'b', has_drift: true }),
        dataset({ id: 'c', is_sample: true, last_opened_at: minutesAgo(10) }),
      ],
      NOW,
    )
    expect(counts).toEqual({ all: 3, attention: 1, recent: 1, samples: 1 })
  })
})

describe('datasetIndex — sorting', () => {
  it('sorts by name using schema.table then connection', () => {
    const sorted = sortDatasets(
      [
        dataset({ id: 'b', table_name: 'shipments' }),
        dataset({ id: 'a', table_name: 'customers' }),
      ],
      'name',
    )
    expect(sorted.map((d) => d.id)).toEqual(['a', 'b'])
  })

  it('sorts rows descending with unknown counts last', () => {
    const sorted = sortDatasets(
      [
        dataset({ id: 'unknown', row_count: null }),
        dataset({ id: 'small', row_count: 5 }),
        dataset({ id: 'big', row_count: 900_000 }),
      ],
      'rows',
    )
    expect(sorted.map((d) => d.id)).toEqual(['big', 'small', 'unknown'])
  })

  it('weighs dashboards above pins when sorting by usage', () => {
    const sorted = sortDatasets(
      [
        dataset({ id: 'pins-only', pin_count: 3 }),
        dataset({ id: 'one-dashboard', dashboard_count: 2 }),
      ],
      'uses',
    )
    expect(sorted.map((d) => d.id)).toEqual(['one-dashboard', 'pins-only'])
  })

  it('sorts most recently opened first and never-opened last', () => {
    const sorted = sortDatasets(
      [
        dataset({ id: 'never', last_opened_at: null }),
        dataset({ id: 'old', last_opened_at: minutesAgo(5000) }),
        dataset({ id: 'fresh', last_opened_at: minutesAgo(5) }),
      ],
      'recent',
    )
    expect(sorted.map((d) => d.id)).toEqual(['fresh', 'old', 'never'])
  })

  it('sorts the loudest status first', () => {
    const sorted = sortDatasets(
      [
        dataset({ id: 'ready' }),
        dataset({ id: 'drift', has_drift: true }),
        dataset({ id: 'failed', configurator_state: 'failed' }),
      ],
      'status',
    )
    expect(sorted.map((d) => d.id)).toEqual(['failed', 'drift', 'ready'])
  })
})

describe('datasetIndex — grouping', () => {
  const real = dataset({ id: 'real', connection_id: 'conn-real', connection_name: 'prod-db' })
  const sampleA = dataset({
    id: 'sample-a',
    connection_id: 'conn-s1',
    connection_name: 'Sample Orders 1',
    is_sample: true,
  })
  const sampleB = dataset({
    id: 'sample-b',
    connection_id: 'conn-s2',
    connection_name: 'Sample Orders 2',
    is_sample: true,
  })

  it('gives real connections their own group and rolls every sample into one', () => {
    const groups = groupDatasets([real, sampleA, sampleB], 'connection')
    expect(groups).toHaveLength(2)
    expect(groups[0]).toMatchObject({ label: 'prod-db', meta: '1 dataset', tag: null })
    expect(groups[1]).toMatchObject({
      key: 'samples',
      label: 'Sample connections',
      tag: 'Auto-provisioned',
      meta: '2 datasets from 2 connections',
    })
    expect(groups[1].datasets.map((d) => d.id)).toEqual(['sample-a', 'sample-b'])
  })

  it('splits by status and drops the empty half', () => {
    const groups = groupDatasets([real, dataset({ id: 'd', has_drift: true })], 'status')
    expect(groups.map((g) => g.label)).toEqual(['Needs attention', 'Ready'])

    const healthyOnly = groupDatasets([real], 'status')
    expect(healthyOnly.map((g) => g.label)).toEqual(['Ready'])
  })

  it('produces one unlabelled group when grouping is off', () => {
    const groups = groupDatasets([real, sampleA], 'none')
    expect(groups).toHaveLength(1)
    expect(groups[0].label).toBeNull()
    expect(groups[0].datasets).toHaveLength(2)
  })
})

describe('datasetIndex — buildDatasetIndex', () => {
  const all = [
    dataset({ id: 'a', table_name: 'orders' }),
    dataset({ id: 'b', table_name: 'customers', has_drift: true }),
    dataset({ id: 'c', table_name: 'shipments', is_sample: true }),
  ]

  it('reports a bare total when nothing is hidden and N / total when narrowed', () => {
    expect(
      buildDatasetIndex(all, {
        query: '',
        filter: 'all',
        grouping: 'none',
        sort: 'name',
        now: NOW,
      }).countLabel,
    ).toBe('3')

    expect(
      buildDatasetIndex(all, {
        query: 'orders',
        filter: 'all',
        grouping: 'none',
        sort: 'name',
        now: NOW,
      }).countLabel,
    ).toBe('1 / 3')
  })

  it('counts segments against the search-matched set', () => {
    const index = buildDatasetIndex(all, {
      query: 'customers',
      filter: 'all',
      grouping: 'none',
      sort: 'name',
      now: NOW,
    })
    expect(index.counts).toEqual({ all: 1, attention: 1, recent: 0, samples: 0 })
  })

  it('excludes collapsed groups from the keyboard cursor list', () => {
    const index = buildDatasetIndex(all, {
      query: '',
      filter: 'all',
      grouping: 'connection',
      sort: 'name',
      collapsedGroups: new Set(['samples']),
      now: NOW,
    })
    expect(index.visible).toHaveLength(3)
    expect(index.cursorable.map((d) => d.id)).toEqual(['b', 'a'])
  })

  it('reports whether the list is narrowed at all', () => {
    const base = { query: '', grouping: 'none', sort: 'name', now: NOW } as const
    expect(buildDatasetIndex(all, { ...base, filter: 'all' }).isFiltered).toBe(false)
    expect(buildDatasetIndex(all, { ...base, filter: 'samples' }).isFiltered).toBe(true)
    expect(
      buildDatasetIndex(all, { ...base, query: 'orders', filter: 'all' }).isFiltered,
    ).toBe(true)
  })
})

describe('datasetIndex — formatting', () => {
  it('abbreviates row counts and dashes unknown ones', () => {
    expect(formatRowCount(null)).toBe('—')
    expect(formatRowCount(5)).toBe('5')
    expect(formatRowCount(42_000)).toBe('42K')
    expect(formatRowCount(2_400_000)).toBe('2.4M')
  })

  it('renders relative open times across every bucket', () => {
    expect(formatRelativeOpened(null, NOW)).toBe('never')
    expect(formatRelativeOpened(minutesAgo(0), NOW)).toBe('just now')
    expect(formatRelativeOpened(minutesAgo(12), NOW)).toBe('12 min ago')
    expect(formatRelativeOpened(minutesAgo(180), NOW)).toBe('3 hr ago')
    expect(formatRelativeOpened(minutesAgo(1500), NOW)).toBe('yesterday')
    expect(formatRelativeOpened(minutesAgo(7200), NOW)).toBe('5 days ago')
    expect(formatRelativeOpened('not-a-date', NOW)).toBe('never')
  })

  it('counts distinct connections and summarises health', () => {
    const items = [
      dataset({ id: 'a', connection_id: 'c1' }),
      dataset({ id: 'b', connection_id: 'c1' }),
      dataset({ id: 'c', connection_id: 'c2' }),
    ]
    expect(connectionCount(items)).toBe(2)
    expect(subtitleLine(items)).toBe('Across 2 connections · all healthy')
    expect(
      subtitleLine([
        ...items,
        dataset({ id: 'd', connection_id: 'c2', has_drift: true }),
      ]),
    ).toBe('Across 2 connections · 1 needs attention')
  })
})

describe('datasetIndex — status pills', () => {
  it('renders no pill for a healthy ready dataset', () => {
    expect(statusPills(dataset())).toEqual([])
  })

  it('renders only the drift pill for a drifted ready dataset', () => {
    expect(statusPills(dataset({ has_drift: true }))).toEqual([
      { key: 'drift', label: 'Drift', tone: 'drift', testId: 'drift-badge' },
    ])
  })

  it('renders the configurator pill for pending-ish and failed states', () => {
    expect(statusPills(dataset({ configurator_state: 'clarifying' }))).toEqual([
      {
        key: 'configurator',
        label: 'Clarifying',
        tone: 'pending',
        testId: 'configurator-badge',
      },
    ])
    expect(statusPills(dataset({ configurator_state: 'failed' }))[0]).toMatchObject({
      label: 'Failed',
      tone: 'failed',
    })
    expect(statusPills(dataset({ configurator_state: 'profiling' }))[0].label).toBe(
      'Profiling',
    )
    expect(statusPills(dataset({ configurator_state: 'pending' }))[0].label).toBe(
      'Pending',
    )
  })

  it('renders both pills when a dataset drifted and is not ready', () => {
    const pills = statusPills(
      dataset({ has_drift: true, configurator_state: 'clarifying' }),
    )
    expect(pills.map((p) => p.testId)).toEqual(['drift-badge', 'configurator-badge'])
  })
})

describe('datasetIndex — attention roll-up', () => {
  it('is null when every dataset is healthy', () => {
    expect(attentionSummary([dataset(), dataset({ id: 'b' })])).toBeNull()
  })

  it('names the dataset and its blast radius when exactly one needs attention', () => {
    const summary = attentionSummary([
      dataset(),
      dataset({
        id: 'drifted',
        table_name: 'orders',
        connection_name: 'Sample Orders 771be2ad',
        has_drift: true,
        dashboard_count: 2,
        pin_count: 4,
      }),
    ])
    expect(summary).not.toBeNull()
    expect(summary?.total).toBe(1)
    expect(summary?.headline).toBe('1 dataset drifted')
    expect(summary?.detail).toBe(
      'public.orders on Sample Orders 771be2ad changed shape since it was profiled. 2 dashboards and 4 pins depend on it.',
    )
    expect(summary?.single?.id).toBe('drifted')
  })

  it('says nothing depends on a lone dataset with no dashboards or pins', () => {
    const summary = attentionSummary([dataset({ has_drift: true })])
    expect(summary?.detail).toContain('Nothing depends on it yet.')
  })

  it('summarises the actual counts when several need attention', () => {
    const summary = attentionSummary([
      dataset({ id: 'a', has_drift: true }),
      dataset({ id: 'b', configurator_state: 'failed' }),
      dataset({ id: 'c', configurator_state: 'clarifying' }),
      dataset({ id: 'd', configurator_state: 'profiling' }),
      dataset({ id: 'e' }),
    ])
    expect(summary?.total).toBe(4)
    expect(summary?.headline).toBe('4 datasets need attention')
    expect(summary?.detail).toBe(
      '1 drifted, 1 failed to profile, 1 waiting on answers, 1 still profiling. Filter to Needs attention to work through them.',
    )
    expect(summary?.single).toBeNull()
  })
})

describe('datasetIndex — attention primary action', () => {
  it('sends a drifted dataset to settings', () => {
    expect(
      attentionPrimaryAction(dataset({ has_drift: true }), true),
    ).toEqual({ label: 'Review drift', routeId: 'datasetSettings' })
  })

  it('continues configuration when the actor can run the configurator', () => {
    expect(
      attentionPrimaryAction(dataset({ configurator_state: 'clarifying' }), true),
    ).toEqual({ label: 'Continue configuration', routeId: 'datasetConfigure' })
  })

  it('keeps Review dataset when the actor cannot run the configurator', () => {
    expect(
      attentionPrimaryAction(dataset({ configurator_state: 'clarifying' }), false),
    ).toEqual({ label: 'Review dataset', routeId: 'datasetSettings' })
  })
})

describe('datasetIndex — misc', () => {
  it('derives stable in-range sparkline bars from the dataset id', () => {
    const first = sparkBars('ds-1')
    expect(first).toHaveLength(7)
    expect(first).toEqual(sparkBars('ds-1'))
    expect(first).not.toEqual(sparkBars('ds-2'))
    first.forEach((height) => {
      expect(height).toBeGreaterThan(0)
      expect(height).toBeLessThanOrEqual(1)
    })
  })

  it('validates persisted grouping and view values', () => {
    expect(isDatasetGrouping('connection')).toBe(true)
    expect(isDatasetGrouping('bogus')).toBe(false)
    expect(isDatasetView('cards')).toBe(true)
    expect(isDatasetView(null)).toBe(false)
  })
})


it('displays and finds file datasets by their chosen name without storage identifiers', () => {
  const imported = dataset({ engine: 'file', schema_name: 'file_f4c92', connection_name: 'Stock by site' })
  expect(qualifiedName(imported)).toBe('Stock by site')
  expect(sourceLabel(imported)).toBe('File snapshot')
  expect(matchesSearch(imported, 'Stock')).toBe(true)
  expect(matchesSearch(imported, 'file_f4c92')).toBe(false)
})

it('counts only configured connections and finds the starter without disallowing real work', () => {
  const starter = dataset({
    id: 'sample', is_sample: false, is_starter: true, display_name: 'Daily KPIs',
    schema_name: 'internal_fixture', table_name: 'daily_kpis', connection_name: 'Sample data',
  })
  const file = dataset({
    id: 'file', engine: 'file', connection_name: 'Stock by site', table_name: 'stock_by_site',
  })
  const warehouse = dataset({ id: 'warehouse', connection_id: 'live' })
  const all = [starter, warehouse, file]
  expect(connectionCount(all)).toBe(1)
  expect(subtitleLine(all)).toBe('1 connection · 1 file snapshot · 1 sample')
  expect(subtitleLine([starter, file])).toBe('1 file snapshot · 1 sample')
  expect(qualifiedName(starter)).toBe('Daily KPIs')
  expect(matchesSearch(starter, 'daily_kpis')).toBe(true)
  expect(matchesSearch(starter, 'internal_fixture')).toBe(false)
  expect(matchesSearch(file, 'stock_by_site')).toBe(true)
  expect(matchesSearch(file, 'file snapshot')).toBe(true)
  expect(passesFilter(starter, 'samples', NOW)).toBe(true)
  expect(groupDatasets(all, 'connection').map((group) => group.key)).toEqual([
    'connection:live', 'files', 'samples',
  ])
})
