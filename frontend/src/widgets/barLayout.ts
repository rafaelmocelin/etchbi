import type { RankedBreakdownWidgetSpec } from "@/lib/widgetSpecs";
import { detectGrain, formatAtGrain, spanYears } from "@/widgets/axisGrain";
import { formatCompact, formatNumber, type MeasureFormat } from "@/widgets/formatNumber";

/**
 * Everything a ranked breakdown decides before it draws: which kind of bars
 * these are, the scale they share, where each bar and marker sits, and what
 * the numbers beside them say. Pure, so the renderer holds no rules.
 *
 *  - `magnitude`: bars grow from zero, scaled to the largest value.
 *  - `share`: a rate (percent format, every value within 0-1) on a 0-100% track.
 *  - `diverging`: any negative value, so bars grow left or right of a zero line.
 */
export type BarMode = "magnitude" | "share" | "diverging";

export interface BarItemLike {
  label: string;
  value?: number | null;
  series?: { value: number }[] | null;
  baseline?: number | null;
  detail?: number | null;
}

type BarSpecLike = Pick<
  RankedBreakdownWidgetSpec,
  "value_format" | "detail_format" | "source_values"
> & { items: BarItemLike[] };

export interface BarExtent {
  min: number;
  max: number;
}

export interface BarGeometry {
  /** Where the bar starts, as a percentage of the track. */
  left: number;
  /** How wide it is, as a percentage of the track; zero for a zero value. */
  width: number;
}

function valuesOf(item: BarItemLike): number[] {
  if (item.series) return item.series.map((s) => s.value);
  return item.value == null ? [] : [item.value];
}

export function barMode(spec: BarSpecLike): BarMode {
  const values = spec.items.flatMap(valuesOf).filter(Number.isFinite);
  if (values.some((value) => value < 0)) return "diverging";
  if (
    spec.value_format === "percent" &&
    values.length > 0 &&
    values.every((value) => value >= 0 && value <= 1)
  ) {
    return "share";
  }
  return "magnitude";
}

/**
 * The domain every bar and marker is placed in. A comparison beyond every
 * value widens it, so a marker is never off the track.
 */
export function barExtent(items: BarItemLike[], mode: BarMode): BarExtent {
  if (mode === "share") return { min: 0, max: 1 };
  const numbers = items
    .flatMap((item) => [
      ...valuesOf(item),
      ...(item.baseline == null ? [] : [item.baseline]),
    ])
    .filter(Number.isFinite);
  const max = Math.max(0, ...numbers);
  const min = mode === "diverging" ? Math.min(0, ...numbers) : 0;
  // Nothing but zeros: any positive span keeps the arithmetic defined.
  return max === min ? { min, max: min + 1 } : { min, max };
}

function position(value: number, extent: BarExtent): number {
  const span = extent.max - extent.min;
  return Math.min(1, Math.max(0, (value - extent.min) / span));
}

/** Where the zero line sits, as a percentage of the track. */
export function zeroPosition(extent: BarExtent): number {
  return position(0, extent) * 100;
}

/** The bar from the zero line to `value`. */
export function barGeometry(value: number, extent: BarExtent): BarGeometry {
  const zero = position(0, extent);
  const end = position(value, extent);
  return { left: Math.min(zero, end) * 100, width: Math.abs(end - zero) * 100 };
}

/** Where a comparison's tick sits, as a percentage of the track. */
export function markerPosition(baseline: number, extent: BarExtent): number {
  return position(baseline, extent) * 100;
}

/**
 * How a comparison is drawn. Bars that grow from zero (magnitude, share) show
 * the previous period as a second, thinner bar under each bar; a diverging
 * chart keeps its tick, since a second bar around a zero line reads as a gap.
 * Multi-series charts and rows without a baseline draw no comparison.
 */
export type ComparisonStyle = "bars" | "ticks";

export function comparisonStyle(
  spec: { comparison?: { name: string } | null; items: BarItemLike[] },
  mode: BarMode,
): ComparisonStyle | null {
  if (spec.comparison == null) return null;
  if (spec.items.some((item) => item.series != null)) return null;
  if (!spec.items.some((item) => item.baseline != null)) return null;
  return mode === "diverging" ? "ticks" : "bars";
}

/** The previous period's bar under a row, on the bars' own scale and track. */
export interface ComparisonBar extends BarGeometry {
  /** The value written beside the bar: "$536K". */
  text: string;
  /** The hover text: "July: $536K". */
  title: string;
}

export function comparisonBar(
  name: string,
  baseline: number,
  format: MeasureFormat | null | undefined,
  extent: BarExtent,
  mode: BarMode,
): ComparisonBar {
  const text = valueText(baseline, format, mode);
  return { ...barGeometry(baseline, extent), text, title: `${name}: ${text}` };
}

/** The two swatches above compared bars: the measure and what it is compared with. */
export interface ComparisonLegend {
  measure: string;
  comparison: string;
}

export function comparisonLegend(
  spec: { x_label?: string | null; comparison?: { name: string } | null; items: BarItemLike[] },
  mode: BarMode,
): ComparisonLegend | null {
  if (comparisonStyle(spec, mode) !== "bars" || spec.comparison == null) return null;
  return {
    measure: spec.x_label?.trim() || "Current",
    comparison: capitalized(spec.comparison.name.trim().replace(/^vs\.?\s+/i, "")),
  };
}

