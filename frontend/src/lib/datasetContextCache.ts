// Workspace-scoped dataset metadata cache, split out of useDatasetContext.ts
// so it can be cleared from outside a React render — specifically by the
// UX-016 session-recovery coordinator (frontend/src/lib/sessionRecovery.ts),
// which must not import the hook module itself (that module imports
// `authFetch` from `@/lib/auth`, and `auth.ts` imports the recovery
// coordinator to report a dead session — importing the hook here would
// close that cycle).
export interface DatasetMeta {
  name: string
  schema_version: string
  canChat: boolean
}

const cache = new Map<string, DatasetMeta>()

export function getDatasetContextCache(): Map<string, DatasetMeta> {
  return cache
}

export function clearDatasetContextCache(): void {
  cache.clear()
}
