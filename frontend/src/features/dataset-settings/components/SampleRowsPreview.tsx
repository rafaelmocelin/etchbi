import { cn } from '@/lib/utils'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import type { ProfilingColumn } from '@/features/dataset-settings/api'

const SAMPLE_ROW_CAP = 10

type Props = {
  sampleRows: Array<Record<string, unknown>>
  profiledColumns: ProfilingColumn[]
}

export function SampleRowsPreview({ sampleRows, profiledColumns }: Props) {
  if (sampleRows.length === 0) return null

  const columns =
    profiledColumns.length > 0
      ? profiledColumns
      : Object.keys(sampleRows[0]).map((name) => ({ name }) as ProfilingColumn)

  return (
    <details className="ds-inline-60">
      <summary
        style={{
          listStyle: 'none',
          cursor: 'pointer',
          padding: '13px 18px',
          display: 'flex',
          alignItems: 'center',
          gap: 12,
        }}
      >
        <svg
          aria-hidden="true"
          fill="none"
          height={15}
          stroke="var(--ink-soft)"
          strokeLinecap="round"
          strokeLinejoin="round"
          strokeWidth={1.9}
          viewBox="0 0 24 24"
          width={15}
        >
          <rect height={16} rx={2} width={18} x={3} y={4} />
          <path d="M3 9h18M9 4v16" />
        </svg>
        <span className="ds-inline-61">Sample rows</span>
        <span  className="ds-inline-62">
          {sampleRows.length} of {SAMPLE_ROW_CAP} cached
        </span>
        <div style={{ flex: 1 }} />
        <span className="ds-pillbtn" style={{ height: 30 }}>
          Preview data
          <svg
            aria-hidden="true"
            fill="none"
            height={12}
            stroke="currentColor"
            strokeLinecap="round"
            strokeWidth={2.4}
            viewBox="0 0 24 24"
            width={12}
          >
            <path d="M6 9l6 6 6-6" />
          </svg>
        </span>
      </summary>
      <div className="ds-scroller px-[18px] pb-[18px] pt-1">
        <Table>
          <TableHeader>
            <TableRow>
              {columns.map((c) => (
                <TableHead
                  key={c.name}
                  className="font-[var(--font-code)] text-[length:var(--text-meta)]"
                >
                  {c.name}
                </TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {sampleRows.map((row, i) => (
              <TableRow key={i}>
                {columns.map((c) => (
                  <TableCell
                    key={c.name}
                    className={cn(
                      'text-[length:var(--text-meta)]',
                      typeof row[c.name] === 'number' && 'figures text-right',
                    )}
                  >
                    {formatSampleCell(row[c.name])}
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </details>
  )
}

function formatSampleCell(value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}
