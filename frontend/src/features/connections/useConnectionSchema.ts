import { useEffect, useState } from 'react'

import { hasConnectionFailure } from '@/lib/connectionHealth'
import type { ConnectionSummary, RelationColumn, SchemaRelation } from './api'
import { getConnectionSchema, getRelationColumns } from './api'
import type { RelationRow } from './connectionDetail'

export interface ColumnPeekState {
  status: 'loading' | 'ready' | 'error'
  columns: RelationColumn[]
  error: string | null
}

interface Catalog {
  source: ConnectionSummary
  rows: SchemaRelation[] | null
  error: string | null
  expanded: string | null
  peeks: Record<string, ColumnPeekState>
}

function message(error: unknown) {
  return error instanceof Error ? error.message : 'Could not read the catalog.'
}

/** Keep the catalog across tab switches. A fresh detail response after a
 * test or credential change represents a different view of the database,
 * even if the connection ID, role name and health are unchanged. */
export function useConnectionSchema(source: ConnectionSummary | undefined, active: boolean) {
  const [cached, setCached] = useState<Catalog | null>(null)
  const blocked = !source || source.engine === 'file' || hasConnectionFailure(source.health)
  const current = !blocked && cached?.source === source ? cached : null

  useEffect(() => {
    if (!active || !source || blocked || current) return
    let ignore = false
    const empty = { source, expanded: null, peeks: {} }
    void getConnectionSchema(source.id).then(
      (rows) => {
        if (!ignore) setCached({ ...empty, rows: rows ?? [], error: null })
      },
      (error) => {
        if (!ignore) setCached({ ...empty, rows: null, error: message(error) })
      },
    )
    return () => { ignore = true }
  }, [active, source, blocked, current])

  function setExpanded(expanded: string | null) {
    setCached((prev) => prev && prev.source === source ? { ...prev, expanded } : prev)
  }

  function setPeek(key: string, value: ColumnPeekState) {
    setCached((prev) =>
      prev && prev.source === source ? { ...prev, peeks: { ...prev.peeks, [key]: value } } : prev,
    )
  }

  async function toggle(row: RelationRow) {
    if (!current || !source) return
    setExpanded(row.key === current.expanded ? null : row.key)
    if (row.configured || current.peeks[row.key]) return
    setPeek(row.key, { status: 'loading', columns: [], error: null })
    try {
      const columns = await getRelationColumns(source.id, row.schemaName, row.relationName)
      setPeek(row.key, { status: 'ready', columns, error: null })
    } catch (error) {
      setPeek(row.key, { status: 'error', columns: [], error: message(error) })
    }
  }

  return {
    blocked,
    relations: current?.rows ?? null,
    error: current?.error ?? null,
    peeks: current?.peeks ?? {},
    expanded: current?.expanded ?? null,
    collapse: () => setExpanded(null),
    retry: () => setCached(null),
    toggle,
  }
}