/** The text with a capital first letter, as the measure beside it is written. */
function capitalized(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

// ─── Row height ─────────────────────────────────────────────────────────────

/** The label-and-value line above a row's bar (its tallest part is the delta pill). */
export const BAR_LABEL_LINE = 20;
/** The space between that line and the bar, and between a row's stacked tracks. */
export const BAR_TRACK_GAP = 4;
/** One bar track: a single-series bar, a grouped-bar track, the previous period's bar. */
export const BAR_TRACK_HEIGHT = 10;
export const BAR_GROUPED_TRACK_HEIGHT = 6;
export const COMPARISON_BAR_HEIGHT = 5;
/** The previous period's value, written under its bar. */
const COMPARISON_VALUE_GAP = 2;
const COMPARISON_VALUE_LINE = 14;

/**
 * How tall a row is: its label line, its tracks, and, when it is compared, the
 * previous period's bar and its value under them. A row is always at least
 * this tall wherever it sits, so a tile that is shorter than its rows scrolls
 * them instead of squeezing one onto the next.
 */
export function barRowHeight(row: { tracks: number; grouped: boolean; compared: boolean }): number {
  const track = row.grouped ? BAR_GROUPED_TRACK_HEIGHT : BAR_TRACK_HEIGHT;
  const tracks = Math.max(1, row.tracks);
  let height = BAR_LABEL_LINE + BAR_TRACK_GAP + tracks * track + (tracks - 1) * BAR_TRACK_GAP;
  if (row.compared) {
    height +=
      BAR_TRACK_GAP + COMPARISON_BAR_HEIGHT + COMPARISON_VALUE_GAP + COMPARISON_VALUE_LINE;
  }
  return height;
}

export type DetailTone = "positive" | "negative" | "neutral";

/**
 * How a signed detail (a change) is coloured: sage up, crimson down, neutral at
 * zero. A detail that is not a change (a count) has no tone.
 */
export function detailTone(detail: number | null | undefined, signedDetail: boolean): DetailTone | null {
  if (!signedDetail || detail == null || !Number.isFinite(detail)) return null;
  if (detail > 0) return "positive";
  return detail < 0 ? "negative" : "neutral";
}

// ─── Text ───────────────────────────────────────────────────────────────────

/** Counts and money are written exactly below this size and compactly above it. */
const EXACT_BELOW = 10_000;

function signed(value: number, body: string): string {
  return value > 0 ? `+${body}` : body;
}

/**
 * A bar's value. In a diverging chart it is a change or a gap, so it carries
 * its sign. The unit is what the spec says: `percent` always reads "%" (a share
 * or a relative change) and `points` always reads "pts" (a difference of two
 * rates); nothing here guesses one from the other.
 */
export function valueText(
  value: number,
  format: MeasureFormat | null | undefined,
  mode: BarMode,
  sourceValues?: boolean | null,
): string {
  if (!Number.isFinite(value)) return "—";
  const text = formatCompact(value, format, sourceValues);
  // Points are a difference, so they are signed in any chart.
  return format === "points" || mode !== "diverging" ? text : signed(value, text);
}

/** Whether a column of values needs its positives marked: it holds a negative. */
export function detailsAreSigned(items: BarItemLike[]): boolean {
  return items.some((item) => item.detail != null && item.detail < 0);
}

/**
 * The column shown after a bar's value: a change ("+22.9%", "+333") or a
 * count ("4,989"). A "+" appears on positives only where the column holds a
 * negative too, since nothing else says it is a change.
 */
export function detailText(
  detail: number,
  format: MeasureFormat | null | undefined,
  sign: boolean,
  full = false,
): string {
  if (!Number.isFinite(detail)) return "—";
  if (full) {
    const body = formatNumber(detail, format === "compact" ? "number" : format);
    return sign && format !== "points" ? signed(detail, body) : body;
  }
  if (format === "points") return formatCompact(detail, format);
  const body =
    format === "percent" || Math.abs(detail) >= EXACT_BELOW
      ? formatCompact(detail, format)
      : formatNumber(detail, format === "currency" ? "currency" : "number");
  return sign ? signed(detail, body) : body;
}

/** A row's value and, when it has one, its detail, as separate texts. */
export function rowParts(
  item: BarItemLike,
  spec: BarSpecLike,
  mode: BarMode,
  sign: boolean,
): { value: string; detail: string | null } {
  return {
    value: item.value == null
      ? "Missing"
      : valueText(item.value, spec.value_format, mode, spec.source_values),
    detail:
      item.detail == null ? null : detailText(item.detail, spec.detail_format, sign),
  };
}

/** "$659K · +22.9%": the value, then its detail when the row has one. */
export function rowText(
  item: BarItemLike,
  spec: BarSpecLike,
  mode: BarMode,
  sign: boolean,
): string {
  const { value, detail } = rowParts(item, spec, mode, sign);
  return detail == null ? value : `${value} · ${detail}`;
}

/** The hover text of a diverging chart's comparison tick: "July: $536K". */
export function markerTitle(
  name: string,
  baseline: number,
  format: MeasureFormat | null | undefined,
  mode: BarMode,
): string {
  return `${name}: ${valueText(baseline, format, mode)}`;
}

/**
 * Labels as the reader should see them. Dates read at their grain (a week is
 * "Aug 3", a month "June"); anything else is shown as the query returned it.
 */
export function barLabels(labels: string[]): string[] {
  const grain = detectGrain(labels);
  if (grain === "category") return labels;
  const years = spanYears(labels);
  return labels.map((label) => formatAtGrain(label, grain, years));
}
