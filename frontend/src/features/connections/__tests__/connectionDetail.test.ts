import { describe, expect, it } from 'vitest'

import type {
  ConnectionBlastRadiusCounts,
  ConnectionDatasetSummary,
  ConnectionDetail,
  ConnectionSummary,
  ProbeHistory,
} from '@/features/connections/api'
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
} from '@/features/connections/connectionDetail'

const NOW = Date.parse('2026-07-31T17:34:00.000Z')

function minutesAgo(minutes: number): string {
  return new Date(NOW - minutes * 60_000).toISOString()
}

function connection(overrides: Partial<ConnectionSummary> = {}): ConnectionSummary {
  return {
    id: 'conn-1',
    workspace_id: 'ws-1',
    name: 'warehouse',
    host: 'warehouse.internal',
    port: 5432,
    database_name: 'analytics',
    username: 'etchbi_ro',
    is_sample: false,
    dataset_count: 6,
    dashboard_count: 5,
    last_query_at: minutesAgo(2),
    health: 'ok',
    latency_ms: 46,
    checked_at: minutesAgo(1),
    server_version: '16.2',
    error_detail: null,
    ...overrides,
  }
}

function blastRadiusCounts(
  overrides: Partial<ConnectionBlastRadiusCounts> = {},
): ConnectionBlastRadiusCounts {
  return {
    dataset_count: 6,
    dashboard_count: 5,
    pin_count: 13,
    failed_pin_refresh_count: 3,
    ...overrides,
  }
}

function probeHistory(overrides: Partial<ProbeHistory> = {}): ProbeHistory {
  return {
    window_hours: 24,
    buckets: [
      { start: minutesAgo(200), ok_count: 10, failed_count: 0 },
      { start: minutesAgo(100), ok_count: 0, failed_count: 43 },
    ],
    last_success_at: minutesAgo(212),
    failing_since: minutesAgo(212),
    consecutive_failures: 43,
    p50_latency_ms: 41,
    total_probes: 53,
    ...overrides,
  }
}

function detail(overrides: Partial<ConnectionDetail> = {}): ConnectionDetail {
  return {
    connection: connection(),
    datasets: [],
    probes: probeHistory(),
    activity: [],
    blast_radius: blastRadiusCounts(),
    credentials_updated_at: minutesAgo(60 * 24 * 30),
    relation_count: 142,
    ...overrides,
  }
}

function dataset(overrides: Partial<ConnectionDatasetSummary> = {}): ConnectionDatasetSummary {
  return {
    id: 'ds-1',
    schema_name: 'public',
    table_name: 'orders',
    kind: 'table',
    admin_only: false,
    has_semantic_layer: true,
    described_column_count: 12,
    row_estimate: 2_400_000,
    last_refreshed_at: minutesAgo(42),
    drift_column_count: 0,
    drift_detected_at: null,
    dashboard_count: 3,
    pin_count: 5,
    failed_pin_count: 0,
    can_chat: true,
    ...overrides,
  }
}

// ── verdict ──────────────────────────────────────────────────────────────

describe('connectionDetail — verdict, healthy', () => {
  it('is a quiet static line with no actions and no risk-framed blast', () => {
    const v = buildVerdict(detail({ connection: connection({ health: 'ok' }) }), { now: NOW })
    expect(v.tone).toBe('healthy')
    expect(v.title).toBe('Reachable · read-only role confirmed')
    expect(v.actions).toEqual([])
    expect(v.driverError).toBeNull()
    expect(v.note).toBeNull()
  })

  it('states facts, not risk, in the blast row', () => {
    const v = buildVerdict(
      detail({ connection: connection({ health: 'ok', latency_ms: 46, server_version: '16.2' }) }),
      { now: NOW },
    )
    expect(v.blast).toEqual(['46 ms round trip', 'PostgreSQL 16.2', '6 datasets', '5 dashboards'])
  })

  it('renders "checked N ago" from checked_at', () => {
    const v = buildVerdict(detail({ connection: connection({ checked_at: minutesAgo(2) }) }), {
      now: NOW,
    })
    expect(v.sinceLine).toBe('checked 2 min ago')
  })

  it('does not claim a check happened when checked_at is missing', () => {
    const v = buildVerdict(detail({ connection: connection({ checked_at: null }) }), { now: NOW })
    expect(v.sinceLine).toBe('not checked yet')
  })

  it('slow is still the healthy tone — latency is a fact, not a failure', () => {
    const v = buildVerdict(detail({ connection: connection({ health: 'slow' }) }), { now: NOW })
    expect(v.tone).toBe('healthy')
  })
})

