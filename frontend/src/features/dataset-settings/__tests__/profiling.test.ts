import { describe, it, expect } from 'vitest'

import {
  columnKind,
  computeCompleteness,
  formatNDistinct,
  formatNullPct,
  formatRelativeTime,
  lookupProfilingColumn,
} from '@/features/dataset-settings/lib/profiling'
import type { ProfilingColumn, ProfilingData } from '@/features/dataset-settings/api'

// ---------------------------------------------------------------------------
// formatNDistinct
// ---------------------------------------------------------------------------

describe('formatNDistinct', () => {
  it('renders a positive integer as distinct count', () => {
    expect(formatNDistinct(1234)).toBe('~1,234 distinct')
  })

  it('renders a negative fraction as percent distinct (sign-flipped)', () => {
    expect(formatNDistinct(-0.92)).toBe('~92% distinct')
  })

  it('returns em-dash for zero', () => {
    expect(formatNDistinct(0)).toBe('—')
  })

  it('returns em-dash for non-finite values', () => {
    expect(formatNDistinct(NaN)).toBe('—')
    expect(formatNDistinct(Infinity)).toBe('—')
    expect(formatNDistinct(-Infinity)).toBe('—')
  })
})

// ---------------------------------------------------------------------------
// formatNullPct
// ---------------------------------------------------------------------------

describe('formatNullPct', () => {
  it('returns "0% null" for zero', () => {
    expect(formatNullPct(0)).toBe('0% null')
  })

  it('returns "<1% null" for very small fractions', () => {
    expect(formatNullPct(0.005)).toBe('<1% null')
  })

  it('rounds to the nearest whole percent', () => {
    expect(formatNullPct(0.05)).toBe('5% null')
    expect(formatNullPct(0.333)).toBe('33% null')
  })

  it('returns "0% null" for NaN', () => {
    expect(formatNullPct(NaN)).toBe('0% null')
  })
})

// ---------------------------------------------------------------------------
// formatRelativeTime
// ---------------------------------------------------------------------------

describe('formatRelativeTime', () => {
  const now = new Date('2026-05-27T12:00:00Z')

  it('returns "just now" for timestamps under 1 minute ago', () => {
    const iso = new Date(now.getTime() - 29_000).toISOString()
    expect(formatRelativeTime(iso, now)).toBe('just now')
  })

  it('returns minutes ago', () => {
    const iso = new Date(now.getTime() - 15 * 60_000).toISOString()
    expect(formatRelativeTime(iso, now)).toBe('15 min ago')
  })

  it('returns hours ago', () => {
    const iso = new Date(now.getTime() - 3 * 60 * 60_000).toISOString()
    expect(formatRelativeTime(iso, now)).toBe('3 hr ago')
  })

  it('returns days ago', () => {
    const iso = new Date(now.getTime() - 5 * 24 * 60 * 60_000).toISOString()
    expect(formatRelativeTime(iso, now)).toBe('5 days ago')
  })

  it('returns singular "day" for exactly 1 day', () => {
    const iso = new Date(now.getTime() - 1 * 24 * 60 * 60_000).toISOString()
    expect(formatRelativeTime(iso, now)).toBe('1 day ago')
  })

  it('falls back to toLocaleDateString for timestamps older than 30 days', () => {
    const ancient = new Date('2025-01-01T00:00:00Z')
    const result = formatRelativeTime(ancient.toISOString(), now)
    expect(result).toBe(ancient.toLocaleDateString())
  })

  it('returns empty string for invalid ISO strings', () => {
    expect(formatRelativeTime('not-a-date', now)).toBe('')
  })
})

// ---------------------------------------------------------------------------
// columnKind
// ---------------------------------------------------------------------------

describe('columnKind', () => {
  it('buckets numeric pg types as "num"', () => {
    expect(columnKind('bigint')).toBe('num')
    expect(columnKind('numeric')).toBe('num')
    expect(columnKind('double precision')).toBe('num')
    expect(columnKind('money')).toBe('num')
  })

  it('buckets date/time pg types as "date"', () => {
    expect(columnKind('date')).toBe('date')
    expect(columnKind('timestamp with time zone')).toBe('date')
    expect(columnKind('time without time zone')).toBe('date')
  })

  it('buckets everything else as "text"', () => {
    expect(columnKind('character varying')).toBe('text')
    expect(columnKind('uuid')).toBe('text')
    expect(columnKind('boolean')).toBe('text')
  })
})

// ---------------------------------------------------------------------------
// computeCompleteness
// ---------------------------------------------------------------------------

describe('computeCompleteness', () => {
  function col(nullable_fraction: number): ProfilingColumn {
    return {
      name: 'c',
      data_type: 'text',
      nullable_fraction,
      n_distinct: 1,
      top_values: [],
      min_value: null,
      max_value: null,
    }
  }

  it('returns 100% / "no nulls" when every column is fully populated', () => {
    expect(computeCompleteness([col(0), col(0), col(0)])).toEqual({
      pct: 100,
      label: 'no nulls',
    })
  })

  it('derives an honest percentage from the mean null fraction across columns', () => {
    // mean = (0 + 0.05 + 0) / 3 = 0.0167 -> 98%
    const result = computeCompleteness([col(0), col(0.05), col(0)])
    expect(result.pct).toBe(98)
    expect(result.label).toBe('avg 2% null across columns')
  })

  it('never reports 100% once there is any measurable nullness', () => {
    const result = computeCompleteness([col(0.0001)])
    expect(result.pct).toBeLessThanOrEqual(99)
  })

  it('handles an empty column list without crashing', () => {
    expect(computeCompleteness([])).toEqual({ pct: 100, label: 'no columns profiled' })
  })
})

// ---------------------------------------------------------------------------
// lookupProfilingColumn
// ---------------------------------------------------------------------------

describe('lookupProfilingColumn', () => {
  const profiling: ProfilingData = {
    row_count: 100,
    column_count: 2,
    profiled_at: '2026-05-27T12:00:00Z',
    columns: [
      {
        name: 'ordered_at',
        data_type: 'timestamp with time zone',
        nullable_fraction: 0,
        n_distinct: -0.92,
        top_values: [],
        min_value: '2023-01-01',
        max_value: '2026-04-30',
      },
      {
        name: 'status',
        data_type: 'varchar',
        nullable_fraction: 0.02,
        n_distinct: 5,
        top_values: ['pending', 'shipped'],
        min_value: null,
        max_value: null,
      },
    ],
    sample_rows: [],
  }

  it('returns the matching column by name', () => {
    const col = lookupProfilingColumn(profiling, 'status')
    expect(col?.name).toBe('status')
    expect(col?.data_type).toBe('varchar')
  })

  it('returns null for an unknown column name', () => {
    expect(lookupProfilingColumn(profiling, 'nonexistent')).toBeNull()
  })

  it('returns null when profiling is an empty record', () => {
    expect(lookupProfilingColumn({}, 'ordered_at')).toBeNull()
  })
})
