import { describe, expect, it } from 'vitest'

import type { Dashboard } from '@/features/dashboards/api'
import type { Pin } from '@/features/pins/api'
import {
  STALE_AFTER_MS,
  REFRESH_STALLED_AFTER_MS,
  deriveFreshness,
  dashboardsForPin,
  filterPins,
  formatRelativeAge,
  groupPinsByDashboard,
  groupStatusSummary,
  pinLocationLabel,
  resolveLinkedAnswer,
  sortPins,
  sortKeptAnswerGroups,
  widgetTypeLabel,
} from '@/features/pins/pinLibrary'

const NOW = new Date('2026-06-10T12:00:00Z')

function pin(overrides: Partial<Pin> & { id: string }): Pin {
  const { id, ...rest } = overrides
  return {
    id,
    workspace_id: 'ws-1',
    dataset_id: 'ds-1',
    conversation_id: null,
    turn_id: null,
    title: overrides.title ?? `Pin ${overrides.id}`,
    original_question: overrides.original_question ?? 'A question?',
    sql: 'SELECT 1',
    widget_spec: overrides.widget_spec ?? { widget: 'single_number', version: 1 },
    prose: null,
    widget_catalog_version: 'v1',
    skill_version: 'v1',
    time_reference_mode: 'as_written',
    last_refreshed_at: null,
    last_refresh_started_at: null,
    last_result_rows: null,
    last_refresh_error: null,
    refresh_paused: false,
    soft_deleted_at: null,
    created_at: '2026-06-01T00:00:00Z',
    created_by: null,
    dashboard_count: 0,
    ...rest,
  }
}

function dashboard(
  id: string,
  title: string,
  pinIds: string[],
  soft_deleted_at: string | null = null,
): Dashboard {
  return {
    id,
    workspace_id: 'ws-1',
    dataset_id: 'ds-1',
    title,
    layout: pinIds.map((i) => ({ i, x: 0, y: 0, w: 4, h: 4 })),
    version: 1,
    soft_deleted_at,
    created_at: '2026-06-01T00:00:00Z',
    created_by: null,
  }
}

describe('formatRelativeAge', () => {
  it('buckets by minutes, hours, days, weeks', () => {
    expect(formatRelativeAge('2026-06-10T11:59:40Z', NOW)).toBe('just now')
    expect(formatRelativeAge('2026-06-10T11:40:00Z', NOW)).toBe('20m')
    expect(formatRelativeAge('2026-06-10T10:00:00Z', NOW)).toBe('2h')
    expect(formatRelativeAge('2026-06-04T12:00:00Z', NOW)).toBe('6d')
    expect(formatRelativeAge('2026-05-01T12:00:00Z', NOW)).toBe('5w')
  })

  it('returns empty for missing timestamps', () => {
    expect(formatRelativeAge(null, NOW)).toBe('')
    expect(formatRelativeAge(undefined, NOW)).toBe('')
  })
})

describe('deriveFreshness', () => {
  it('flags a failed refresh above all else', () => {
    const p = pin({
      id: '1',
      last_refresh_error: 'boom',
      last_refreshed_at: '2026-06-10T11:00:00Z',
    })
    expect(deriveFreshness(p, NOW)).toMatchObject({ tier: 'failed', label: 'Failed' })
  })

  it('detects an in-flight refresh from started > refreshed', () => {
    const p = pin({
      id: '1',
      last_refresh_started_at: '2026-06-10T11:59:00Z',
      last_refreshed_at: '2026-06-09T00:00:00Z',
    })
    expect(deriveFreshness(p, NOW).tier).toBe('refreshing')
  })

  it('stops claiming a refresh is running once it has clearly stalled', () => {
    // A refresh is a queued job. With no worker behind the queue nothing ever
    // resolves, and the card sat on "Refreshing…" indefinitely — leaving no way
    // to tell a slow refresh from one that will never run.
    const p = pin({
      id: '1',
      last_refresh_started_at: new Date(
        NOW.getTime() - REFRESH_STALLED_AFTER_MS - 1_000,
      ).toISOString(),
      last_refreshed_at: null,
    })
    expect(deriveFreshness(p, NOW)).toMatchObject({
      tier: 'stalled',
      label: 'Refresh did not finish',
    })
  })

  it('reports an empty result as an answer, not a failure', () => {
    // The query ran and found nothing — correct for a window whose data has
    // aged out. Distinct from `null`, which means it never ran at all.
    const p = pin({
      id: '1',
      last_refreshed_at: '2026-06-10T10:00:00Z',
      last_result_rows: [],
    })
    expect(deriveFreshness(p, NOW)).toMatchObject({
      tier: 'empty',
      label: 'No rows in this window',
    })
  })

  it('treats a never-refreshed pin distinctly', () => {
    expect(deriveFreshness(pin({ id: '1' }), NOW)).toMatchObject({
      tier: 'never',
      label: 'Never refreshed',
    })
  })

  it('is fresh within the staleness window and stale beyond it', () => {
    const fresh = pin({ id: '1', last_refreshed_at: '2026-06-10T10:00:00Z' })
    expect(deriveFreshness(fresh, NOW)).toMatchObject({ tier: 'fresh', label: 'Fresh · 2h' })

    const staleAt = new Date(NOW.getTime() - STALE_AFTER_MS - 60_000).toISOString()
    const stale = pin({ id: '2', last_refreshed_at: staleAt })
    expect(deriveFreshness(stale, NOW).tier).toBe('stale')
    expect(deriveFreshness(stale, NOW).label).toMatch(/^Stale · /)
  })
})

