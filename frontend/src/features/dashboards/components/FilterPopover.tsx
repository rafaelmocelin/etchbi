import { categoryLabel } from '@/lib/categoryLabel'
import { useEffect, useMemo, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'

import type {
  ControlFilterDeclaration,
  DashboardFilter,
  DashboardFilterKind,
  FilterValuesResponse,
} from '../api'
import {
  collectUpstreamFilters,
  declarationsEqual,
  wouldCreateCycle,
} from '../lib/controls'
import { formatColumnLabel } from '../lib/formatColumnLabel'

interface TileColumnsLike {
  pin_result_columns: string[]
}

export interface DashboardFilterOption {
  column: string
  values: Array<{ value: string; label: string }>
}

interface FilterPopoverProps {
  filters: DashboardFilter[]
  options: DashboardFilterOption[]
  tiles: TileColumnsLike[]
  semanticColumns?: ReadonlySet<string>
  initialColumn?: string
  /** Declared control bar — kinds preset the popover, `depends_on` narrows
   * the live value list to the parent's active selection. */
  declarations?: ControlFilterDeclaration[]
  /** True when the viewer may edit the declarations (DASHBOARD_EDIT). */
  canDeclare?: boolean
  /** Live distinct values for one column, narrowed by the upstream
   * selections; absent in contexts without a live data path (tests). */
  loadValues?: (
    column: string,
    upstream: DashboardFilter[],
  ) => Promise<FilterValuesResponse>
  onDeclare?: (declaration: ControlFilterDeclaration) => void
  onApply: (filter: DashboardFilter) => void
  onClear: (column: string) => void
  onCancel: () => void
}

interface SelectionState {
  kind: DashboardFilterKind
  selectedValues: DashboardFilter['values']
  singleValue?: string | null
}

// Stable default so an omitted `declarations` prop never churns the memoized
// upstream-filters chain (a fresh [] per render would refire the live fetch).
const NO_DECLARATIONS: ControlFilterDeclaration[] = []

export function FilterPopover({
  filters,
  options,
  initialColumn,
  declarations = NO_DECLARATIONS,
  canDeclare = false,
  loadValues,
  onDeclare,
  onApply,
  onClear,
  onCancel,
}: FilterPopoverProps) {
  const declarationFor = (target: string): ControlFilterDeclaration | null =>
    declarations.find((item) => item.column === target) ?? null

  const loadSelection = (nextColumn: string): SelectionState => {
    const existing = filters.find((filter) => filter.column === nextColumn)
    if (!existing) {
      return {
        kind: declarationFor(nextColumn)?.kind ?? 'multi_select',
        selectedValues: [],
        singleValue: undefined,
      }
    }
    if (existing.kind === 'required_single') {
      return {
        kind: 'required_single',
        selectedValues: [],
        singleValue: existing.values[0],
      }
    }
    return {
      kind: 'multi_select',
      selectedValues: [...existing.values],
      singleValue: undefined,
    }
  }

  const firstColumn = initialColumn ?? options[0]?.column ?? ''
  const [column, setColumn] = useState(firstColumn)
  const [selection, setSelection] = useState<SelectionState>(() =>
    loadSelection(firstColumn),
  )
  const [customValue, setCustomValue] = useState('')
  const [narrowBy, setNarrowBy] = useState<string | null>(
    () => declarationFor(firstColumn)?.depends_on ?? null,
  )
  // Result of the most recent live-values request, keyed by the request that
  // produced it; `response: null` records a failed request. Loading state is
  // derived (key mismatch), so the effect never sets state synchronously.
  const [liveResult, setLiveResult] = useState<{
    key: string
    response: FilterValuesResponse | null
  } | null>(null)

  const { kind, selectedValues, singleValue } = selection

  const selectedOption = useMemo(
    () => options.find((option) => option.column === column) ?? null,
    [column, options],
  )

  // Active selections along the declared parent chain (the pending
  // "Narrow by" choice overrides the persisted declaration so editors
  // preview the cascade before saving it).
  const upstreamFilters = useMemo(() => {
    if (column === '') {
      return []
    }
    const rest = declarations.filter((item) => item.column !== column)
    return collectUpstreamFilters(
      column,
      [...rest, { column, kind: 'multi_select', depends_on: narrowBy }],
      filters,
    )
  }, [declarations, column, narrowBy, filters])

  const requestKey = useMemo(
    () =>
      JSON.stringify([
        column,
        upstreamFilters.map((filter) => [filter.column, ...filter.values]),
      ]),
    [column, upstreamFilters],
  )

  useEffect(() => {
    if (!loadValues || column === '') {
      return
    }
    let cancelled = false
    loadValues(column, upstreamFilters)
      .then((response) => {
        if (!cancelled) {
          setLiveResult({ key: requestKey, response })
        }
      })
      .catch(() => {
        if (!cancelled) {
          setLiveResult({ key: requestKey, response: null })
        }
      })
    return () => {
      cancelled = true
    }
  }, [loadValues, column, upstreamFilters, requestKey])

  const liveValues = liveResult?.key === requestKey ? liveResult.response : null
  const liveRequestFailed = liveResult?.key === requestKey && liveResult.response === null
  const isLoadingValues =
    Boolean(loadValues) && column !== '' && liveResult?.key !== requestKey

  const enumLabels = useMemo(
    () =>
      new Map(
        (selectedOption?.values ?? []).map((option) => [option.value, option.label]),
      ),
    [selectedOption],
  )
  // Live values win when a loader is wired; the static semantic-layer enum
  // list is the fallback (no loader, or the live request failed).
  const displayValues = useMemo<Array<{ value: string | null; label: string }>>(() => {
    if (!loadValues || liveRequestFailed) {
      return selectedOption?.values ?? []
    }
    return (liveValues?.values ?? []).map((value) => ({
      value,
      label: (value !== null ? enumLabels.get(value) : undefined) ?? categoryLabel(value),
    }))
  }, [loadValues, liveRequestFailed, liveValues, selectedOption, enumLabels])

  const existingFilter = filters.find((filter) => filter.column === column) ?? null
  const isLockedRequiredSingle = existingFilter?.kind === 'required_single'
  // Viewers cannot rewrite declarations, so a declared column's kind is
  // fixed for them; editors switch it (persisted on apply).
  const isKindLocked =
    isLockedRequiredSingle || (!canDeclare && declarationFor(column) !== null)
  // View + a declared chip is a value picker. The authoring column combobox
  // and kind radios belong in Edit. Showing them in View made Franchise look
  // like a 29-column control editor with readonly boxes.
  const isDeclaredViewerPicker = !canDeclare && declarationFor(column) !== null
  const nextValues =
    kind === 'required_single'
      ? customValue !== ''
        ? [customValue]
        : singleValue !== undefined
          ? [singleValue]
          : []
      : dedupe(
          customValue !== '' ? [...selectedValues, customValue] : selectedValues,
        )
  const isAll = kind === 'multi_select' && nextValues.length === 0


  function handleColumnChange(nextColumn: string) {
    if (nextColumn === column) {
      return
    }
    setColumn(nextColumn)
    setSelection(loadSelection(nextColumn))
    setNarrowBy(declarationFor(nextColumn)?.depends_on ?? null)
    setCustomValue('')
  }

  function handleKindChange(nextKind: DashboardFilterKind) {
    if (isKindLocked) {
      return
    }
    setSelection({ kind: nextKind, selectedValues: [], singleValue: undefined })
    setCustomValue('')
  }

  function handleSelectAll() {
    setSelection((prev) => ({ ...prev, selectedValues: [] }))
    setCustomValue('')
  }

  function handleReset() {
    if (kind === 'required_single') {
      setSelection(loadSelection(column))
      setCustomValue('')
      return
    }
    setSelection((prev) => ({
      ...prev,
      selectedValues: [],
      singleValue: undefined,
    }))
    setCustomValue('')
  }

  function toggleValue(value: string | null) {
    setSelection((prev) => ({
      ...prev,
      selectedValues: prev.selectedValues.includes(value)
        ? prev.selectedValues.filter((item) => item !== value)
        : [...prev.selectedValues, value],
    }))
  }

  function persistDeclarationIfChanged() {
    if (!canDeclare || !onDeclare || column === '') {
      return
    }
    const existing = declarationFor(column)
    const next: ControlFilterDeclaration = { column, kind, depends_on: narrowBy }
    if (declarationsEqual(existing, next)) {
      return
    }
    // A plain multi-select value selection stays session state; only a
    // cascade, a required-single kind, or a change to an existing
    // declaration is worth persisting on the dashboard.
    if (existing === null && narrowBy === null && kind !== 'required_single') {
      return
    }
    onDeclare(next)
  }

  function handleApply() {
    if (column === '') {
      return
    }
    persistDeclarationIfChanged()
    if (isAll) {
      // "(All)" removes the column from state entirely — no predicate is
      // sent, so new dimension values are never silently excluded.
      onClear(column)
      return
    }
    if (nextValues.length === 0) {
      return
    }
    onApply({ column, values: nextValues, kind })
  }

  return (
    <div
      role="dialog"
      aria-label="Filter popover"
      className="report-control-popover report-filter-popover"
    >
      {!isDeclaredViewerPicker ? (
        <div className="report-control-field">
          <span>Column</span>
          <Select
            id="filter-column"
            aria-label="Filter column"
            options={options.map((option) => ({
              value: option.column,
              label: formatColumnLabel(option.column),
            }))}
            value={column}
            onValueChange={handleColumnChange}
            disabled={isLockedRequiredSingle}
          />
        </div>
      ) : null}

      {!isDeclaredViewerPicker ? (
      <fieldset
        className="report-filter-kind"
      >
        <legend>Kind</legend>
        <label className="report-filter-choice">
          <input
            type="radio"
            name="filter-kind"
            checked={kind === 'multi_select'}
            onChange={() => handleKindChange('multi_select')}
            disabled={isKindLocked}
          />
          Multi-select
        </label>
        <label className="report-filter-choice">
          <input
            type="radio"
            name="filter-kind"
            checked={kind === 'required_single'}
            onChange={() => handleKindChange('required_single')}
            disabled={isKindLocked}
          />
          Required single
        </label>
      </fieldset>
      ) : null}

      {canDeclare ? (
        <div className="report-control-field">
          <span>Narrow by</span>
          <Select
            id="narrow-by-column"
            aria-label="Narrow by column"
            options={[
              { value: '', label: 'None' },
              ...options
                .filter(
                  (option) =>
                    option.column !== column &&
                    !wouldCreateCycle(
                      declarations.filter((item) => item.column !== column),
                      column,
                      option.column,
                    ),
                )
                .map((option) => ({
                  value: option.column,
                  label: formatColumnLabel(option.column),
                })),
            ]}
            value={narrowBy ?? ''}
            onValueChange={(value) => setNarrowBy(value === '' ? null : value)}
          />
        </div>
      ) : null}

      {upstreamFilters.length > 0 && !liveRequestFailed ? (
        <p className="report-control-hint">
          {`Narrowed by ${upstreamFilters
            .map((filter) => formatColumnLabel(filter.column))
            .join(', ')}`}
        </p>
      ) : null}

      {liveRequestFailed ? (
        <p className="report-control-hint">
          Live values unavailable — showing known values.
        </p>
      ) : null}

      {isLoadingValues && displayValues.length === 0 ? (
        <p className="report-control-hint">
          Loading values…
        </p>
      ) : null}

      {Boolean(loadValues) &&
      column !== '' &&
      !isLoadingValues &&
      !liveRequestFailed &&
      displayValues.length === 0 ? (
        <p className="report-control-hint">
          No values under the current selection.
        </p>
      ) : null}

      {displayValues.length > 0 ? (
        <div
          role="group"
          aria-label="Filter values"
          className="report-filter-values"
        >
          {kind === 'multi_select' ? (
            <label className="report-filter-choice">
              <input
                type="checkbox"
                checked={isAll}
                onChange={handleSelectAll}
              />
              (All)
            </label>
          ) : null}
          {displayValues.map((option) =>
            kind === 'multi_select' ? (
              <label key={JSON.stringify(option.value)} className="report-filter-choice">
                <input
                  type="checkbox"
                  checked={selectedValues.includes(option.value)}
                  onChange={() => toggleValue(option.value)}
                />
                {option.label}
              </label>
            ) : (
              <label key={JSON.stringify(option.value)} className="report-filter-choice">
                <input
                  type="radio"
                  name="filter-single-value"
                  checked={singleValue === option.value}
                  onChange={() =>
                    setSelection((prev) => ({ ...prev, singleValue: option.value }))
                  }
                />
                {option.label}
              </label>
            ),
          )}
        </div>
      ) : null}

      {liveValues?.truncated ? (
        <p className="report-control-hint">
          Showing the first {liveValues.values.length} values — type a value
          below to use one that is not listed.
        </p>
      ) : null}

      <label htmlFor="report-filter-free-value" className="report-control-field">
        Free value
        <Input
          id="report-filter-free-value"
          aria-label="Free filter value"
          type="text"
          value={customValue}
          onChange={(event) => setCustomValue(event.target.value)}
          placeholder="Type a value"
          className="report-control-input"
        />
      </label>

      <p className="report-control-hint">
        {isAll
          ? 'All values — no filter is applied to tiles.'
          : 'A population Filter narrows rows before totals and rates are calculated. Views that already set this column stay unchanged.'}
      </p>

      <div className="report-control-actions report-control-actions-between">
        <Button
          type="button"
          variant="outline"
          onClick={handleReset}
          className="report-control-button report-control-button-secondary"
        >
          {kind === 'required_single' ? 'Reset' : 'Clear'}
        </Button>
        <div className="report-control-actions">
          <Button type="button" variant="outline" onClick={onCancel} className="report-control-button report-control-button-secondary">
            Cancel
          </Button>
          <Button
            type="button"
            variant="default"
            disabled={kind === 'required_single' && nextValues.length === 0}
            onClick={handleApply}
            className="report-control-button report-control-button-primary"
          >
            Apply
          </Button>
        </div>
      </div>
    </div>
  )
}

function dedupe<T>(values: T[]): T[] {
  return [...new Set(values)]
}
