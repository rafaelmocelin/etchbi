import { datasetTitle } from '@/features/datasets/datasetIndex'
import { createContext, useContext, useEffect, useState } from 'react'
import { useLocation, useMatch } from 'react-router-dom'

import { authFetch, getActiveWorkspaceId } from '@/lib/auth'
import { parseShareTokenQuery, ruleForPath } from '@/lib/routePolicy'
import {
  clearDatasetContextCache,
  getDatasetContextCache,
  type DatasetMeta,
} from '@/lib/datasetContextCache'

const cache = getDatasetContextCache()

/** @deprecated import `clearDatasetContextCache` from `@/lib/datasetContextCache`
 * directly — kept here so existing imports (this hook's own test) don't churn. */
export function _clearCache() {
  clearDatasetContextCache()
}

export interface DatasetContextValue {
  datasetId: string
  name: string
  schema_version: string
  hasDrift: boolean
  canChat: boolean
}

export type ReportDataset = DatasetMeta & { datasetId: string }

// The Report page already reads this metadata after its own access check.
// The surrounding navigation waits for that read, even with a warm cache.
export const ReportDatasetContext = createContext<
  readonly [ReportDataset | null, (dataset: ReportDataset | null) => void]
>([null, () => {}])

export function useRouteDatasetId(): string | null {
  const [report] = useContext(ReportDatasetContext)
  const match = useMatch('/datasets/:datasetId/*')
  const { pathname, search } = useLocation()
  const rule = ruleForPath(pathname)
  if (!rule?.pattern.startsWith('/datasets/:datasetId')) return null
  const id = match?.params.datasetId ?? null
  if (rule.id === 'dashboardDetail' || rule.id === 'dashboardDetailLegacy') {
    if (parseShareTokenQuery(search).kind !== 'absent' || report?.datasetId !== id) return null
  }
  return id
}

export function useDatasetContext(): DatasetContextValue | null {
  const datasetId = useRouteDatasetId()
  const [report] = useContext(ReportDatasetContext)

  const [meta, setMeta] = useState<DatasetMeta>(() => {
    if (!datasetId) return { name: '', schema_version: '', canChat: false }
    return cache.get(datasetId) ?? { name: '', schema_version: '', canChat: false }
  })
  const [hasDrift, setHasDrift] = useState(false)
  // Track the last datasetId so we can sync cache in the render phase when
  // the user navigates between datasets, avoiding setState inside an effect.
  const [lastDatasetId, setLastDatasetId] = useState(datasetId)
  if (datasetId !== lastDatasetId) {
    setLastDatasetId(datasetId)
    setMeta(
      datasetId
        ? (cache.get(datasetId) ?? { name: '', schema_version: '', canChat: false })
        : { name: '', schema_version: '', canChat: false },
    )
  }

  useEffect(() => {
    if (!datasetId) return

    if (report || cache.has(datasetId)) return

    let cancelled = false
    authFetch(`/api/workspaces/${getActiveWorkspaceId()}/datasets/${datasetId}`)
      .then(async (res) => {
        if (!res.ok) return
        const data = (await res.json()) as {
          table_name: string
          display_name?: string
          schema_version: string
          can_chat: boolean
        }
        if (cancelled) return
        const fetched: DatasetMeta = {
          name: datasetTitle(data),
          schema_version: data.schema_version,
          canChat: data.can_chat === true,
        }
        cache.set(datasetId, fetched)
        setMeta(fetched)
      })
      .catch(() => {})

    return () => {
      cancelled = true
    }
  }, [datasetId, report])

  useEffect(() => {
    if (!datasetId) return

    let cancelled = false
    authFetch(`/api/workspaces/${getActiveWorkspaceId()}/datasets/${datasetId}/drift`)
      .then(async (res) => {
        if (!res.ok || cancelled) return
        const data = (await res.json()) as {
          additive: string[]
          modifying: string[]
          destructive: string[]
        }
        if (!cancelled) {
          setHasDrift(
            data.additive.length > 0 || data.modifying.length > 0 || data.destructive.length > 0,
          )
        }
      })
      .catch(() => {})

    return () => {
      cancelled = true
    }
  }, [datasetId])

  if (!datasetId) return null
  return { datasetId, ...(report ?? meta), hasDrift }
}
