import { categoryLabel } from '@/lib/categoryLabel'
import { useState } from 'react'

import { Button } from '@/components/ui/button'
import { SectionLabel } from '@/components/ui/section-label'

import type {
  ControlFilterDeclaration,
  DashboardDateRange,
  DashboardFilter,
  FilterValuesResponse,
} from '../api'
import { filePeriod, type FilterTile } from '../filterOptions'
import type { PeriodChip } from '../lib/reportPeriod'
import { formatColumnLabel } from '../lib/formatColumnLabel'
import { DateRangePopover } from './DateRangePopover'
import { FilterPopover, type DashboardFilterOption } from './FilterPopover'

const MAX_CHIP_VALUES = 3

interface TileColumnsLike extends FilterTile {
  pin_result_columns: string[]
}

interface DashboardFilterBarProps {
  filters: DashboardFilter[]
  dateRange: DashboardDateRange | null
  options: DashboardFilterOption[]
  tiles: TileColumnsLike[]
  semanticColumns?: ReadonlySet<string>
  latestDataDate?: string | null
  /**
   * The report's Period control (ADR 0024): "Period: Aug 2026", with
   * "· vs Jul 2026" only when a view compares with the previous period
   * (`previous` is null otherwise). It is the bar's only date control and is
   * hidden for undated files. The popover offers no compare, because a view's SQL carries
   * its own previous period.
   * `dateRange` is the selection the popover opens on.
   */
  period: PeriodChip
  /** Right-aligned "Last refreshed {label}" status pill; hidden when absent. */
  lastRefreshedLabel?: string | null
  declarations?: ControlFilterDeclaration[]
  canDeclare?: boolean
  /**
   * UX-005 — whether this surface may add a filter on a column the dashboard
   * has not declared. False on a share link: a share view is limited
   * to columns the dashboard already declares or displays, so an ad-hoc column
   * picker can only offer choices the server will deny. The declared chips stay
   * interactive either way — reading their values is a capability a share
   * legitimately carries.
   */
  allowAdHocFilters?: boolean
  loadFilterValues?: (
    column: string,
    upstream: DashboardFilter[],
  ) => Promise<FilterValuesResponse>
  onDeclareControl?: (declaration: ControlFilterDeclaration) => void
  onApplyFilter: (filter: DashboardFilter) => void
  onRemoveFilter: (column: string) => void
  onApplyDateRange: (dateRange: DashboardDateRange | null) => void
  onRemoveDateRange: () => void
}

