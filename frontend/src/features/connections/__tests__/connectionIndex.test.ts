import { describe, expect, it } from 'vitest'

import type { ConnectionSummary } from '@/features/connections/api'
import {
  attentionSummary,
  buildConnectionIndex,
  dsn,
  filterCounts,
  formatLatency,
  formatRelativeQuery,
  groupConnections,
  healthLabel,
  healthPresentation,
  healthRank,
  highlightSegments,
  isConnectionGrouping,
  matchesSearch,
  needsAttention,
  passesFilter,
  remedyLabel,
  sortConnections,
  subtitleLine,
} from '@/features/connections/connectionIndex'

const NOW = Date.parse('2026-07-29T12:00:00.000Z')

function minutesAgo(minutes: number): string {
  return new Date(NOW - minutes * 60_000).toISOString()
}

function connection(overrides: Partial<ConnectionSummary> = {}): ConnectionSummary {
  return {
    id: 'conn-1',
    workspace_id: 'ws-1',
    name: 'prod-db',
    host: 'db.internal.example.com',
    port: 5432,
    database_name: 'app',
    username: 'etchbi_ro',
    is_sample: false,
    dataset_count: 3,
    dashboard_count: 1,
    last_query_at: null,
    health: 'ok',
    latency_ms: 34,
    checked_at: null,
    server_version: '15.4',
    error_detail: null,
    ...overrides,
  }
}

describe('connectionIndex — identity + attention', () => {
  it('builds the DSN from username, host, port, and database', () => {
    expect(
      dsn(connection({ username: 'ro', host: 'db.local', port: 5433, database_name: 'orders' })),
    ).toBe('ro@db.local:5433/orders')
  })

  it('treats only unreachable, auth_failed, and read_write as needing attention', () => {
    expect(needsAttention(connection({ health: 'unreachable' }))).toBe(true)
    expect(needsAttention(connection({ health: 'auth_failed' }))).toBe(true)
    expect(needsAttention(connection({ health: 'read_write' }))).toBe(true)
  })

  it('does not treat slow or untested as needing attention', () => {
    // Both are still functioning connections — slow is a latency fact, and
    // untested just means no probe has run yet, not that one failed.
    expect(needsAttention(connection({ health: 'slow' }))).toBe(false)
    expect(needsAttention(connection({ health: 'untested' }))).toBe(false)
    expect(needsAttention(connection({ health: 'ok' }))).toBe(false)
  })
})

describe('connectionIndex — search', () => {
  it('matches the name and every part of the DSN', () => {
    const c = connection({
      name: 'Warehouse prod',
      host: 'db.internal.example.com',
      database_name: 'analytics',
      username: 'etchbi_ro',
    })
    expect(matchesSearch(c, 'warehouse')).toBe(true)
    expect(matchesSearch(c, 'INTERNAL')).toBe(true)
    expect(matchesSearch(c, 'analytics')).toBe(true)
    expect(matchesSearch(c, 'etchbi_ro')).toBe(true)
    expect(matchesSearch(c, 'nothing_here')).toBe(false)
  })

  it('matches everything for a blank query', () => {
    expect(matchesSearch(connection(), '   ')).toBe(true)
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
    expect(highlightSegments('prod-db', '')).toEqual([{ text: 'prod-db', match: false }])
  })
})

describe('connectionIndex — filters', () => {
  it('scopes attention to genuine failure states', () => {
    expect(passesFilter(connection({ health: 'unreachable' }), 'attention')).toBe(true)
    expect(passesFilter(connection({ health: 'slow' }), 'attention')).toBe(false)
    expect(passesFilter(connection({ health: 'ok' }), 'attention')).toBe(false)
  })

  it('scopes unused to connections with zero datasets', () => {
    expect(passesFilter(connection({ dataset_count: 0 }), 'unused')).toBe(true)
    expect(passesFilter(connection({ dataset_count: 1 }), 'unused')).toBe(false)
  })

  it('scopes samples to auto-provisioned connections', () => {
    expect(passesFilter(connection({ is_sample: true }), 'samples')).toBe(true)
    expect(passesFilter(connection(), 'samples')).toBe(false)
  })

  it('counts every segment against the same set', () => {
    const counts = filterCounts([
      connection({ id: 'a' }),
      connection({ id: 'b', health: 'unreachable' }),
      connection({ id: 'c', is_sample: true, dataset_count: 0 }),
    ])
    expect(counts).toEqual({ all: 3, attention: 1, unused: 1, samples: 1 })
  })
})

