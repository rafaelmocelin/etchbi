import type {
  ControlFilterDeclaration,
  DashboardControls,
  DashboardFilter,
  HydratedDashboard,
} from '../api'

/**
 * Declared control-bar helpers (phase 15 slice 4).
 *
 * A report's controls are its Period and its filters (ADR 0024). The
 * dashboard's `controls` blob declares filter kinds and cascading
 * `depends_on` parents; selections stay session state. These helpers resolve
 * the declared dependency chain against the active selections so the live
 * filter-values request narrows a child list ("Site Name") to values that
 * exist under its parent selection ("Site Tag").
 */

const FILTER_KINDS = new Set(['multi_select', 'required_single'])

export function getControlDeclarations(
  dashboard: Pick<HydratedDashboard, 'controls'> | null,
): ControlFilterDeclaration[] {
  const declared = dashboard?.controls?.filters
  if (!Array.isArray(declared)) {
    return []
  }
  // The backend validates the blob on write, but tolerate unknown shapes on
  // read (forward-compatible: a newer writer never breaks this reader).
  return declared.filter(
    (item): item is ControlFilterDeclaration =>
      typeof item === 'object' &&
      item !== null &&
      typeof item.column === 'string' &&
      item.column !== '' &&
      FILTER_KINDS.has(item.kind) &&
      (item.depends_on == null || typeof item.depends_on === 'string'),
  ).map(item => ({ ...item, depends_on: item.depends_on ?? null }))
}

export function dependencyParent(
  declarations: ControlFilterDeclaration[],
  column: string,
): string | null {
  return declarations.find((item) => item.column === column)?.depends_on ?? null
}

/**
 * Active selections along `column`'s declared ancestor chain, used to narrow
 * its live value list. Ancestors without a selection contribute nothing;
 * the walk is cycle-safe even though the backend rejects cyclic blobs.
 */
export function collectUpstreamFilters(
  column: string,
  declarations: ControlFilterDeclaration[],
  activeFilters: DashboardFilter[],
): DashboardFilter[] {
  const upstream: DashboardFilter[] = []
  const seen = new Set([column])
  let parent = dependencyParent(declarations, column)
  while (parent !== null && !seen.has(parent)) {
    seen.add(parent)
    const selection = activeFilters.find((filter) => filter.column === parent)
    if (selection && selection.values.length > 0) {
      upstream.push(selection)
    }
    parent = dependencyParent(declarations, parent)
  }
  return upstream
}

/**
 * True when declaring `parent` as `column`'s dependency would create a cycle
 * (including self-dependency) — the popover excludes such columns from the
 * "Narrow by" choices because the backend rejects cyclic blobs.
 */
export function wouldCreateCycle(
  declarations: ControlFilterDeclaration[],
  column: string,
  parent: string,
): boolean {
  let current: string | null = parent
  const seen = new Set<string>()
  while (current !== null) {
    if (current === column || seen.has(current)) {
      return true
    }
    seen.add(current)
    current = dependencyParent(declarations, current)
  }
  return false
}

/**
 * Merge one declaration into the blob, ensuring a named `depends_on` parent
 * is itself declared (the backend rejects dependencies on undeclared
 * columns), so "Site Name narrows by Site Tag" persists in one gesture.
 *
 * A neutralized declaration (multi-select, no cascade) that nothing depends
 * on is removed rather than stored, so undoing a cascade leaves no leftover
 * declaration locking the column's kind for viewers.
 */
export function upsertDeclaration(
  declarations: ControlFilterDeclaration[],
  next: ControlFilterDeclaration,
): DashboardControls {
  const filters = declarations.filter((item) => item.column !== next.column)
  const isNeutral = next.kind === 'multi_select' && next.depends_on === null
  const hasDependents = filters.some((item) => item.depends_on === next.column)
  if (isNeutral && !hasDependents) {
    return { version: 1, filters }
  }
  if (
    next.depends_on !== null &&
    !filters.some((item) => item.column === next.depends_on)
  ) {
    filters.push({ column: next.depends_on, kind: 'multi_select', depends_on: null })
  }
  filters.push(next)
  return { version: 1, filters }
}

/**
 * Drop applied multi-select selections on declared descendants of
 * `changedColumn` — once the parent selection changes, a child selection
 * picked under the old parent context is likely out of scope and would
 * silently AND every tile down to nothing. Required-single children are
 * kept (they cannot be cleared); their tiles show honest empty states.
 */
export function dropStaleDescendantSelections(
  filters: DashboardFilter[],
  changedColumn: string,
  declarations: ControlFilterDeclaration[],
): DashboardFilter[] {
  const descendsFromChanged = (column: string): boolean => {
    const seen = new Set([column])
    let parent = dependencyParent(declarations, column)
    while (parent !== null && !seen.has(parent)) {
      if (parent === changedColumn) {
        return true
      }
      seen.add(parent)
      parent = dependencyParent(declarations, parent)
    }
    return false
  }
  return filters.filter(
    (filter) =>
      filter.kind === 'required_single' || !descendsFromChanged(filter.column),
  )
}

export function declarationsEqual(
  left: ControlFilterDeclaration | null,
  right: ControlFilterDeclaration | null,
): boolean {
  if (left === null || right === null) {
    return left === right
  }
  return (
    left.column === right.column &&
    left.kind === right.kind &&
    left.depends_on === right.depends_on
  )
}
