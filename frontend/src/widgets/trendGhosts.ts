export interface TrendGhostPoint {
  x: string
  y: number
}

/** The minimum a primary series has to tell a ghost: how tall it gets. */
export interface GhostPairingSeries {
  peak: number
}

export interface RenderGhost {
  color: string
  key: `comparison_${number}`
  name: string
  /** The peak of the series this is a baseline of — not its own. A chart that
   * draws each line against its own peak must draw a baseline against the peak
   * of the line it belongs to, or the one comparison the reader wants (this
   * period against the last) is the one the rescaling destroys. */
  peak: number
  points: TrendGhostPoint[]
}

/** The neutral tone the design system reserves for a baseline series. */
const COMPARISON_TONE = 'var(--series-comparison)'

/**
 * The baseline to draw: the spec's own authored comparison points (a baseline
 * the model froze at build time), in the neutral comparison tone, against the
 * peak of the first series. Nothing when the spec carries none.
 */
export function normalizeGhosts({
  series,
  authoredPoints,
  label,
}: {
  series: GhostPairingSeries[]
  authoredPoints: TrendGhostPoint[]
  label: string | null
}): RenderGhost[] {
  if (authoredPoints.length === 0) return []
  return [
    {
      color: COMPARISON_TONE,
      key: 'comparison_0',
      name: label ?? '',
      peak: series[0]?.peak ?? 0,
      points: authoredPoints,
    },
  ]
}
