import type { TilePreview } from './api'

/**
 * Mini layout preview for a report card (dashboards list redesign, option 1a).
 * Renders up to four tiles as an abstract 2-column grid — never fabricated
 * numeric values, just shape-of-the-widget graphics keyed off `kind`.
 */

interface DashboardThumbProps {
  tilePreviews: TilePreview[]
  tileCount: number
}

// Sparkline path lifted from the design comp (dashboards-panel-redesign.dc.html,
// report-card 1) — hand-drawn for visual fidelity, not real data.
const SPARKLINE_FILL_PATH =
  'M0,20 C26,16 44,17 66,12 C92,7 110,9 140,6 C172,3 196,5 220,2 L220,26 L0,26 Z'
const SPARKLINE_STROKE_PATH =
  'M0,20 C26,16 44,17 66,12 C92,7 110,9 140,6 C172,3 196,5 220,2'

const BREAKDOWN_BAR_WIDTHS = [100, 62, 41, 23]
const ROW_LINE_WIDTHS = [92, 68, 48]
const PROSE_LINE_WIDTHS = [100, 85, 60]

function TileGraphic({ kind }: { kind: string | null }) {
  switch (kind) {
    case 'single_number':
      return (
        <div className="dl-thumb-number" />
      )
    case 'time_trend':
      return (
        <svg
          width="100%"
          height="26"
          viewBox="0 0 220 26"
          preserveAspectRatio="none"
          aria-hidden="true"
          // Let the sparkline compress inside a short thumb row rather than
          // overflow-clipping (preserveAspectRatio=none keeps it stretchy).
          style={{ flexShrink: 1, minHeight: 8 }}
        >
          <path d={SPARKLINE_FILL_PATH} className="dl-thumb-sparkline-fill" />
          <path
            d={SPARKLINE_STROKE_PATH}
            fill="none"
            className="dl-thumb-sparkline-stroke"
            strokeWidth="1.6"
          />
        </svg>
      )
    case 'ranked_breakdown':
      return (
        <>
          {BREAKDOWN_BAR_WIDTHS.map((width, i) => (
            <div className="dl-bar" key={i}>
              <i style={{ width: `${width}%` }} />
            </div>
          ))}
        </>
      )
    case 'tabular':
    case 'pivot_table':
      return (
        <>
          {ROW_LINE_WIDTHS.map((width, i) => (
            <div key={i} className="dl-thumb-row-line" style={{ width: `${width}%` }} />
          ))}
        </>
      )
    case 'prose':
      return (
        <>
          {PROSE_LINE_WIDTHS.map((width, i) => (
            <div key={i} className="dl-thumb-prose-line" style={{ width: `${width}%` }} />
          ))}
        </>
      )
    case 'section_heading':
    default:
      return null
  }
}

export function DashboardThumb({ tilePreviews, tileCount }: DashboardThumbProps) {
  if (tileCount === 0) {
    return (
      <div className="dl-thumb" style={{ gridTemplateColumns: '1fr' }}>
        <div className="dl-w dl-w--empty">
          <span className="dl-wlabel dl-wlabel--empty">
            Empty
          </span>
        </div>
      </div>
    )
  }

  const sorted = [...tilePreviews].sort((a, b) => a.y - b.y || a.x - b.x)
  const visible = sorted.slice(0, 4)

  if (visible.length === 0) {
    // tile_previews wasn't populated (older row) but we know tiles exist —
    // render neutral filler blocks rather than fabricating content.
    const count = Math.min(tileCount, 4)
    return (
      <div className="dl-thumb" style={{ gridTemplateColumns: '1fr 1fr' }}>
        {Array.from({ length: count }).map((_, i) => (
          <div key={i} className="dl-w dl-w--filler" />
        ))}
      </div>
    )
  }

  return (
    <div className="dl-thumb" style={{ gridTemplateColumns: '1fr 1fr', gridAutoRows: '1fr' }}>
      {visible.map((tile, i) => (
        <div
          key={i}
          className="dl-w"
          style={tile.w >= 7 ? { gridColumn: '1 / -1' } : undefined}
        >
          {tile.title && <span className="dl-wlabel">{tile.title}</span>}
          <TileGraphic kind={tile.kind} />
        </div>
      ))}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Compact 36px draft thumbnail — abstract 2×2 block grid, no widget kinds.
// ---------------------------------------------------------------------------

const DRAFT_BLOCK_COUNT = 4

export function DraftThumb({ tilePreviews, tileCount }: DashboardThumbProps) {
  if (tileCount === 0) {
    return (
      <div className="dl-draft-thumb">
        <span className="dl-draft-block dl-draft-block--empty dl-draft-block--wide" />
      </div>
    )
  }

  const sorted = [...tilePreviews].sort((a, b) => a.y - b.y || a.x - b.x)
  const visible = sorted.slice(0, 4)
  const blocks: Pick<TilePreview, 'w'>[] =
    visible.length > 0 ? visible : Array.from({ length: Math.min(tileCount, 4) }, () => ({ w: 1 }))

  return (
    <div className="dl-draft-thumb">
      {blocks.map((tile, i) => (
        <span
          key={i}
          className={`dl-draft-block dl-draft-block--${i % DRAFT_BLOCK_COUNT}${tile.w >= 7 ? ' dl-draft-block--wide' : ''}`}
        />
      ))}
    </div>
  )
}
