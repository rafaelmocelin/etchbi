import { WidgetSpecSchema } from '@/lib/widgetSpecs'
import { detailsAreSigned, detailText } from '@/widgets/barLayout'
import { fillMissingFormats } from '@/widgets/fillMissingFormats'
import { formatCompact, formatMeasureDisplay, formatNumber, readMeasure, type MeasureFormat } from '@/widgets/formatNumber'

export interface ViewFigure {
  label: string
  value: string
  detail?: string
}

/** The numbers behind shortened labels on the chart. No result columns,
 * hidden rows, or guesses about the precision of an authored string. */
export function viewFigures(widget: Record<string, unknown> | null | undefined): ViewFigure[] {
  if (widget?.widget !== 'single_number' && widget?.widget !== 'ranked_breakdown') return []
  const parsed = WidgetSpecSchema.safeParse(fillMissingFormats(widget))
  if (!parsed.success) return []
  const spec = parsed.data
  const rows: ViewFigure[] = []
  let abbreviated = false

  function add(label: string, value: string, short: string, detail?: string) {
    if (value !== short) abbreviated = true
    rows.push({ label, value, ...(detail ? { detail } : {}) })
  }

  function number(label: string, value: number, format?: MeasureFormat | null, source?: boolean | null, detail?: string) {
    add(label, formatNumber(value, format === 'compact' ? 'number' : format), formatCompact(value, format, source), detail)
  }

  if (spec.widget === 'single_number') {
    for (const card of [spec, ...(spec.cards ?? [])]) {
      const measure = readMeasure(card.value, card.format)
      if (!measure) continue
      add(
        card.label,
        formatMeasureDisplay(card.value, card.format ?? undefined),
        formatCompact(measure.number, measure.format, spec.source_values),
      )
      const previous = card.comparison
      if (previous?.baseline != null) {
        const name = spec.cards?.length ? `${card.label} · ${previous.label}` : previous.label
        number(name, previous.baseline, measure.format)
      }
    }
  } else if (spec.widget === 'ranked_breakdown') {
    const sign = spec.detail_signed ?? detailsAreSigned(spec.items)
    for (const item of spec.items) {
      let detail = item.detail_text ?? undefined
      if (item.detail != null) {
        detail = detailText(item.detail, spec.detail_format, sign, true)
        if (detail !== detailText(item.detail, spec.detail_format, sign)) abbreviated = true
      }
      if (item.series) {
        // Grouped bars only print the first series next to the row.
        if (item.series.length > 1) abbreviated = true
        for (const series of item.series) {
          number(`${item.label} · ${series.name}`, series.value, spec.value_format, spec.source_values)
        }
      } else if (item.value == null) {
        add(item.label, '—', '—', detail)
      } else {
        number(item.label, item.value, spec.value_format, spec.source_values, detail)
        if (spec.comparison && item.baseline != null) {
          number(`${item.label} · ${spec.comparison.name}`, item.baseline, spec.value_format)
        }
      }
    }
  }
  return abbreviated ? rows : []
}
