import type { WidgetSpec } from '@/lib/widgetSpecs'

export interface WidgetMinSize {
  minW: number
  minH: number
}

const SIZES: Record<string, WidgetMinSize> = {
  section_heading: { minW: 12, minH: 2 },
  single_number: { minW: 2, minH: 5 },
  prose: { minW: 3, minH: 4 },
  time_trend: { minW: 4, minH: 8 },
  ranked_breakdown: { minW: 3, minH: 6 },
  tabular: { minW: 5, minH: 8 },
  pivot_table: { minW: 5, minH: 8 },
}

const DEFAULT_SIZES: Record<string, { w: number; h: number }> = {
  section_heading: { w: 12, h: 2 },
  single_number: { w: 3, h: 7 },
  prose: { w: 6, h: 7 },
  time_trend: { w: 8, h: 12 },
  ranked_breakdown: { w: 6, h: 10 },
  tabular: { w: 12, h: 14 },
  pivot_table: { w: 12, h: 14 },
}

export function widgetTypeFromSpec(
  spec: Record<string, unknown> | null | undefined,
): string {
  if (typeof spec?.widget === 'string') return spec.widget
  if (typeof spec?.type === 'string') return spec.type
  return ''
}

export function getWidgetMinSize(widgetType: string): WidgetMinSize {
  return SIZES[widgetType] ?? { minW: 3, minH: 3 }
}

/** A stacked chart has room for its rows and a wrapped note. Keep the
 * ordinary height cap for long lists, which scroll inside their own tile. */
export function narrowReaderHeight(
  height: number,
  spec: Record<string, unknown> | null | undefined,
): number {
  const type = widgetTypeFromSpec(spec)
  // In a narrow source table the column labels can wrap. Short bars
  // without a comparison or note already have space for the whole list.
  if (type === 'tabular' && spec?.source_values && Array.isArray(spec.rows) && spec.rows.length >= 3)
    return Math.max(height, 9)
  if (type !== 'ranked_breakdown') return height
  const chart = defaultTileSize('ranked_breakdown', spec)
  const extraRows = (spec?.comparison ? 1 : 0) + (spec?.note ? 2 : 0)
  if (spec?.source_values && !extraRows && Array.isArray(spec.items) && spec.items.length <= 3) {
    return Math.max(height, 7)
  }
  return Math.max(height, chart.h + extraRows)
}

function clamp(minVal: number, val: number, maxVal: number): number {
  return Math.min(Math.max(minVal, val), maxVal)
}

export function defaultTileSize(
  widgetType: string,
  widgetSpec?: WidgetSpec | Record<string, unknown> | null,
): { w: number; h: number } {
  const fallback = DEFAULT_SIZES[widgetType] ?? { w: 4, h: 4 }
  if (!widgetSpec) {
    return fallback
  }

  // Cast to a plain record for dynamic field access; each case still narrows
  // with runtime guards (typeof / Array.isArray) for correctness.
  const spec = widgetSpec as Record<string, unknown>

  switch (widgetType) {
    case 'section_heading':
      return { w: 12, h: 2 }

    case 'single_number':
      // A strip of cards needs a row of its own: wide enough for its cards to
      // sit side by side, and tall enough for a card's change and comparison.
      return Array.isArray(spec.cards) && spec.cards.length > 0
        ? { w: 12, h: 8 }
        : { w: 3, h: 7 }

    case 'prose': {
      const markdown = spec.markdown
      if (typeof markdown !== 'string') {
        return fallback
      }
      const words = markdown.trim().split(/\s+/).filter(Boolean).length
      return {
        w: 6,
        h: clamp(5, Math.ceil(words / 20), 14),
      }
    }

    case 'time_trend': {
      const series = Array.isArray(spec.series)
        ? (spec.series[0] as Record<string, unknown> | undefined)
        : (spec.series as Record<string, unknown> | undefined)
      const points = Array.isArray(series?.points) ? series.points : null
      if (!points) {
        return fallback
      }
      return {
        w: clamp(6, Math.ceil(points.length * 0.5), 12),
        h: 12,
      }
    }

    case 'ranked_breakdown': {
      const items = Array.isArray(spec.items) ? spec.items : null
      if (!items) {
        return fallback
      }
      return {
        w: 6,
        h: clamp(7, 4 + items.length * 2, 18),
      }
    }

    case 'tabular':
    case 'pivot_table': {
      const columns = Array.isArray(spec.columns) ? spec.columns : null
      const rows = Array.isArray(spec.rows) ? spec.rows : null
      if (!columns || !rows) {
        return fallback
      }
      return {
        w: 12,
        h: clamp(9, 4 + Math.min(rows.length, 10), 18),
      }
    }

    default:
      return fallback
  }
}
