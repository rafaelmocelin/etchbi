import { formatNDistinct, formatNullPct } from '@/features/dataset-settings/lib/profiling'
import type { ProfilingColumn } from '@/features/dataset-settings/api'

type Props = { column: ProfilingColumn }

export function ColumnStatsLine({ column }: Props) {
  const hasRange = Boolean(column.min_value && column.max_value)
  const hasTopValues = column.top_values.length > 0

  return (
    <div className="ds-stats-line flex flex-wrap items-center gap-x-3 gap-y-1">
      <span className="font-[var(--font-code)]">{column.data_type}</span>
      <span aria-hidden>·</span>
      <span>{formatNDistinct(column.n_distinct)}</span>
      <span aria-hidden>·</span>
      <span>{formatNullPct(column.nullable_fraction)}</span>
      {hasRange ? (
        <>
          <span aria-hidden>·</span>
          <span>
            {truncate(column.min_value!, 24)} … {truncate(column.max_value!, 24)}
          </span>
        </>
      ) : null}
      {hasTopValues ? (
        <>
          <span aria-hidden>·</span>
          <span>
            top:{' '}
            {column.top_values
              .slice(0, 3)
              .map((v) => truncate(v, 20))
              .join(', ')}
            {column.top_values.length > 3 ? ` (+${column.top_values.length - 3})` : ''}
          </span>
        </>
      ) : null}
    </div>
  )
}

function truncate(s: string, n: number): string {
  return s.length <= n ? s : s.slice(0, n - 1) + '…'
}
