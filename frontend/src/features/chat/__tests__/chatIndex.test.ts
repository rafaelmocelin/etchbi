import { describe, expect, it } from 'vitest'

import {
  conversationMeta,
  conversationTitle,
  datasetStats,
  deletedCount,
  elapsedLabel,
  formatLocalTime,
  groupConversationsByDate,
  type SidebarConversation,
} from '../chatIndex'

function conversation(overrides: Partial<SidebarConversation> = {}): SidebarConversation {
  return {
    id: 'c1',
    title: 'Monthly order revenue',
    created_at: '2026-06-15T14:00:00Z',
    soft_deleted_at: null,
    ...overrides,
  }
}

describe('conversationTitle', () => {
  it('uses the server-derived title when present', () => {
    expect(conversationTitle(conversation({ title: 'Cancelled share' }))).toBe('Cancelled share')
  })

  it('falls back to a date-derived title when the title is null', () => {
    expect(conversationTitle(conversation({ title: null, created_at: '2026-06-15T14:00:00Z' }))).toBe(
      'Conversation from June 15, 2026',
    )
  })
})

describe('conversationMeta', () => {
  it('shows "Deleted" regardless of bucket once soft-deleted', () => {
    const c = conversation({ soft_deleted_at: '2026-06-16T00:00:00Z' })
    expect(conversationMeta(c, 'Today')).toBe('Deleted')
    expect(conversationMeta(c, 'Earlier')).toBe('Deleted')
  })

  it('shows a time of day for Today rows', () => {
    const createdAt = '2026-06-15T14:41:00Z'
    expect(conversationMeta(conversation({ created_at: createdAt }), 'Today')).toBe(
      formatLocalTime(createdAt),
    )
  })

  it('shows a short date for non-Today rows', () => {
    expect(conversationMeta(conversation({ created_at: '2026-06-09T08:00:00Z' }), 'Earlier')).toBe(
      'Jun 9',
    )
  })
})

describe('groupConversationsByDate', () => {
  const now = new Date('2026-06-15T18:00:00Z')

  it('buckets into Today / Yesterday / Earlier by UTC calendar day', () => {
    const conversations = [
      conversation({ id: 'today', created_at: '2026-06-15T09:00:00Z' }),
      conversation({ id: 'yesterday', created_at: '2026-06-14T23:00:00Z' }),
      conversation({ id: 'earlier', created_at: '2026-06-01T09:00:00Z' }),
    ]

    const groups = groupConversationsByDate(conversations, now, '')

    expect(groups.map((g) => g.label)).toEqual(['Today', 'Yesterday', 'Earlier'])
    expect(groups[0].items.map((c) => c.id)).toEqual(['today'])
    expect(groups[1].items.map((c) => c.id)).toEqual(['yesterday'])
    expect(groups[2].items.map((c) => c.id)).toEqual(['earlier'])
  })

  it('drops empty buckets rather than rendering an empty group', () => {
    const conversations = [conversation({ id: 'earlier', created_at: '2026-06-01T09:00:00Z' })]
    const groups = groupConversationsByDate(conversations, now, '')
    expect(groups).toEqual([{ label: 'Earlier', items: [conversations[0]] }])
  })

  it('filters by a case-insensitive title substring before bucketing', () => {
    const conversations = [
      conversation({ id: 'match', title: 'Revenue by order status' }),
      conversation({ id: 'no-match', title: 'Cancelled and refunded share' }),
    ]

    const groups = groupConversationsByDate(conversations, now, 'REVENUE')

    expect(groups).toHaveLength(1)
    expect(groups[0].items.map((c) => c.id)).toEqual(['match'])
  })

  it('returns no groups when nothing matches the search query', () => {
    const conversations = [conversation({ title: 'Revenue by order status' })]
    expect(groupConversationsByDate(conversations, now, 'nonexistent')).toEqual([])
  })
})

describe('deletedCount', () => {
  it('counts only soft-deleted conversations', () => {
    const conversations = [
      conversation({ id: 'a', soft_deleted_at: null }),
      conversation({ id: 'b', soft_deleted_at: '2026-06-01T00:00:00Z' }),
      conversation({ id: 'c', soft_deleted_at: '2026-06-02T00:00:00Z' }),
    ]
    expect(deletedCount(conversations)).toBe(2)
  })
})

describe('datasetStats', () => {
  it('reads rows and columns from profiling', () => {
    const stats = datasetStats({ row_count: 12500, column_count: 9 }, {})
    expect(stats.rows).toBe('12,500')
    expect(stats.columns).toBe('9')
  })

  it('returns null fields rather than fabricating missing profiling data', () => {
    expect(datasetStats(null, null)).toEqual({ rows: null, columns: null, coverage: null })
    expect(datasetStats({}, {})).toEqual({ rows: null, columns: null, coverage: null })
  })

  it('derives coverage from the canonical timestamp column bounds', () => {
    const profiling = {
      row_count: 5,
      column_count: 9,
      columns: [
        { name: 'id', min_value: '1', max_value: '5' },
        { name: 'created_at', min_value: '2026-04-01T00:00:00Z', max_value: '2026-04-14T00:00:00Z' },
      ],
    }
    const semanticLayer = { table: { canonical_timestamp: 'created_at' } }

    expect(datasetStats(profiling, semanticLayer).coverage).toBe('Apr 1 – Apr 14, 2026')
  })

  it('spans years in the coverage label when the range crosses a year boundary', () => {
    const profiling = {
      columns: [
        { name: 'created_at', min_value: '2025-11-20T00:00:00Z', max_value: '2026-01-05T00:00:00Z' },
      ],
    }
    const semanticLayer = { table: { canonical_timestamp: 'created_at' } }

    expect(datasetStats(profiling, semanticLayer).coverage).toBe('Nov 20, 2025 – Jan 5, 2026')
  })

  it('collapses to a single date when min equals max', () => {
    const profiling = {
      columns: [
        { name: 'created_at', min_value: '2026-04-01T00:00:00Z', max_value: '2026-04-01T00:00:00Z' },
      ],
    }
    const semanticLayer = { table: { canonical_timestamp: 'created_at' } }

    expect(datasetStats(profiling, semanticLayer).coverage).toBe('Apr 1, 2026')
  })

  it('omits coverage when no canonical timestamp is declared', () => {
    const profiling = {
      columns: [{ name: 'created_at', min_value: '2026-04-01T00:00:00Z', max_value: '2026-04-14T00:00:00Z' }],
    }
    expect(datasetStats(profiling, {}).coverage).toBeNull()
    expect(datasetStats(profiling, { table: {} }).coverage).toBeNull()
  })

  it('omits coverage when the profiler has no bounds for the canonical column', () => {
    const profiling = { columns: [{ name: 'created_at' }] }
    const semanticLayer = { table: { canonical_timestamp: 'created_at' } }
    expect(datasetStats(profiling, semanticLayer).coverage).toBeNull()
  })
})

describe('elapsedLabel', () => {
  it('formats milliseconds as seconds with one decimal', () => {
    expect(elapsedLabel(420)).toBe('0.4s')
    expect(elapsedLabel(900)).toBe('0.9s')
    expect(elapsedLabel(1340)).toBe('1.3s')
    expect(elapsedLabel(0)).toBe('0.0s')
  })

  it('clamps negative durations to zero', () => {
    expect(elapsedLabel(-50)).toBe('0.0s')
  })
})