describe('connectionDetail — verdict, recovery', () => {
  it('only shows the recovery note when justRecovered is explicitly passed', () => {
    const d = detail({
      connection: connection({ health: 'ok' }),
      probes: probeHistory({
        buckets: [{ start: minutesAgo(60), ok_count: 5, failed_count: 43 }],
      }),
    })
    const plain = buildVerdict(d, { now: NOW })
    expect(plain.note).toBeNull()

    const recovered = buildVerdict(d, { now: NOW, justRecovered: true })
    expect(recovered.note).toBe(
      'Recovered after 43 failed probes. Stale datasets refresh on their next scheduled run — or force it from the list below.',
    )
  })

  it('drops the failure count clause when there is nothing to count', () => {
    const d = detail({
      connection: connection({ health: 'ok' }),
      probes: probeHistory({ buckets: [] }),
    })
    const recovered = buildVerdict(d, { now: NOW, justRecovered: true })
    expect(recovered.note).toBe(
      'Recovered. Stale datasets refresh on their next scheduled run — or force it from the list below.',
    )
  })
})

describe('connectionDetail — verdict, failed', () => {
  it('titles from failing_since and reports duration + failure count', () => {
    const v = buildVerdict(
      detail({
        connection: connection({ health: 'unreachable', error_detail: 'connect ETIMEDOUT' }),
        probes: probeHistory({
          failing_since: new Date(NOW - (3 * 60 + 32) * 60_000).toISOString(),
          consecutive_failures: 43,
        }),
      }),
      { now: NOW },
    )
    expect(v.tone).toBe('failed')
    expect(v.title).toMatch(/^Unreachable since \d{2}:\d{2}$/)
    expect(v.sinceLine).toBe('3 h 32 m · 43 failed probes')
    expect(v.driverError).toBe('connect ETIMEDOUT')
  })

  it('renders the outage clock in the viewer timezone, not UTC', () => {
    // The suite pins TZ=America/Sao_Paulo (UTC-3), so 17:02Z is 14:02 to the
    // reader. Rendering UTC here would misdate the incident by three hours
    // against the reader's own clock and their own logs — the exact
    // misdiagnosis this page exists to prevent, so it is pinned by a test.
    const failingSince = '2026-07-31T17:02:00.000Z'
    const v = buildVerdict(
      detail({
        connection: connection({ health: 'unreachable' }),
        probes: probeHistory({ failing_since: failingSince }),
      }),
      { now: Date.parse('2026-07-31T20:34:00.000Z') },
    )
    expect(v.title).toBe('Unreachable since 14:02')
  })

  it('uses "Auth failed" wording for auth_failed', () => {
    const v = buildVerdict(
      detail({ connection: connection({ health: 'auth_failed' }) }),
      { now: NOW },
    )
    expect(v.title).toMatch(/^Auth failed since/)
  })

  it('falls back to checked_at for the title (and duration) when there is no probe history', () => {
    const v = buildVerdict(
      detail({
        connection: connection({ health: 'unreachable', checked_at: minutesAgo(5) }),
        probes: probeHistory({ failing_since: null, buckets: [], consecutive_failures: 0 }),
      }),
      { now: NOW },
    )
    expect(v.title).toMatch(/^Unreachable since \d{2}:\d{2}$/)
    // duration is still derivable from checked_at even with no probe-failure
    // count on file — it's honest, just less specific than failing_since.
    expect(v.sinceLine).toBe('5 m')
  })

  it('says so without inventing a time when there is nothing at all', () => {
    const v = buildVerdict(
      detail({
        connection: connection({ health: 'unreachable', checked_at: null }),
        probes: probeHistory({ failing_since: null, buckets: [], consecutive_failures: 0 }),
      }),
      { now: NOW },
    )
    expect(v.title).toBe('Unreachable')
    expect(v.sinceLine).toBe('no probe history yet')
  })

  it('leaves driverError null rather than fabricating one', () => {
    const v = buildVerdict(
      detail({ connection: connection({ health: 'unreachable', error_detail: null }) }),
      { now: NOW },
    )
    expect(v.driverError).toBeNull()
  })

  it('offers the error-matched remedies, primary first', () => {
    const unreachable = buildVerdict(detail({ connection: connection({ health: 'unreachable' }) }), {
      now: NOW,
    })
    expect(unreachable.actions.map((a) => a.id)).toEqual(['retry', 'update-credentials', 'copy-error'])
    expect(unreachable.actions[0].tone).toBe('primary')

    const authFailed = buildVerdict(detail({ connection: connection({ health: 'auth_failed' }) }), {
      now: NOW,
    })
    expect(authFailed.actions.map((a) => a.id)).toEqual([
      'update-credentials',
      'retry',
      'copy-error',
    ])
    expect(authFailed.actions[0].tone).toBe('primary')
  })

  it('reports the three blast-radius counts as risk phrases', () => {
    const v = buildVerdict(
      detail({
        connection: connection({ health: 'unreachable' }),
        blast_radius: blastRadiusCounts({
          dataset_count: 6,
          dashboard_count: 5,
          failed_pin_refresh_count: 3,
        }),
      }),
      { now: NOW },
    )
    expect(v.blast).toEqual([
      '6 datasets stale',
      '5 dashboards serving old numbers',
      '3 pin refreshes failed',
    ])
  })

  it('says "not auth" only when credentials genuinely predate the last success', () => {
    const lastSuccess = minutesAgo(200)
    const v = buildVerdict(
      detail({
        connection: connection({ health: 'unreachable' }),
        probes: probeHistory({ last_success_at: lastSuccess, p50_latency_ms: 41 }),
        credentials_updated_at: minutesAgo(60 * 24 * 30), // 30 days before, well before last success
      }),
      { now: NOW },
    )
    expect(v.note).toContain('not auth')
    expect(v.note).toContain('Credentials unchanged since')
  })

  it('says the opposite when credentials were rotated after the last success', () => {
    const lastSuccess = minutesAgo(200)
    const v = buildVerdict(
      detail({
        connection: connection({ health: 'unreachable' }),
        probes: probeHistory({ last_success_at: lastSuccess, p50_latency_ms: 41 }),
        credentials_updated_at: minutesAgo(50), // after last success, before now
      }),
      { now: NOW },
    )
    expect(v.note).toContain('rotated')
    expect(v.note).not.toContain('not auth')
  })

  it('omits the credentials clause entirely when rotation time is unknown', () => {
    const v = buildVerdict(
      detail({
        connection: connection({ health: 'unreachable' }),
        probes: probeHistory({ last_success_at: minutesAgo(200), p50_latency_ms: 41 }),
        credentials_updated_at: null,
      }),
      { now: NOW },
    )
    expect(v.note).not.toBeNull()
    expect(v.note).not.toContain('Credentials')
    expect(v.note).not.toContain('rotated')
  })

  it('omits the whole note when there is no last-success data either', () => {
    const v = buildVerdict(
      detail({
        connection: connection({ health: 'unreachable' }),
        probes: probeHistory({ last_success_at: null }),
        credentials_updated_at: null,
      }),
      { now: NOW },
    )
    expect(v.note).toBeNull()
  })
})