describe('connectionIndex — sorting', () => {
  it('sorts by name, locale-aware ascending', () => {
    const sorted = sortConnections(
      [connection({ id: 'b', name: 'staging' }), connection({ id: 'a', name: 'analytics' })],
      'name',
    )
    expect(sorted.map((c) => c.id)).toEqual(['a', 'b'])
  })

  it('does not mutate the input array', () => {
    const input = [connection({ id: 'b', name: 'b' }), connection({ id: 'a', name: 'a' })]
    const originalOrder = input.map((c) => c.id)
    sortConnections(input, 'name')
    expect(input.map((c) => c.id)).toEqual(originalOrder)
  })

  it('weighs datasets double dashboards when sorting by usage', () => {
    // 2 datasets (weight 4) narrowly outweighs 3 dashboards (weight 3) — the
    // per-unit weight is what doubles, not a blanket "datasets win" rule.
    const sorted = sortConnections(
      [
        connection({ id: 'three-dashboards', dataset_count: 0, dashboard_count: 3 }),
        connection({ id: 'two-datasets', dataset_count: 2, dashboard_count: 0 }),
      ],
      'uses',
    )
    expect(sorted.map((c) => c.id)).toEqual(['two-datasets', 'three-dashboards'])
  })

  it('sorts most recently queried first and never-queried last', () => {
    const sorted = sortConnections(
      [
        connection({ id: 'never', last_query_at: null }),
        connection({ id: 'old', last_query_at: minutesAgo(5000) }),
        connection({ id: 'fresh', last_query_at: minutesAgo(5) }),
      ],
      'recent',
    )
    expect(sorted.map((c) => c.id)).toEqual(['fresh', 'old', 'never'])
  })

  it('sorts the loudest health status first', () => {
    const sorted = sortConnections(
      [
        connection({ id: 'ok', health: 'ok' }),
        connection({ id: 'slow', health: 'slow' }),
        connection({ id: 'untested', health: 'untested' }),
        connection({ id: 'read_write', health: 'read_write' }),
        connection({ id: 'auth_failed', health: 'auth_failed' }),
        connection({ id: 'unreachable', health: 'unreachable' }),
      ],
      'health',
    )
    expect(sorted.map((c) => c.id)).toEqual([
      'unreachable',
      'auth_failed',
      'read_write',
      'untested',
      'slow',
      'ok',
    ])
  })

  it('ranks health severity consistently with the health sort', () => {
    expect(healthRank('unreachable')).toBeGreaterThan(healthRank('auth_failed'))
    expect(healthRank('auth_failed')).toBeGreaterThan(healthRank('read_write'))
    expect(healthRank('read_write')).toBeGreaterThan(healthRank('untested'))
    expect(healthRank('untested')).toBeGreaterThan(healthRank('slow'))
    expect(healthRank('slow')).toBeGreaterThan(healthRank('ok'))
  })
})

