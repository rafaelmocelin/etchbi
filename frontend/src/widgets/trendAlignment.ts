/**
 * Where each series' points sit on a multi-series trend's x axis.
 *
 * Two periods side by side ("this month vs last") come back as one column per
 * period keyed by week. Each column is empty on the other period's weeks, so
 * laid out row by row neither line has two neighbours and both draw as dots.
 * Series that share (almost) no row are the same shape at different dates, so
 * they are lined up by position, the way a trend's baseline already is, and the
 * tooltip keeps each point's own date. Series that overlap keep their rows and
 * the line is drawn across a missing value.
 */

export interface TrendPoint {
  x: string
  y: number | null
}

export interface TrendSeriesInput {
  points: TrendPoint[]
}

export interface AlignedTrend {
  /** Draw across a missing value instead of breaking the line into dots. */
  connectNulls: boolean
  /** `rows`: each row is one x shared by every series. `positional`: row k is
   * every series' k-th value, each at its own date. */
  mode: 'rows' | 'positional'
  /** The x label of each row. */
  axis: string[]
  /** `values[series][row]`, null where the series has nothing on that row. */
  values: (number | null)[][]
  /** `own[series][row]`: the x the series' value on that row belongs to, null
   * where it has none. In `rows` mode it is the row's own x. */
  own: (string | null)[][]
}

/** Rows where two or more series both have a value. */
export function overlappingRows(series: TrendSeriesInput[]): number {
  const rows = Math.max(0, ...series.map((entry) => entry.points.length))
  let overlapping = 0
  for (let row = 0; row < rows; row += 1) {
    const present = series.filter((entry) => entry.points[row]?.y != null).length
    if (present >= 2) overlapping += 1
  }
  return overlapping
}

/** Series with at most one row in common are drawn side by side by position. */
export function isDisjoint(series: TrendSeriesInput[]): boolean {
  return series.length > 1 && overlappingRows(series) <= 1
}

export function alignTrend(series: TrendSeriesInput[]): AlignedTrend {
  if (isDisjoint(series)) return alignByPosition(series)
  return alignByRow(series)
}

function alignByRow(series: TrendSeriesInput[]): AlignedTrend {
  const base = longestFirst(series.map((entry) => entry.points))
  return {
    connectNulls: series.length > 1,
    mode: 'rows',
    axis: base.map((point) => point.x),
    values: series.map((entry) => base.map((_, row) => entry.points[row]?.y ?? null)),
    own: series.map((entry) =>
      base.map((_, row) => (entry.points[row]?.y != null ? base[row].x : null)),
    ),
  }
}

function alignByPosition(series: TrendSeriesInput[]): AlignedTrend {
  const compact = series.map((entry) =>
    entry.points.filter(
      (point): point is { x: string; y: number } => point.y != null,
    ),
  )
  const axisPoints = longestFirst(compact)
  return {
    connectNulls: false,
    mode: 'positional',
    axis: axisPoints.map((point) => point.x),
    values: compact.map((points) =>
      axisPoints.map((_, row) => points[row]?.y ?? null),
    ),
    own: compact.map((points) => axisPoints.map((_, row) => points[row]?.x ?? null)),
  }
}

/** The longest list, the earliest of equally long ones. */
function longestFirst<T>(lists: T[][]): T[] {
  return lists.reduce<T[]>(
    (best, list) => (list.length > best.length ? list : best),
    lists[0] ?? [],
  )
}

/**
 * The date to show beside a series' value in the tooltip, or null when the row's
 * own axis label already says it. Only positional alignment ever differs.
 */
export function ownDateFor(
  aligned: AlignedTrend,
  seriesIndex: number,
  row: number,
): string | null {
  if (aligned.mode !== 'positional') return null
  const own = aligned.own[seriesIndex]?.[row] ?? null
  return own != null && own !== aligned.axis[row] ? own : null
}