describe('connectionDetail — verdict, over-privileged (warn)', () => {
  it('is a warn, not a failure — the design is explicit this is a fix', () => {
    const v = buildVerdict(
      detail({ connection: connection({ health: 'read_write' }), relation_count: 41 }),
      { now: NOW },
    )
    expect(v.tone).toBe('warn')
    expect(v.title).toBe('Role can write to 41 tables')
    expect(v.blast).toEqual([])
  })

  it('does not fabricate a table count when none is known', () => {
    const v = buildVerdict(
      detail({ connection: connection({ health: 'read_write' }), relation_count: null }),
      { now: NOW },
    )
    expect(v.title).toBe('Role has write access')
  })

  it('leads with Copy grant SQL as the primary action', () => {
    const v = buildVerdict(detail({ connection: connection({ health: 'read_write' }) }), {
      now: NOW,
    })
    // No "accept the risk": there is no field to persist that decision, so
    // the button would forget on reload and re-raise the warning.
    expect(v.actions.map((a) => a.id)).toEqual(['copy-grant-sql', 'retest'])
    expect(v.actions[0].tone).toBe('primary')
  })
})

describe('connectionDetail — verdict, untested', () => {
  it('offers a test action and claims nothing about history', () => {
    const v = buildVerdict(detail({ connection: connection({ health: 'untested' }) }), { now: NOW })
    expect(v.tone).toBe('untested')
    expect(v.blast).toEqual([])
    expect(v.actions.map((a) => a.id)).toEqual(['test-now'])
  })
})