export function DashboardFilterBar({
  filters,
  dateRange,
  options,
  tiles,
  semanticColumns,
  latestDataDate = null,
  lastRefreshedLabel = null,
  declarations,
  canDeclare = false,
  allowAdHocFilters = true,
  period,
  loadFilterValues,
  onDeclareControl,
  onApplyFilter,
  onRemoveFilter,
  onApplyDateRange,
  onRemoveDateRange,
}: DashboardFilterBarProps) {
  const [isFilterOpen, setIsFilterOpen] = useState(false)
  const [isDateOpen, setIsDateOpen] = useState(false)
  const [editColumn, setEditColumn] = useState<string | null>(null)


  /** UX-005 — "Edit filter" names the declaration-editing action. A surface
   * that cannot declare (a share link, or any non-editing viewer) can only
   * choose values, so the accessible name says that instead of promising an
   * action the surface does not have. */
  function filterChipLabel(column: string, canEditDeclaration: boolean): string {
    return canEditDeclaration ? `Edit filter ${column}` : `Filter by ${column}`
  }

  function openFilterPopover(column: string | null) {
    setEditColumn(column)
    setIsFilterOpen(true)
    setIsDateOpen(false)
  }

  function closeFilterPopover() {
    setIsFilterOpen(false)
    setEditColumn(null)
  }

  const showPeriod = filePeriod(tiles) !== 'undated'
  const declaredColumns = new Set((declarations ?? []).map((item) => item.column))
  const declaredFilterChips = (declarations ?? []).map((declaration) => {
    const active = filters.find((filter) => filter.column === declaration.column) ?? null
    return {
      column: declaration.column,
      kind: declaration.kind,
      values: active?.values ?? [],
    }
  })
  const adHocFilters = filters.filter((filter) => !declaredColumns.has(filter.column))

  return (
    <section
      aria-label="Dashboard filters"
      className="dx-filterbar"
      style={{ position: 'relative', marginBottom: 16 }}
    >
      <SectionLabel className="dx-filterbar__label">Filters</SectionLabel>

      {declaredFilterChips.map((filter) => {
        const hasValue = filter.values.length > 0
        const value = hasValue
          ? formatChipValues(filter.values)
          : filter.kind === 'required_single'
            ? 'Select...'
            : '(All)'
        return (
          <Button
            key={filter.column}
            type="button"
            variant="outline"
            className="dx-chip"
            data-state={hasValue ? 'active' : 'empty'}
            aria-label={filterChipLabel(filter.column, canDeclare)}
            title={
              filter.kind === 'required_single'
                ? 'Required filter — switch its value, it cannot be removed'
                : canDeclare
                  ? 'Edit filter'
                  : 'Choose this filter\u2019s value'
            }
            onClick={() => openFilterPopover(filter.column)}
          >
            <span>{`${formatColumnLabel(filter.column)}: ${value}`}</span>
            <span className="dx-chip__caret" aria-hidden="true">▾</span>
          </Button>
        )
      })}

      {adHocFilters.map((filter) =>
        filter.kind === 'required_single' ? (
          <Button
            key={filter.column}
            type="button"
            variant="outline"
            className="dx-chip"
            data-state="active"
            aria-label={filterChipLabel(filter.column, canDeclare)}
            title="Required filter — switch its value, it cannot be removed"
            onClick={() => openFilterPopover(filter.column)}
          >
            <span>{`${formatColumnLabel(filter.column)}: ${formatChipValues(filter.values)}`}</span>
            <span className="dx-chip__caret" aria-hidden="true">▾</span>
          </Button>
        ) : (
          <Button
            key={filter.column}
            type="button"
            variant="outline"
            className="dx-chip"
            data-state="active"
            aria-label={`Remove filter ${filter.column}`}
            onClick={() => onRemoveFilter(filter.column)}
          >
            <span>{`${formatColumnLabel(filter.column)}: ${formatChipValues(filter.values)}`}</span>
            <span aria-hidden="true">×</span>
          </Button>
        ),
      )}

      {showPeriod ? (
        <Button
          type="button"
          variant="outline"
          className="dx-chip"
          data-state="active"
          data-testid="period-chip"
          aria-label={`Change period, ${period.label}`}
          aria-expanded={isDateOpen}
          onClick={() => {
            setIsDateOpen((value) => !value)
            closeFilterPopover()
          }}
        >
          <span className="dx-chip__k">Period</span>
          <span>{period.previous ? `${period.label} · vs ${period.previous}` : period.label}</span>
          <span className="dx-chip__caret" aria-hidden="true">▾</span>
        </Button>
      ) : null}
      {showPeriod && period.overridden ? (
        <Button
          type="button"
          variant="outline"
          className="dx-chip"
          data-state="empty"
          data-variant="dashed"
          onClick={onRemoveDateRange}
        >
          <span>Use the report’s period</span>
        </Button>
      ) : null}

      {allowAdHocFilters ? (
        <Button
          type="button"
          variant="outline"
          className="dx-chip"
          data-state="empty"
          data-variant="dashed"
          onClick={() => {
            if (isFilterOpen) {
              closeFilterPopover()
            } else {
              openFilterPopover(null)
            }
          }}
        >
          <span>Add filter</span>
        </Button>
      ) : null}

      {lastRefreshedLabel ? (
        <>
          <span className="dx-filterbar__spacer" />
          <span className="dx-pill" data-tone="ghost" data-testid="last-refreshed-pill">
            {lastRefreshedLabel}
          </span>
        </>
      ) : null}

      {/* `options` is the AD-HOC column list, derived from the Dataset summary.
          A share link deliberately never fetches that (UX-005: no Dataset
          dependency on the share view), so requiring it here left a
          declared filter chip rendered, clickable, and inert. A declared
          column supplies its own values through `loadFilterValues`, which a
          share token can call — only the ad-hoc picker genuinely needs the
          column list. */}
      {isFilterOpen && (options.length > 0 || editColumn !== null) ? (
        <FilterPopover
          key={editColumn ?? '__new__'}
          filters={filters}
          options={options}
          tiles={tiles}
          semanticColumns={semanticColumns}
          initialColumn={editColumn ?? undefined}
          declarations={declarations}
          canDeclare={canDeclare}
          loadValues={loadFilterValues}
          onDeclare={onDeclareControl}
          onApply={(filter) => {
            onApplyFilter(filter)
            closeFilterPopover()
          }}
          onClear={(column) => {
            onRemoveFilter(column)
            closeFilterPopover()
          }}
          onCancel={closeFilterPopover}
        />
      ) : null}

      {showPeriod && isDateOpen ? (
        <DateRangePopover
          value={dateRange}
          latestDataDate={latestDataDate}
          onApply={(nextDateRange) => {
            onApplyDateRange(nextDateRange)
            setIsDateOpen(false)
          }}
          onCancel={() => setIsDateOpen(false)}
        />
      ) : null}
    </section>
  )
}

function formatChipValues(selected: DashboardFilter['values']): string {
  const values = selected.map(categoryLabel)
  if (values.length <= MAX_CHIP_VALUES) {
    return values.join(', ')
  }
  const shown = values.slice(0, MAX_CHIP_VALUES).join(', ')
  return `${shown} +${values.length - MAX_CHIP_VALUES}`
}
