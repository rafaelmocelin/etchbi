import { useMemo, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/select'
import type { Cell, PortableReport } from './report'
import { activePeriod, periodFor, cellLabel, columnLabel, distinctFilterValues } from './viewData'
import type { DateColumn, Filter, Period } from './viewData'

function valueOptions(values: Cell[]) {
  const labels = values.map(cellLabel)
  const collisions = labels.filter((label, index) => labels.indexOf(label) !== index)
  return values.map((value, index) => ({
    value: String(index),
    label:
      collisions.includes(labels[index]) && typeof value === 'string'
        ? JSON.stringify(value)
        : labels[index],
  }))
}

export function ReportFilter({
  report,
  filters,
  dates,
  period,
  onChange,
  rowCount,
}: {
  report: PortableReport
  filters: Filter[]
  dates: DateColumn[]
  period: Period | null
  onChange: (filters: Filter[], period: Period | null) => void
  rowCount: number
}) {
  const startingColumn =
    report.views.find((view) => view.type === 'bar')?.x ?? report.columns[0] ?? ''
  const [column, setColumn] = useState(startingColumn)
  const [search, setSearch] = useState('')
  const options = useMemo(
    () => distinctFilterValues(report.rows, report.columns.indexOf(column)),
    [column, report],
  )
  const filter = filters.find((entry) => entry.column === column)
  const date = dates.find((entry) => entry.column === period?.column) ?? dates[0]
  const range = activePeriod(period) ? period : null
  const filtered = !!range || filters.length > 0
  function onFilter(next: Filter | null) {
    const others = filters.filter((entry) => entry.column !== column)
    onChange(next ? [...others, next] : others, period)
  }
  const optionIndex = filter?.kind === 'value' ? (options?.indexOf(filter.value) ?? -1) : -1
  const count = new Intl.NumberFormat('en-US')
  const enabled = report.columns.length > 0 && report.rows.length > 0

  return (
    <section className="report-controls" aria-label="Report filters">
      {enabled && (
        <form
          className="filter-form"
          onSubmit={(event) => {
            event.preventDefault()
            if (options) return
            const query = search.trim()
            onFilter(query ? { column, kind: 'search', query } : null)
          }}
        >
          <div className="filter-field">
            <label className="label" htmlFor="filter-column">
              Filter by
            </label>
            <Select
              id="filter-column"
              value={column}
              onValueChange={(next) => {
                setColumn(next)
                const existing = filters.find((entry) => entry.column === next)
                setSearch(existing?.kind === 'search' ? existing.query : '')
              }}
              options={report.columns.map((name) => ({ value: name, label: columnLabel(name) }))}
            />
          </div>
          <div className="filter-field">
            <label className="label" htmlFor="filter-value">
              {options ? 'Value' : 'Contains'}
            </label>
            {options ? (
              <Select
                id="filter-value"
                value={optionIndex < 0 ? '' : String(optionIndex)}
                onValueChange={(value) =>
                  onFilter(
                    value === '' ? null : { column, kind: 'value', value: options[Number(value)] },
                  )
                }
                options={[{ value: '', label: 'All values' }, ...valueOptions(options)]}
              />
            ) : (
              <input
                id="filter-value"
                type="search"
                className="input"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
            )}
          </div>
          {!options && (
            <Button type="submit" variant="secondary" size="sm">
              Apply
            </Button>
          )}
          {dates.length > 1 && (
            <div className="filter-field">
              <label className="label" htmlFor="date-column">
                Date column
              </label>
              <Select
                id="date-column"
                value={date.column}
                options={dates.map(({ column }) => ({ value: column, label: columnLabel(column) }))}
                onValueChange={(next) =>
                  onChange(
                    filters,
                    periodFor(dates.find((d) => d.column === next)!, period?.preset ?? 'all'),
                  )
                }
              />
            </div>
          )}
          {date && (
            <div className="filter-field">
              <label className="label" htmlFor="period">
                Period
              </label>
              <Select
                id="period"
                value={period?.preset ?? 'all'}
                options={[
                  { value: 'all', label: 'All dates' },
                  ...[7, 14, 30].map((days) => ({
                    value: String(days),
                    label: `Last ${days} days`,
                  })),
                  { value: 'custom', label: 'Custom' },
                ]}
                onValueChange={(preset) => onChange(filters, periodFor(date, preset))}
              />
            </div>
          )}
          {period?.preset === 'custom' && (
            <>
              {(['start', 'end'] as const).map((key) => (
                <label className="filter-field" key={key}>
                  <span className="label">{columnLabel(key)}</span>
                  <input
                    className="input"
                    type="date"
                    value={period[key]}
                    onChange={(event) =>
                      onChange(filters, { ...period, [key]: event.target.value })
                    }
                  />
                </label>
              ))}
              {!range && (
                <span className="caption" role="status">
                  {period.start && period.end
                    ? 'Start must be on or before end. Showing all dates.'
                    : 'Choose both dates to apply the period.'}
                </span>
              )}
            </>
          )}
        </form>
      )}
      {filtered && (
        <div className="active-filters">
          {filters.map((entry) => (
            <span key={entry.column}>
              {columnLabel(entry.column)}{' '}
              {entry.kind === 'value' ? '= ' + cellLabel(entry.value) : 'contains ' + entry.query}
              <Button
                type="button"
                variant="ghost"
                size="sm"
                aria-label={`Remove ${columnLabel(entry.column)} filter`}
                onClick={() => {
                  if (entry.column === column) setSearch('')
                  onChange(
                    filters.filter((item) => item !== entry),
                    period,
                  )
                }}
              >
                ×
              </Button>
            </span>
          ))}
          {range && (
            <span>
              {columnLabel(range.column)} · {range.start} – {range.end}
              <Button
                type="button"
                variant="ghost"
                size="sm"
                aria-label="Remove period"
                onClick={() => onChange(filters, null)}
              >
                ×
              </Button>
            </span>
          )}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => {
              setColumn(startingColumn)
              setSearch('')
              onChange([], null)
            }}
          >
            Clear all
          </Button>
        </div>
      )}
      <p className="caption" role="status">
        {count.format(rowCount)}
        {filtered && ` of ${count.format(report.rows.length)}`}{' '}
        {rowCount === 1 && !filtered ? 'row' : 'rows'}
      </p>
    </section>
  )
}
