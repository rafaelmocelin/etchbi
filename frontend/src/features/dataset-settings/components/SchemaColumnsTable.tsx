import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'

import {
  columnKind,
  formatNDistinct,
  formatNullPct,
} from '@/features/dataset-settings/lib/profiling'

export interface SchemaColumnRow {
  name: string
  data_type: string
  nullable_fraction: number | null
  n_distinct: number | null
  top_values: string[]
  min_value: string | null
  max_value: string | null
}

interface SchemaColumnsTableProps {
  columns: SchemaColumnRow[]
  /** e.g. "13 profiled" or the "stats unavailable" affordance text. */
  countLabel: string
}

export function SchemaColumnsTable({ columns, countLabel }: SchemaColumnsTableProps) {
  const [filterText, setFilterText] = useState('')

  const filtered = useMemo(() => {
    const needle = filterText.trim().toLowerCase()
    if (!needle) return columns
    return columns.filter((column) => column.name.toLowerCase().includes(needle))
  }, [columns, filterText])

  return (
    <section className="ds-cols">
      <div className="ds-cols__toolbar">
        <span className="ds-inline-63">Columns</span>
        <span  className="ds-inline-64">{countLabel}</span>
        <div style={{ flex: 1 }} />
        <div style={{ position: 'relative' }}>
          <svg
            aria-hidden="true"
            fill="none"
            height={14}
            stroke="var(--muted)"
            strokeLinecap="round"
            strokeWidth={2}
            style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)' }}
            viewBox="0 0 24 24"
            width={14}
          >
            <circle cx="11" cy="11" r="7" />
            <path d="M21 21l-4-4" />
          </svg>
          <input
            aria-label="Filter columns"
            className="ds-in ds-inline-65"
            onChange={(event) => setFilterText(event.target.value)}
            placeholder="Filter columns…"
            style={{ height: 34, width: 200, paddingLeft: 32}}
            type="text"
            value={filterText}
          />
        </div>
      </div>

      {columns.length === 0 ? (
        <p  className="ds-inline-66" style={{ padding: '24px 18px'}}>
          No columns found for this dataset.
        </p>
      ) : filtered.length === 0 ? (
        <p
          className="ds-inline-67"
          style={{
            padding: '24px 18px',
          }}
        >
          No columns match “{filterText}”.
        </p>
      ) : (
        <div className="ds-cols__body">
          <div className="ds-colhead">
            <span className="ds-hcell">Name</span>
            <span className="ds-hcell">Type</span>
            <span className="ds-hcell">Nullable</span>
            <span className="ds-hcell">Distinct</span>
            <span className="ds-hcell">Range / sample</span>
          </div>
          {filtered.map((column) => (
            <div className="ds-colrow" key={column.name}>
              <span className="ds-mono ds-inline-68">{column.name}</span>
              <span>
                <span className="ds-typebadge" data-t={columnKind(column.data_type)}>
                  {column.data_type || '—'}
                </span>
              </span>
              <span  className="ds-inline-69">
                {column.nullable_fraction !== null ? formatNullPct(column.nullable_fraction) : '—'}
              </span>
              <span  className="ds-inline-70">
                {column.n_distinct !== null ? formatNDistinct(column.n_distinct) : '—'}
              </span>
              <span style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
                <span
                  className="ds-mono ds-inline-71"
                  style={{
                    whiteSpace: 'nowrap',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                  }}
                >
                  {formatRange(column)}
                </span>
                {/* Sub-section routing within the semantic tab isn't wired yet
                    (tabs.ts only knows top-level tab keys) — land on the tab
                    itself rather than inventing a new hash contract. */}
                <Link className="ds-coledit" style={{ marginLeft: 'auto' }} to="#semantic">
                  <svg
                    aria-hidden="true"
                    fill="none"
                    height={11}
                    stroke="currentColor"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    viewBox="0 0 24 24"
                    width={11}
                  >
                    <path d="M12 20h9" />
                    <path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z" />
                  </svg>
                  Describe
                </Link>
              </span>
            </div>
          ))}
        </div>
      )}
    </section>
  )
}

function formatRange(column: SchemaColumnRow): string {
  if (column.min_value !== null && column.max_value !== null) {
    return `${truncate(column.min_value, 28)} … ${truncate(column.max_value, 28)}`
  }
  if (column.top_values.length > 0) {
    return column.top_values
      .slice(0, 3)
      .map((v) => truncate(v, 20))
      .join(', ')
  }
  return '—'
}

function truncate(s: string, n: number): string {
  return s.length <= n ? s : s.slice(0, n - 1) + '…'
}