// ── sparkline ────────────────────────────────────────────────────────────

describe('connectionDetail — sparkline', () => {
  it('renders an honest empty state for no history, not a fake flat line', () => {
    const s = buildSparkline(probeHistory({ buckets: [] }))
    expect(s.hasHistory).toBe(false)
    expect(s.bars).toEqual([])
    expect(s.axisStart).toBeNull()
    expect(s.axisEnd).toBeNull()
  })

  it('marks any bucket with a failure as failed, even if some probes succeeded', () => {
    const s = buildSparkline(
      probeHistory({
        buckets: [{ start: minutesAgo(10), ok_count: 3, failed_count: 1 }],
      }),
    )
    expect(s.bars[0].tone).toBe('failed')
    expect(s.hasHistory).toBe(true)
  })

  it('marks an all-success bucket ok and a probe-less bucket empty', () => {
    const s = buildSparkline(
      probeHistory({
        buckets: [
          { start: minutesAgo(20), ok_count: 4, failed_count: 0 },
          { start: minutesAgo(10), ok_count: 0, failed_count: 0 },
        ],
      }),
    )
    expect(s.bars[0].tone).toBe('ok')
    expect(s.bars[1].tone).toBe('empty')
    expect(s.bars[1].heightRatio).toBe(0)
  })
})

// ── facts strip ──────────────────────────────────────────────────────────

describe('connectionDetail — facts', () => {
  it('produces exactly the five cells, in order', () => {
    const facts = buildFacts(detail(), { now: NOW })
    expect(facts.map((f) => f.label)).toEqual(['Health', 'Role', 'Server', 'Used by', 'Last query'])
  })

  it('shows Server as unknown (dim) with a "last seen" sub only when a version was recorded', () => {
    const withVersion = buildFacts(
      detail({ connection: connection({ health: 'unreachable', server_version: '16.2' }) }),
      { now: NOW },
    )
    const serverWithVersion = withVersion.find((f) => f.label === 'Server')!
    expect(serverWithVersion.value).toBe('unknown')
    expect(serverWithVersion.sub).toBe('last seen 16.2')
    expect(serverWithVersion.tone).toBe('dim')

    const withoutVersion = buildFacts(
      detail({ connection: connection({ health: 'unreachable', server_version: null }) }),
      { now: NOW },
    )
    const serverWithoutVersion = withoutVersion.find((f) => f.label === 'Server')!
    expect(serverWithoutVersion.value).toBe('unknown')
    expect(serverWithoutVersion.sub).toBe('')
  })

  it('renders a dimmed em-dash for a healthy connection with no recorded server version', () => {
    const facts = buildFacts(
      detail({ connection: connection({ health: 'ok', server_version: null }) }),
      { now: NOW },
    )
    const server = facts.find((f) => f.label === 'Server')!
    expect(server.value).toBe('—')
    expect(server.tone).toBe('dim')
  })

  it('shows latency as the Health value when healthy', () => {
    const facts = buildFacts(detail({ connection: connection({ health: 'ok', latency_ms: 46 }) }), {
      now: NOW,
    })
    expect(facts.find((f) => f.label === 'Health')!.value).toBe('46 ms')
  })
})

// ── dataset status + routing ─────────────────────────────────────────────