describe('connectionIndex — grouping', () => {
  const real = connection({ id: 'real', name: 'prod-db', is_sample: false })
  const sampleUsed = connection({
    id: 'sample-used',
    name: 'Sample Orders 1',
    is_sample: true,
    dataset_count: 1,
  })
  const sampleUnused = connection({
    id: 'sample-unused',
    name: 'Sample Orders 2',
    is_sample: true,
    dataset_count: 0,
  })

  it('gives real connections one group and rolls every sample into another', () => {
    const groups = groupConnections([real, sampleUsed, sampleUnused], 'origin')
    expect(groups).toHaveLength(2)
    expect(groups[0]).toMatchObject({ key: 'real', label: 'Your databases', tag: null })
    expect(groups[0].items.map((c) => c.id)).toEqual(['real'])
    expect(groups[1]).toMatchObject({
      key: 'samples',
      label: 'Sample connections',
      tag: 'Auto-provisioned',
    })
    expect(groups[1].items.map((c) => c.id)).toEqual(['sample-used', 'sample-unused'])
  })

  it('counts only the datasetless samples toward the cleanup total', () => {
    const groups = groupConnections([real, sampleUsed, sampleUnused], 'origin')
    const samples = groups.find((g) => g.key === 'samples')
    expect(samples?.cleanupCount).toBe(1)
  })

  it('omits the sample group entirely when there are no samples', () => {
    const groups = groupConnections([real], 'origin')
    expect(groups).toHaveLength(1)
    expect(groups[0].key).toBe('real')
  })

  it('splits by health into needs-attention / untested / healthy, dropping empty groups', () => {
    const groups = groupConnections(
      [
        connection({ id: 'bad', health: 'unreachable' }),
        connection({ id: 'unknown', health: 'untested' }),
        connection({ id: 'good', health: 'ok' }),
      ],
      'health',
    )
    expect(groups.map((g) => g.label)).toEqual(['Needs attention', 'Untested', 'Healthy'])

    const healthyOnly = groupConnections([connection({ id: 'good', health: 'ok' })], 'health')
    expect(healthyOnly.map((g) => g.label)).toEqual(['Healthy'])
  })

  it('groups one bucket per host', () => {
    const groups = groupConnections(
      [
        connection({ id: 'a', host: 'db-1' }),
        connection({ id: 'b', host: 'db-2' }),
        connection({ id: 'c', host: 'db-1' }),
      ],
      'host',
    )
    expect(groups.map((g) => g.label)).toEqual(['db-1', 'db-2'])
    expect(groups[0].items.map((c) => c.id)).toEqual(['a', 'c'])
  })

  it('produces one unlabelled group when grouping is off', () => {
    const groups = groupConnections([real, sampleUsed], 'none')
    expect(groups).toHaveLength(1)
    expect(groups[0].label).toBeNull()
    expect(groups[0].items).toHaveLength(2)
  })

  it('pluralises the meta line correctly at one and at many', () => {
    const groups = groupConnections([connection({ id: 'solo', dataset_count: 1 })], 'none')
    expect(groups[0].meta).toBeNull()

    const originGroups = groupConnections(
      [connection({ id: 'solo', dataset_count: 1 })],
      'origin',
    )
    expect(originGroups[0].meta).toBe('1 connection · 1 dataset')
  })
})

describe('connectionIndex — buildConnectionIndex', () => {
  const all = [
    connection({ id: 'a', name: 'alpha' }),
    connection({ id: 'b', name: 'beta', health: 'unreachable' }),
    connection({ id: 'c', name: 'gamma', is_sample: true }),
  ]

  it('reports a bare total when nothing is hidden and N / total when narrowed', () => {
    expect(
      buildConnectionIndex(all, { query: '', filter: 'all', grouping: 'none', sort: 'name' })
        .countLabel,
    ).toBe('3')

    expect(
      buildConnectionIndex(all, { query: 'alpha', filter: 'all', grouping: 'none', sort: 'name' })
        .countLabel,
    ).toBe('1 / 3')
  })

  it('counts segments against the search-matched set', () => {
    const index = buildConnectionIndex(all, {
      query: 'beta',
      filter: 'all',
      grouping: 'none',
      sort: 'name',
    })
    expect(index.counts).toEqual({ all: 1, attention: 1, unused: 0, samples: 0 })
  })

  it('excludes collapsed groups from the keyboard cursor list', () => {
    const index = buildConnectionIndex(all, {
      query: '',
      filter: 'all',
      grouping: 'origin',
      sort: 'name',
      collapsedGroups: new Set(['samples']),
    })
    expect(index.visible).toHaveLength(3)
    expect(index.cursorable.map((c) => c.id)).toEqual(['a', 'b'])
  })

  it('reports whether the list is narrowed at all', () => {
    const base = { query: '', grouping: 'none', sort: 'name' } as const
    expect(buildConnectionIndex(all, { ...base, filter: 'all' }).isFiltered).toBe(false)
    expect(buildConnectionIndex(all, { ...base, filter: 'samples' }).isFiltered).toBe(true)
    expect(
      buildConnectionIndex(all, { ...base, query: 'alpha', filter: 'all' }).isFiltered,
    ).toBe(true)
  })
})