describe('groupPinsByDashboard', () => {
  const a = pin({ id: 'a', last_refreshed_at: '2026-06-10T10:00:00Z' })
  const b = pin({ id: 'b', last_refresh_error: 'boom' })
  const c = pin({ id: 'c' }) // staging
  const pins = [a, b, c]
  const dashboards = [
    dashboard('d1', 'Beta board', ['a']),
    dashboard('d2', 'Alpha board', ['a', 'b']),
    dashboard('d3', 'Deleted board', ['c'], '2026-06-01T00:00:00Z'),
  ]

  it('places unplaced pins in staging (ignoring deleted dashboards)', () => {
    const g = groupPinsByDashboard(pins, dashboards, NOW)
    expect(g.staging.map((p) => p.id)).toEqual(['c'])
  })

  it('emits one group per hosting dashboard, sorted by title', () => {
    const g = groupPinsByDashboard(pins, dashboards, NOW)
    expect(g.groups.map((grp) => grp.dashboardTitle)).toEqual(['Alpha board', 'Beta board'])
    expect(g.dashboardCount).toBe(2)
  })

  it('lets a pin appear in every dashboard that hosts it', () => {
    const g = groupPinsByDashboard(pins, dashboards, NOW)
    const alpha = g.groups.find((grp) => grp.dashboardId === 'd2')!
    expect(alpha.pins.map((p) => p.id).sort()).toEqual(['a', 'b'])
    expect(alpha.failedCount).toBe(1)
  })
})

describe('groupStatusSummary', () => {
  it('prefers needs-attention, then stale, then nothing', () => {
    expect(
      groupStatusSummary({
        dashboardId: 'x',
        dashboardTitle: 'X',
        pins: [],
        staleCount: 2,
        failedCount: 1,
      }),
    ).toBe('1 needs attention')
    expect(
      groupStatusSummary({
        dashboardId: 'x',
        dashboardTitle: 'X',
        pins: [],
        staleCount: 2,
        failedCount: 0,
      }),
    ).toBe('2 stale')
    expect(
      groupStatusSummary({
        dashboardId: 'x',
        dashboardTitle: 'X',
        pins: [],
        staleCount: 0,
        failedCount: 0,
      }),
    ).toBe('')
  })
})

describe('dashboardsForPin / pinLocationLabel', () => {
  const dashboards = [dashboard('d1', 'Sales', ['a']), dashboard('d2', 'Ops', ['a'])]
  it('lists hosting dashboards', () => {
    expect(
      dashboardsForPin(pin({ id: 'a' }), dashboards)
        .map((d) => d.title)
        .sort(),
    ).toEqual(['Ops', 'Sales'])
  })
  it('labels unused / single / multiple', () => {
    expect(pinLocationLabel(pin({ id: 'z' }), dashboards)).toBe('Unused')
    expect(pinLocationLabel(pin({ id: 'a' }), dashboards)).toBe('2 reports')
    expect(pinLocationLabel(pin({ id: 'a' }), [dashboard('d1', 'Sales', ['a'])])).toBe('Sales')
  })
})

describe('filterPins', () => {
  const pins = [
    pin({ id: '1', title: 'Revenue by region', original_question: 'How much did we make?' }),
    pin({ id: '2', title: 'Top products', original_question: 'Which SKUs sell best?' }),
  ]
  it('matches title and question, case-insensitively', () => {
    expect(filterPins(pins, 'revenue').map((p) => p.id)).toEqual(['1'])
    expect(filterPins(pins, 'SKU').map((p) => p.id)).toEqual(['2'])
    expect(filterPins(pins, '   ').map((p) => p.id)).toEqual(['1', '2'])
  })
})