describe('connectionDetail — dataset status precedence', () => {
  it('drift outranks blocked — the connection outage does not explain drift', () => {
    const status = datasetStatus(dataset({ drift_column_count: 2 }), { connectionDown: true })
    expect(status.kind).toBe('drift')
    expect(status.label).toBe('Drift · 2 cols')
  })

  it('no semantic layer outranks blocked too', () => {
    const status = datasetStatus(dataset({ has_semantic_layer: false }), { connectionDown: true })
    expect(status.kind).toBe('no-semantic-layer')
  })

  it('no semantic layer outranks drift as well (thin wins first)', () => {
    const status = datasetStatus(
      dataset({ has_semantic_layer: false, drift_column_count: 2 }),
      { connectionDown: false },
    )
    expect(status.kind).toBe('no-semantic-layer')
  })

  it('falls through to blocked only once drift and semantic layer are ruled out', () => {
    const status = datasetStatus(dataset({ drift_column_count: 0, has_semantic_layer: true }), {
      connectionDown: true,
    })
    expect(status.kind).toBe('blocked')
    expect(status.tone).toBe('blocked')
  })

  it('is stale right after recovery, fresh otherwise', () => {
    const stale = datasetStatus(dataset(), { connectionDown: false, justRecovered: true })
    expect(stale.kind).toBe('stale')

    const fresh = datasetStatus(dataset(), { connectionDown: false })
    expect(fresh.kind).toBe('fresh')
  })
})

describe('connectionDetail — dataset routing', () => {
  it('refuses to navigate a blocked row', () => {
    const status = datasetStatus(dataset(), { connectionDown: true })
    expect(datasetRoute(dataset(), status)).toBeNull()
  })

  it('routes drift and no-semantic-layer to the semantic tab with distinct copy', () => {
    const driftStatus = datasetStatus(dataset({ drift_column_count: 2 }), { connectionDown: false })
    const driftRoute = datasetRoute(dataset({ drift_column_count: 2 }), driftStatus)
    expect(driftRoute).toEqual({
      path: '/datasets/ds-1/settings',
      hash: 'semantic',
      tabLabel: 'Semantic layer',
      detail: 'drift review · 2 columns waiting',
    })

    const thinStatus = datasetStatus(dataset({ has_semantic_layer: false }), {
      connectionDown: false,
    })
    const thinRoute = datasetRoute(dataset({ has_semantic_layer: false }), thinStatus)
    expect(thinRoute?.hash).toBe('semantic')
    expect(thinRoute?.detail).toBe('narrative — nothing described yet')
  })

  it('routes a healthy dataset to the schema tab', () => {
    const status = datasetStatus(dataset(), { connectionDown: false })
    const route = datasetRoute(dataset(), status)
    expect(route?.hash).toBe('schema')
    expect(route?.path).toBe('/datasets/ds-1/settings')
  })

  it('always exposes a chat route, with a warning only when the connection is down', () => {
    const up = datasetChatRoute(dataset(), { connectionDown: false })
    expect(up.path).toBe('/datasets/ds-1/conversations')
    expect(up.warning).toBeNull()

    const down = datasetChatRoute(dataset(), { connectionDown: true })
    expect(down.warning).not.toBeNull()
  })

  it('derives encoded dataset paths through the route manifest', () => {
    const encodedDataset = dataset({ id: 'ds/a' })

    expect(datasetRoute(encodedDataset, datasetStatus(encodedDataset, { connectionDown: false }))?.path).toBe(
      '/datasets/ds%2Fa/settings',
    )
    expect(datasetChatRoute(encodedDataset, { connectionDown: false }).path).toBe(
      '/datasets/ds%2Fa/conversations',
    )
  })
})

describe('connectionDetail — dataset formatting', () => {
  it('formats described columns, or says not described', () => {
    expect(describedColumnsLabel(dataset({ described_column_count: 12 }))).toBe('12 cols described')
    expect(describedColumnsLabel(dataset({ described_column_count: 0 }))).toBe('not described')
    expect(
      describedColumnsLabel(dataset({ has_semantic_layer: false, described_column_count: 0 })),
    ).toBe('not described')
  })

  it('formats last refresh relative to now, and "never" when unset', () => {
    expect(formatLastRefresh(minutesAgo(42), NOW)).toBe('42 min ago')
    expect(formatLastRefresh(null, NOW)).toBe('never')
  })
})

// ── relations index ──────────────────────────────────────────────────────

