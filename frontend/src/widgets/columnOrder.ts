/** Presentation-only column permutation. Keys must match the spec exactly. */

export function moveKey(
  keys: string[],
  fromKey: string,
  toKey: string,
): string[] {
  if (fromKey === toKey) return keys
  const from = keys.indexOf(fromKey)
  const to = keys.indexOf(toKey)
  if (from < 0 || to < 0) return keys
  const next = keys.slice()
  next.splice(from, 1)
  next.splice(to, 0, fromKey)
  return next
}

export function applyColumnOrder<T extends { key: string }>(
  columns: T[],
  orderedKeys: string[],
): T[] | null {
  if (orderedKeys.length !== columns.length) return null
  if (new Set(orderedKeys).size !== orderedKeys.length) return null
  const byKey = new Map<string, T>()
  for (const column of columns) {
    if (byKey.has(column.key)) return null
    byKey.set(column.key, column)
  }
  if (byKey.size !== orderedKeys.length) return null
  const next: T[] = []
  for (const key of orderedKeys) {
    const column = byKey.get(key)
    if (!column) return null
    next.push(column)
  }
  return next
}

export function applyColumnOrderToSpec(
  spec: Record<string, unknown>,
  orderedKeys: string[],
): Record<string, unknown> | null {
  if (!Array.isArray(spec.columns)) return null
  const columns: Array<{ key: string } & Record<string, unknown>> = []
  for (const column of spec.columns) {
    if (
      typeof column !== 'object' ||
      column === null ||
      typeof (column as { key?: unknown }).key !== 'string'
    ) {
      return null
    }
    columns.push(column as { key: string } & Record<string, unknown>)
  }
  const next = applyColumnOrder(columns, orderedKeys)
  if (!next) return null
  return { ...spec, columns: next }
}

export function isTabularSpec(
  spec: Record<string, unknown> | null | undefined,
): boolean {
  return spec?.widget === 'tabular'
}
