// A Scope marker (CONTEXT.md): a quiet, per-tile indicator shown ONLY when a
// tile diverges from the global Control bar — `not_affected` (the tile ignores
// the active filter, e.g. it has no date column) or `failed` (the filter
// errored on this tile). The Control bar is the single source of truth for the
// active scope, so a tile never restates a filter it is honoring (no redundant
// "Last 30 days" pill on every tile). See slice #243 / ADR 0010 work.
export type TileFilterPillState =
  | {
      tone: 'failed'
      label: string
    }
  | {
      tone: 'not_affected'
      label: string
    }

interface TileFilterPillProps {
  scope: TileFilterPillState
}

export function TileFilterPill({ scope }: TileFilterPillProps) {
  const isFailed = scope.tone === 'failed'

  return (
    <span className="report-tile-filter-pill" data-tone={isFailed ? 'warning' : 'neutral'}>
      <span aria-hidden="true" className="report-tile-filter-mark">
        {isFailed ? '!' : '○'}
      </span>
      <span className="report-tile-filter-label">
        {scope.label}
      </span>
    </span>
  )
}