describe('connectionDetail — relation index', () => {
  const orders = { schema_name: 'public', relation_name: 'orders', kind: 'table', row_estimate: 2_412_880 }
  const shipments = {
    schema_name: 'public',
    relation_name: 'shipments',
    kind: 'table',
    row_estimate: 1_988_430,
  }
  const auditLog = {
    schema_name: 'public',
    relation_name: 'audit_log_2019_q3',
    kind: 'table',
    row_estimate: 0,
  }
  const dailyRevenue = {
    schema_name: 'gold',
    relation_name: 'daily_revenue',
    kind: 'matview',
    row_estimate: 1412,
  }

  const datasets = [dataset({ id: 'ds-orders', schema_name: 'public', table_name: 'orders' })]

  it('marks a relation configured only when it matches a dataset by schema + table', () => {
    const result = buildRelationIndex([orders, shipments], datasets, {
      query: '',
      filter: 'all',
      expandedKey: null,
    })
    const row = result.groups[0].rows.find((r) => r.relationName === 'orders')!
    expect(row.configured).toBe(true)
    expect(row.datasetId).toBe('ds-orders')

    const unconfigured = result.groups[0].rows.find((r) => r.relationName === 'shipments')!
    expect(unconfigured.configured).toBe(false)
    expect(unconfigured.datasetId).toBeNull()
  })

  it('renders row_estimate 0 as "not analyzed", dimmed, never a bare 0', () => {
    const result = buildRelationIndex([auditLog], [], { query: '', filter: 'all', expandedKey: null })
    const row = result.groups[0].rows[0]
    expect(row.rowEstimateLabel).toBe('not analyzed')
    expect(row.rowEstimateDim).toBe(true)
  })

  it('formats a real row_estimate as a compact number', () => {
    const result = buildRelationIndex([orders], [], { query: '', filter: 'all', expandedKey: null })
    expect(result.groups[0].rows[0].rowEstimateLabel).toBe('2.4 M')
  })

  it('groups by schema and preserves a single-relation schema group', () => {
    const result = buildRelationIndex([orders, dailyRevenue], datasets, {
      query: '',
      filter: 'all',
      expandedKey: null,
    })
    const goldGroup = result.groups.find((g) => g.schemaName === 'gold')!
    expect(goldGroup.rows).toHaveLength(1)
    expect(goldGroup.rows[0].relationName).toBe('daily_revenue')
    // and it's configured even though it's alone in its schema
    const configuredDataset = dataset({
      id: 'ds-gold',
      schema_name: 'gold',
      table_name: 'daily_revenue',
    })
    const withMatch = buildRelationIndex([orders, dailyRevenue], [...datasets, configuredDataset], {
      query: '',
      filter: 'all',
      expandedKey: null,
    })
    const goldRow = withMatch.groups.find((g) => g.schemaName === 'gold')!.rows[0]
    expect(goldRow.configured).toBe(true)
    expect(goldRow.datasetId).toBe('ds-gold')
  })

  it('filters to configured / not configured / all', () => {
    const relations = [orders, shipments]
    const notConfigured = buildRelationIndex(relations, datasets, {
      query: '',
      filter: 'notcfg',
      expandedKey: null,
    })
    expect(notConfigured.groups[0].rows.map((r) => r.relationName)).toEqual(['shipments'])

    const configured = buildRelationIndex(relations, datasets, {
      query: '',
      filter: 'cfg',
      expandedKey: null,
    })
    expect(configured.groups[0].rows.map((r) => r.relationName)).toEqual(['orders'])
  })

  it('reports filter counts against the search-matched set', () => {
    const result = buildRelationIndex([orders, shipments, auditLog], datasets, {
      query: 'orders',
      filter: 'all',
      expandedKey: null,
    })
    expect(result.counts).toEqual({ all: 1, cfg: 1, notcfg: 0 })
  })

  it('searches over schema.relation and highlights the match', () => {
    const result = buildRelationIndex([orders, dailyRevenue], [], {
      query: 'gold',
      filter: 'all',
      expandedKey: null,
    })
    expect(result.groups).toHaveLength(1)
    expect(result.groups[0].schemaName).toBe('gold')
    const row = result.groups[0].rows[0]
    expect(row.nameSegments.some((s) => s.match)).toBe(true)
  })

  it('returns an empty-state model carrying the query back when nothing matches', () => {
    const result = buildRelationIndex([orders], [], {
      query: 'nonexistent_relation',
      filter: 'all',
      expandedKey: null,
    })
    expect(result.groups).toEqual([])
    expect(result.empty).toEqual({ query: 'nonexistent_relation' })
  })

  it('marks exactly the expanded key as expanded', () => {
    const result = buildRelationIndex([orders, shipments], [], {
      query: '',
      filter: 'all',
      expandedKey: 'public.shipments',
    })
    const expandedRow = result.groups[0].rows.find((r) => r.relationName === 'shipments')!
    const collapsedRow = result.groups[0].rows.find((r) => r.relationName === 'orders')!
    expect(expandedRow.expanded).toBe(true)
    expect(collapsedRow.expanded).toBe(false)
  })
})

