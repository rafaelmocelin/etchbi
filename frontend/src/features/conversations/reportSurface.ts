import type { DashboardLoadFailureKind } from '@/features/dashboards/loadFailure'

/**
 * Report canvas derivation — session vs saved controls, tile-menu vocabulary,
 * and conflict copy. I/O-free so the page can stay presentational.
 *
 * Named `reportSurface` rather than `reportCanvas` so it does not collide
 * with `ReportCanvas.tsx` on a case-insensitive filesystem.
 */

export const REVISION_CONFLICT_COPY = 'The report changed since you last saw it. Reload and retry.'

export const UPDATING_LAST_GOOD_COPY =
  'Updating — last good result stays on screen until the new one lands.'

export const HISTORY_UNAVAILABLE_COPY = 'Report loaded. Operation history could not be loaded.'

export function reportLoadFailureCopy(kind: DashboardLoadFailureKind) {
  switch (kind) {
    case 'forbidden':
      return 'You do not have access to this report.'
    case 'missing':
      return 'This report could not be found.'
    case 'invalid':
      return 'This report link is invalid.'
    case 'retryable':
      return 'We could not load this report. Try again.'
  }
}

export const REPORT_RELOAD_FAILURE_COPY =
  'Could not reload this report. Showing the version that last loaded.'

export type CanvasMenuItem = 'ask' | 'why' | 'refresh' | 'rename' | 'swap' | 'remove'

export function canvasMenuItems(canEdit: boolean): CanvasMenuItem[] {
  const items: CanvasMenuItem[] = ['ask', 'why', 'refresh']
  if (canEdit) items.push('rename', 'swap', 'remove')
  return items
}

export interface SessionControls {
  filters: ReadonlyArray<{ column: string; values: ReadonlyArray<string | null> }>
}

export interface SavedControls {
  filters: ReadonlyArray<{ column: string }>
}

export function sessionControlsDirty(session: SessionControls, saved: SavedControls): boolean {
  const savedColumns = new Set(saved.filters.map((item) => item.column))
  if (session.filters.length !== saved.filters.length) return true
  return session.filters.some((filter) => !savedColumns.has(filter.column))
}

export function updatingNote(isUpdating: boolean): string | null {
  return isUpdating ? UPDATING_LAST_GOOD_COPY : null
}

export function conflictCopy(isConflict: boolean): string | null {
  return isConflict ? REVISION_CONFLICT_COPY : null
}