describe('connectionIndex — formatting', () => {
  it('renders latency in ms below a second and seconds at or above it', () => {
    expect(formatLatency(null)).toBe('—')
    expect(formatLatency(34)).toBe('34 ms')
    expect(formatLatency(999)).toBe('999 ms')
    expect(formatLatency(1000)).toBe('1.0 s')
    expect(formatLatency(1900)).toBe('1.9 s')
  })

  it('renders relative query times across every bucket', () => {
    expect(formatRelativeQuery(null, NOW)).toBe('never')
    expect(formatRelativeQuery(minutesAgo(0), NOW)).toBe('just now')
    expect(formatRelativeQuery(minutesAgo(4), NOW)).toBe('4 min ago')
    expect(formatRelativeQuery(minutesAgo(120), NOW)).toBe('2 hr ago')
    expect(formatRelativeQuery(minutesAgo(1500), NOW)).toBe('yesterday')
    expect(formatRelativeQuery(minutesAgo(4320), NOW)).toBe('3 days ago')
    expect(formatRelativeQuery('not-a-date', NOW)).toBe('never')
  })

  it('summarises the header subtitle with the failing categories named', () => {
    const connections = [
      connection({ id: '1', health: 'unreachable' }),
      connection({ id: '2', health: 'unreachable' }),
      connection({ id: '3', health: 'read_write' }),
      connection({ id: '4', health: 'ok' }),
      connection({ id: '5', health: 'ok' }),
      connection({ id: '6', health: 'ok' }),
      connection({ id: '7', health: 'slow' }),
      connection({ id: '8', health: 'slow' }),
      connection({ id: '9', health: 'untested' }),
      connection({ id: '10', health: 'untested' }),
      connection({ id: '11', health: 'ok' }),
    ]
    expect(subtitleLine(connections)).toBe('2 unreachable · 1 over-privileged · 11 connections')
  })

  it('degrades to an all-clear phrasing when nothing is wrong', () => {
    expect(
      subtitleLine([connection({ id: '1' }), connection({ id: '2' }), connection({ id: '3' })]),
    ).toBe('3 connections · all healthy')
  })

  // Claiming health we never measured is the exact dishonesty this page exists
  // to remove, so "all healthy" must not cover unprobed connections.
  it('never claims all healthy while connections are still unprobed', () => {
    const untested = [
      connection({ id: '1', health: 'untested', latency_ms: null }),
      connection({ id: '2', health: 'untested', latency_ms: null }),
    ]
    expect(subtitleLine(untested)).toBe('2 connections · never tested')

    expect(
      subtitleLine([...untested, connection({ id: '3', health: 'ok' })]),
    ).toBe('3 connections · 2 untested')
  })

  it('handles an empty workspace without inventing a verdict', () => {
    expect(subtitleLine([])).toBe('No connections yet')
  })
})

describe('connectionIndex — health vocabulary', () => {
  it('labels every failure state and returns null for the two healthy ones', () => {
    expect(healthLabel('unreachable')).toBe('Unreachable')
    expect(healthLabel('auth_failed')).toBe('Auth failed')
    expect(healthLabel('read_write')).toBe('Read-write')
    expect(healthLabel('untested')).toBe('Untested')
    expect(healthLabel('ok')).toBeNull()
    expect(healthLabel('slow')).toBeNull()
  })

  it('presents failures as a toned pill and ok/slow as a dot', () => {
    expect(healthPresentation('unreachable')).toEqual({
      kind: 'pill',
      label: 'Unreachable',
      tone: 'failed',
    })
    expect(healthPresentation('auth_failed')).toEqual({
      kind: 'pill',
      label: 'Auth failed',
      tone: 'failed',
    })
    expect(healthPresentation('read_write')).toEqual({
      kind: 'pill',
      label: 'Read-write',
      tone: 'drift',
    })
    expect(healthPresentation('untested')).toEqual({
      kind: 'pill',
      label: 'Untested',
      tone: 'pending',
    })
    expect(healthPresentation('slow')).toEqual({ kind: 'dot', tone: 'warn' })
    expect(healthPresentation('ok')).toEqual({ kind: 'dot', tone: 'ok' })
  })

  it('gives each failure state exactly one remedy, and healthy states none', () => {
    expect(remedyLabel('unreachable')).toBe('Retry now')
    expect(remedyLabel('auth_failed')).toBe('Update password')
    expect(remedyLabel('read_write')).toBe('Copy grant SQL')
    expect(remedyLabel('untested')).toBeNull()
    expect(remedyLabel('slow')).toBeNull()
    expect(remedyLabel('ok')).toBeNull()
  })
})