// Removal blast radius is no longer derived client-side, so there is nothing
// to test here. The removed helper asserted that dashboards and pins "stop
// refreshing" and that conversations "keep their answers" — both false, since
// deleting a Connection cascades through Datasets and destroys all three. The
// contract now lives on the server and is covered by
// backend/api/tests/test_connections_api.py plus the dialog's own tests in
// ConnectionsPage.test.tsx / ConnectionDetailPage.test.tsx.

// ── keyboard map ─────────────────────────────────────────────────────────

describe('connectionDetail — keyboard map', () => {
  it('exposes the design vocabulary as data', () => {
    const labels = CONNECTION_DETAIL_KEYBOARD_MAP.map((k) => k.label)
    expect(labels).toContain('Test connection')
    expect(labels).toContain('Remove — always through the blast-radius confirmation')
    expect(CONNECTION_DETAIL_KEYBOARD_MAP.find((k) => k.keys.includes('/'))).toBeDefined()
  })
})

// ── no datasets at all ───────────────────────────────────────────────────

describe('connectionDetail — no datasets on the connection', () => {
  it('produces a well-formed facts strip and verdict even with zero everything', () => {
    const d = detail({
      connection: connection({ dataset_count: 0, dashboard_count: 0 }),
      blast_radius: blastRadiusCounts({ dataset_count: 0, dashboard_count: 0, pin_count: 0, failed_pin_refresh_count: 0 }),
      datasets: [],
    })
    const facts = buildFacts(d, { now: NOW })
    expect(facts.find((f) => f.label === 'Used by')!.value).toBe('0 datasets · 0 dashboards')
    const v = buildVerdict(d, { now: NOW })
    expect(v.blast).toContain('0 datasets')
  })
})

// ── UX-006 Slice C item 3: management actions vs read-only detail ─────────

describe('filterVerdictActions', () => {
  it('a role holding manage_connections keeps every action a verdict offers', () => {
    const d = detail({ connection: connection({ health: 'unreachable', error_detail: 'boom' }) })
    const v = buildVerdict(d, { now: NOW })
    expect(filterVerdictActions(v.actions, () => true)).toEqual(v.actions)
  })

  it('a view_connections-only role drops every management action, keeping only the clipboard-only one', () => {
    const d = detail({ connection: connection({ health: 'unreachable', error_detail: 'boom' }) })
    const v = buildVerdict(d, { now: NOW })
    // unreachable's actions are retry, update-credentials, copy-error — the
    // first two need MANAGE_CONNECTIONS on the backend, the third is a
    // clipboard read of data already on the page.
    const filtered = filterVerdictActions(v.actions, (capability) => capability !== 'manage_connections')
    expect(filtered.map((a) => a.id)).toEqual(['copy-error'])
  })

  it('drops copy-grant-sql for the read_write warning without manage_connections', () => {
    const d = detail({ connection: connection({ health: 'read_write' }) })
    const v = buildVerdict(d, { now: NOW })
    expect(v.actions.map((a) => a.id)).toContain('copy-grant-sql')
    expect(filterVerdictActions(v.actions, () => false)).toEqual([])
  })

  it('a healthy connection has no actions to filter either way', () => {
    const d = detail({ connection: connection({ health: 'ok' }) })
    const v = buildVerdict(d, { now: NOW })
    expect(filterVerdictActions(v.actions, () => false)).toEqual([])
  })
})

it.each(['postgresql', 'starrocks'] as const)('gives the %s reader a grant and retest path', (engine) => {
  const view = detail({ connection: connection({ engine, health: 'missing_select' }) })
  const verdict = buildVerdict(view, { now: NOW })
  expect(verdict.tone).toBe('warn')
  expect(verdict.title).toBe('No readable tables or views')
  expect(verdict.note).toContain(engine === 'starrocks' ? 'StarRocks' : 'schema USAGE')
  expect(verdict.actions.map(({ id }) => id)).toEqual(['copy-grant-sql', 'retest'])
  expect(buildFacts(view, { now: NOW }).find(({ label }) => label === 'Health')?.value)
    .toBe('No read access')
})