describe('sortPins', () => {
  const older = pin({ id: 'o', title: 'Zeta', created_at: '2026-06-01T00:00:00Z' })
  const newer = pin({ id: 'n', title: 'Alpha', created_at: '2026-06-05T00:00:00Z' })
  const failed = pin({
    id: 'f',
    title: 'Mid',
    created_at: '2026-06-03T00:00:00Z',
    last_refresh_error: 'x',
  })

  it('recent puts newest first', () => {
    expect(sortPins([older, newer], 'recent', NOW).map((p) => p.id)).toEqual(['n', 'o'])
  })
  it('title sorts alphabetically', () => {
    expect(sortPins([older, newer], 'title', NOW).map((p) => p.id)).toEqual(['n', 'o'])
  })
  it('attention floats failed/stale to the top', () => {
    expect(sortPins([older, newer, failed], 'attention', NOW)[0].id).toBe('f')
  })
  it('does not mutate the input', () => {
    const input = [older, newer]
    sortPins(input, 'title', NOW)
    expect(input.map((p) => p.id)).toEqual(['o', 'n'])
  })
})

describe('widgetTypeLabel', () => {
  it('maps widget kinds and appends row counts for tables', () => {
    expect(
      widgetTypeLabel(pin({ id: '1', widget_spec: { widget: 'ranked_breakdown', version: 1 } })),
    ).toBe('Ranked breakdown')
    expect(
      widgetTypeLabel(
        pin({
          id: '2',
          widget_spec: { widget: 'tabular', version: 1 },
          last_result_rows: [{ a: 1 }, { a: 2 }],
        }),
      ),
    ).toBe('Table · 2 rows')
    expect(widgetTypeLabel(pin({ id: '3', widget_spec: {} }))).toBe('Kept Answer')
  })
})


describe('complete saved Answer sorting', () => {
  it('sorts groups by title and prioritizes any failing visual', () => {
    const base = { kind: 'answer' as const, dataset_id: 'ds-1', original_question: '', original_markdown: '', created_at: NOW.toISOString(), archived_at: null }
    const groups = [
      { ...base, id: 'a', title: 'Zulu', items: [] },
      { ...base, id: 'b', title: 'Alpha', items: [{ visual_id: 'v', pin_id: 'p', saved_pin_version_id: 'ver', recipe_version: null, pin: pin({ id: 'p', last_refresh_error: 'Query failed' }) }] },
    ]
    expect(sortKeptAnswerGroups(groups, 'title', NOW).map(g => g.id)).toEqual(['b', 'a'])
    expect(sortKeptAnswerGroups(groups, 'attention', NOW).map(g => g.id)).toEqual(['b', 'a'])
    expect(groups.map(g => g.id)).toEqual(['a', 'b'])
  })
})

describe('resolveLinkedAnswer', () => {
  const child = (visualId: string) => ({
    visual_id: visualId, pin_id: `pin-${visualId}`, saved_pin_version_id: 'ver', recipe_version: null,
    pin: pin({ id: `pin-${visualId}`, title: `Visual ${visualId}`, last_result_version_id: 'ver' }),
  })
  const answer = {
    kind: 'answer' as const, id: 'g', title: 'Answer', dataset_id: 'ds-1', original_question: '',
    original_markdown: '', created_at: NOW.toISOString(), archived_at: null,
    items: [child('a'), child('b')],
  }

  it('opens the whole Answer, or the one visual a link names', () => {
    expect(resolveLinkedAnswer(answer, 'ds-1', null)).toEqual({ kind: 'answer', answer })
    const target = resolveLinkedAnswer(answer, 'ds-1', 'b')
    expect(target.kind).toBe('visual')
    expect(target.kind === 'visual' && target.pin.id).toBe('pin-b')
  })

  it('opens nothing for another Dataset, an archived or deleted Answer, or an unknown visual', () => {
    const unavailable = { kind: 'unavailable' as const, message: 'Could not open this saved Answer.' }
    expect(resolveLinkedAnswer(answer, 'ds-2', null)).toEqual(unavailable)
    expect(resolveLinkedAnswer({ ...answer, archived_at: NOW.toISOString() }, 'ds-1', 'a')).toEqual(unavailable)
    expect(resolveLinkedAnswer({ ...answer, soft_deleted_at: NOW.toISOString() }, 'ds-1', null)).toEqual(unavailable)
    expect(resolveLinkedAnswer(answer, 'ds-1', 'zzz')).toEqual({ kind: 'unavailable', message: 'Could not open this saved visual.' })
  })
})