describe('connectionIndex — attention roll-up', () => {
  it('is null when every connection is healthy', () => {
    expect(attentionSummary([connection(), connection({ id: 'b' })])).toBeNull()
  })

  it('names the connection and its blast radius when exactly one needs attention', () => {
    const summary = attentionSummary([
      connection(),
      connection({
        id: 'broken',
        name: 'Warehouse',
        host: 'db.local',
        database_name: 'orders',
        username: 'ro',
        health: 'unreachable',
        dataset_count: 2,
        dashboard_count: 4,
      }),
    ])
    expect(summary).not.toBeNull()
    expect(summary?.total).toBe(1)
    expect(summary?.headline).toBe("1 connection can't be reached")
    expect(summary?.detail).toBe(
      "Warehouse (ro@db.local:5432/orders) didn't respond to the last health check. 2 datasets and 4 dashboards may be serving stale answers.",
    )
    expect(summary?.single?.id).toBe('broken')
  })

  it('says nothing depends on a lone connection with no datasets or dashboards', () => {
    const summary = attentionSummary([
      connection({ health: 'auth_failed', dataset_count: 0, dashboard_count: 0 }),
    ])
    expect(summary?.detail).toContain('Nothing depends on it yet.')
  })

  it('uses the specific verb when every offender shares the same failure kind', () => {
    const summary = attentionSummary([
      connection({ id: 'a', health: 'unreachable' }),
      connection({ id: 'b', health: 'unreachable' }),
    ])
    expect(summary?.total).toBe(2)
    expect(summary?.headline).toBe("2 connections can't be reached")
    expect(summary?.single).toBeNull()
  })

  it('falls back to a generic headline when failure kinds are mixed', () => {
    const summary = attentionSummary([
      connection({ id: 'a', health: 'unreachable', dataset_count: 0, dashboard_count: 0 }),
      connection({ id: 'b', health: 'read_write', dataset_count: 0, dashboard_count: 0 }),
    ])
    expect(summary?.total).toBe(2)
    expect(summary?.headline).toBe('2 connections need attention')
    expect(summary?.detail).toBe('1 unreachable, 1 over-privileged. Nothing depends on it yet.')
  })

  it('sums downstream damage across every offender when failure kinds are mixed', () => {
    const summary = attentionSummary([
      connection({ id: 'a', health: 'unreachable', dataset_count: 2, dashboard_count: 1 }),
      connection({ id: 'b', health: 'read_write', dataset_count: 1, dashboard_count: 3 }),
    ])
    expect(summary?.detail).toBe(
      '1 unreachable, 1 over-privileged. 3 datasets and 4 dashboards may be serving stale answers.',
    )
  })
})

// The client-side delete blast radius was removed with ux-001 Slice A —
// removal impact is server-derived now, so a list row no longer estimates it.

describe('connectionIndex — misc', () => {
  it('validates persisted grouping values', () => {
    expect(isConnectionGrouping('origin')).toBe(true)
    expect(isConnectionGrouping('host')).toBe(true)
    expect(isConnectionGrouping('bogus')).toBe(false)
    expect(isConnectionGrouping(null)).toBe(false)
  })
})

it('reports missing access as actionable even when the server responded', () => {
  const reader = connection({ health: 'missing_select' })
  expect(needsAttention(reader)).toBe(true)
  expect(healthPresentation(reader.health)).toEqual({
    kind: 'pill',
    label: 'No read access',
    tone: 'failed',
  })
  expect(remedyLabel(reader.health)).toBe('Copy grant SQL')
  expect(subtitleLine([reader])).toContain('1 without read access')
  expect(attentionSummary([reader])?.headline).toBe('1 connection has no readable tables or views')
  expect(attentionSummary([reader, connection({ health: 'unreachable' })])?.detail)
    .toContain('1 without read access')
})
