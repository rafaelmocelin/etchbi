import type { NumberFormat } from "@/lib/widgetSpecs";

/**
 * The browser half of the shared measure-format rules.
 *
 * `shared/measure-format-fixtures.json` is the contract and
 * `__tests__/measureFormatParity.test.ts` asserts it here, exactly as
 * `backend/widgets/tests/test_measure_format_parity.py` asserts it on the
 * server. Two implementations exist because a KPI's value is rendered on the
 * server and crosses the wire as a string, while chart points, table cells and
 * pivot cells cross as raw numbers and are rendered here — so the same measure
 * reaches the reader through different code depending on the widget it lands in.
 * Before the fixture the two disagreed: a conversion rate read `0.41%` on a KPI
 * and `0.4%` in a table, and money lost a cent digit (`$30,560.5`).
 *
 * `Intl` is deliberately not the engine. Its percent style caps at one fraction
 * digit, its currency style drops a trailing zero, and neither rule can be
 * expressed as options — so the arithmetic is explicit and shared instead.
 */
export type MeasureFormat = NumberFormat | "points" | "integer" | "ratio" | "string";

/** Round half away from zero, the one rounding rule. */
function roundTo(value: number, places: number): number {
  const factor = 10 ** places;
  const scaled = Math.abs(value) * factor;
  return (Math.sign(value) * Math.round(scaled)) / factor;
}

/**
 * Grouped fixed-point text. Never exponent notation, which is how a small rate
 * once reached a tile as `1e-07`.
 */
function groupFixed(value: number, decimals: number, trim: boolean): string {
  const text = Math.abs(value).toFixed(decimals);
  const [whole, rawFraction = ""] = text.split(".");
  const fraction = trim ? rawFraction.replace(/0+$/, "") : rawFraction;
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const isZero = Number(whole) === 0 && Number(fraction || 0) === 0;
  const sign = value < 0 && !isZero ? "-" : "";
  return `${sign}${grouped}${fraction ? `.${fraction}` : ""}`;
}

/**
 * A sub-unit measure at three significant digits. A conversion rate of 0.0041
 * has to survive as `0.0041` rather than collapsing to `0.00`.
 */
function significant(value: number, digits: number): string {
  if (value === 0) return "0";
  const exponent = Math.floor(Math.log10(Math.abs(value)));
  return groupFixed(value, Math.max(0, digits - 1 - exponent), true);
}

/**
 * Two decimals, unless two decimals would round the rate away.
 *
 * A percentage reads as a percentage: a 0.83% conversion rate is `0.83%`, not
 * `0.829%` — three significant digits of a sub-unit percentage is precision the
 * underlying count does not have, and a column of them does not line up. The
 * fallback is what keeps a genuinely tiny rate honest instead of printing `0.00%`.
 */
function percentBody(scaled: number): string {
  const rounded = roundTo(scaled, 2);
  if (rounded === 0 && scaled !== 0) return significant(scaled, 3);
  return groupFixed(rounded, 2, true);
}

/**
 * A difference of two rates in percentage points: one decimal, always signed
 * (`+7.8 pts`, `-7.8 pts`, `0.0 pts`). The server writes it the same way.
 */
function pointsText(value: number): string {
  const text = Math.abs(value * 100).toFixed(1);
  const moved = Number(text) !== 0;
  const sign = moved ? (value < 0 ? "-" : "+") : "";
  return `${sign}${groupFixed(Number(text), 1, false)} pts`;
}

/** Grouped thousands, at most two decimals. Never compact, never raw. */
function plainNumber(value: number): string {
  const abs = Math.abs(value);
  if (abs > 0 && abs < 1) return significant(value, 3);
  return groupFixed(roundTo(value, 2), 2, true);
}

/** Money, with cents shown only when the rounded amount has cents. */
function currency(value: number): string {
  const cents = roundTo(value, 2);
  const sign = cents < 0 ? "-" : "";
  const magnitude = Math.abs(cents);
  return Number.isInteger(magnitude)
    ? `${sign}$${groupFixed(magnitude, 0, false)}`
    : `${sign}$${groupFixed(magnitude, 2, false)}`;
}

/** One decimal, shown as a whole number when rounding leaves nothing after it. */
function ratio(value: number): string {
  const abs = Math.abs(value);
  if (abs > 0 && abs < 1) return significant(value, 3);
  const rounded = roundTo(value, 1);
  return Number.isInteger(rounded)
    ? groupFixed(rounded, 0, false)
    : groupFixed(rounded, 1, false);
}

/** K/M/B above a thousand; below it, exactly what `number` would say. */
function compact(value: number): string {
  const abs = Math.abs(value);
  const sign = value < 0 ? "-" : "";
  const steps: [number, string][] = [
    [1_000_000_000, "B"],
    [1_000_000, "M"],
    [1_000, "K"],
  ];
  for (const [threshold, suffix] of steps) {
    if (abs >= threshold) {
      return `${sign}${groupFixed(roundTo(abs / threshold, 2), 2, true)}${suffix}`;
    }
  }
  return plainNumber(value);
}

export function formatNumber(
  value: number,
  fmt: MeasureFormat | undefined | null,
): string {
  if (!Number.isFinite(value)) return "—";

  switch (fmt) {
    case "currency":
      return currency(value);
    case "percent":
      return `${percentBody(value * 100)}%`;
    case "points":
      return pointsText(value);
    case "compact":
      return compact(value);
    case "ratio":
      return ratio(value);
    default:
      // No declared format, or one of the plain numeric tokens. A raw integer
      // measure cannot surface as "30560", and never as "30.56K".
      return plainNumber(value);
  }
}

// ─── Glance formats ─────────────────────────────────────────────────────────
//
// A number card and a chart axis are read at a glance, so they say "$4.94M",
// not "$4,942,150.43". These formats are for *display only*: the spec keeps the
// exact value, and tooltips and `title` attributes show it in full through
// `formatNumber`. Three significant digits, K/M/B above a thousand.

/** `value` rounded to three significant digits. */
function roundSignificant3(value: number): number {
  if (value === 0) return 0;
  const exponent = Math.floor(Math.log10(Math.abs(value)));
  const factor = 10 ** (exponent - 2);
  return Math.round(value / factor) * factor;
}

function trimFraction(text: string): string {
  return text.includes(".") ? text.replace(/0+$/, "").replace(/\.$/, "") : text;
}

function groupWhole(text: string): string {
  const [whole, fraction] = text.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return fraction ? `${grouped}.${fraction}` : grouped;
}

/** Three significant digits of a non-negative number, trailing zeros trimmed. */
function threeSignificant(abs: number): string {
  if (abs === 0) return "0";
  const exponent = Math.floor(Math.log10(abs));
  return groupWhole(trimFraction(abs.toFixed(Math.max(0, 2 - exponent))));
}

/** The magnitude with its K/M/B unit, to three significant digits. */
function compactMagnitude(abs: number): string {
  const rounded = roundSignificant3(abs);
  const steps: [number, string][] = [
    [1_000_000_000, "B"],
    [1_000_000, "M"],
    [1_000, "K"],
  ];
  for (const [threshold, suffix] of steps) {
    if (rounded >= threshold) {
      return `${threeSignificant(rounded / threshold)}${suffix}`;
    }
  }
  return threeSignificant(rounded);
}

/**
 * A rate as a percent: one decimal from 1% up, three significant digits below.
 * `trim` drops a trailing ".0" ("40%") for an axis tick; a value that sits
 * beside others keeps it ("68.0%" lines up with "69.2%").
 */
function compactPercent(scaled: number, trim: boolean): string {
  const abs = Math.abs(scaled);
  if (abs === 0) return trim ? "0%" : "0.0%";
  if (abs < 1) return `${threeSignificant(roundSignificant3(abs))}%`;
  const fixed = abs.toFixed(1);
  return `${groupWhole(trim ? trimFraction(fixed) : fixed)}%`;
}

/**
 * A measure at a glance: `$4.94M`, `12.7K`, `39.2%`. Display only; the exact
 * value belongs in a tooltip. A percent keeps its decimal ("68.0%") so a
 * column of them lines up. For source rates keep the precision used in
 * the table and portable Report, even on a chart or card.
 */
export function formatCompact(
  value: number,
  fmt: MeasureFormat | undefined | null,
  sourceValues?: boolean | null,
): string {
  if (sourceValues && fmt === "percent") return formatNumber(value, fmt);
  return compactMeasure(value, fmt, false);
}

function compactMeasure(
  value: number,
  fmt: MeasureFormat | undefined | null,
  trimPercent: boolean,
): string {
  if (!Number.isFinite(value)) return "—";
  const sign = value < 0 && roundSignificant3(value) !== 0 ? "-" : "";
  const abs = Math.abs(value);
  if (fmt === "points") return pointsText(value);
  if (fmt === "percent") return `${sign}${compactPercent(abs * 100, trimPercent)}`;
  if (fmt === "currency") return `${sign}$${compactMagnitude(abs)}`;
  return `${sign}${compactMagnitude(abs)}`;
}

/** A tick on a chart's value axis: the glance format, a round percent ("20%"). */
export function formatAxisTick(
  value: number,
  fmt: MeasureFormat | undefined | null,
): string {
  return compactMeasure(value, fmt, true);
}

export interface FormattedChange {
  /** The change in the measure's own unit: `+$1.11M`, `+2,246`, `+2.9 pts`. */
  absolute: string;
  /** The change as a percent of the baseline; absent for a rate (its change is
   * in points) and against a zero baseline, where it is not defined. */
  relative?: string;
}

/** Counts and money change exactly below this size and compactly above it. */
const EXACT_CHANGE_BELOW = 10_000;

function signed(negative: boolean, positive: boolean, body: string): string {
  if (negative) return `-${body}`;
  return positive ? `+${body}` : body;
}

/**
 * How `value` moved from `baseline`, in the words a card shows beside it.
 *
 * A `percent` measure is a rate: its change is in percentage points and it has
 * no relative part ("+2.9 pts"). Anything else gets the change in its own unit
 * and the percent of the baseline ("+$1.11M", "+29.1%").
 */
export function formatChange(
  value: number,
  baseline: number,
  fmt: MeasureFormat | undefined | null,
): FormattedChange {
  if (!Number.isFinite(value) || !Number.isFinite(baseline)) {
    return { absolute: "—" };
  }
  const change = value - baseline;

  if (fmt === "percent" || fmt === "points") {
    const points = Math.abs(change * 100).toFixed(1);
    const moved = Number(points) !== 0;
    return {
      absolute: `${signed(moved && change < 0, moved && change > 0, points)} pts`,
    };
  }

  const magnitude = Math.abs(change);
  const body =
    magnitude < EXACT_CHANGE_BELOW
      ? formatNumber(magnitude, fmt === "currency" ? "currency" : "number")
      : formatCompact(magnitude, fmt);
  const moved = change !== 0;
  const absolute = signed(moved && change < 0, moved && change > 0, body);
  if (baseline === 0) return { absolute };

  const relativeText = Math.abs((change / Math.abs(baseline)) * 100).toFixed(1);
  const relativeMoved = Number(relativeText) !== 0;
  return {
    absolute,
    relative: `${signed(
      relativeMoved && change < 0,
      relativeMoved && change > 0,
      relativeText,
    )}%`,
  };
}

const POINTS_UNIT = /\s*(?:pts?|pp)\s*$/i;

function inferFormatFromDisplay(value: string): MeasureFormat {
  if (POINTS_UNIT.test(value)) return "points";
  if (value.includes("%")) return "percent";
  if (/[$€£]/.test(value)) return "currency";
  return "number";
}

/**
 * Read a display string back to its number.
 *
 * The format it was *written* in is what makes re-rendering reproduce it: under
 * `percent` a `%` means the number has already been scaled by 100, so it is
 * unscaled here. Reading `0.41%` as `0.41` and re-rendering gave `41%`.
 */
export function parseMeasureNumber(
  value: string,
  fmt?: MeasureFormat,
): number | null {
  const original = value.trim();
  if (!original) return null;
  // "+7.8 pts" is a difference of rates: read back as the fraction it was.
  const points = POINTS_UNIT.test(original);
  const trimmed = points ? original.replace(POINTS_UNIT, "") : original;
  const suffixMatch = trimmed.match(/[kmb]$/i);
  const suffix = suffixMatch?.[0]?.toLowerCase() ?? "";
  const withoutSuffix = suffix ? trimmed.slice(0, -1) : trimmed;
  const stripped = withoutSuffix
    .replace(/[$€£,]/g, "")
    .replace(/%$/, "")
    .replace(/^[+]/, "")
    .replace(/^[−–—]/, "-")
    .trim();
  if (!/^-?\d+(?:\.\d+)?$/.test(stripped)) return null;
  const parsed = Number(stripped);
  if (!Number.isFinite(parsed)) return null;
  const multiplier =
    suffix === "k" ? 1_000 : suffix === "m" ? 1_000_000 : suffix === "b" ? 1_000_000_000 : 1;
  const scaled = parsed * multiplier;
  return points || (fmt === "percent" && trimmed.includes("%")) ? scaled / 100 : scaled;
}

/**
 * Format a widget display string so a raw integer ("30560") or a bare currency
 * ("$30560") cannot reach the reader unformatted.
 *
 * An authored string carrying a unit suffix ("$2.41M") passes through. Expanding
 * it would invent precision the agent never claimed — 2.41M is not 2,410,000 —
 * and the bar against abbreviated headlines is met upstream instead, by
 * rendering from the raw result value through the declared format.
 */
export function formatMeasureDisplay(
  value: string,
  fmt?: MeasureFormat,
): string {
  const trimmed = value.trim();
  if (!trimmed) return value;
  // Compact / unit suffixes that are not a trailing scientific exponent.
  if (/[A-Za-z]/.test(trimmed.replace(/[eE][+-]?\d+$/, ""))) return value;

  const resolved = fmt ?? inferFormatFromDisplay(trimmed);
  const parsed = parseMeasureNumber(trimmed, resolved);
  if (parsed == null) return value;
  return formatNumber(parsed, resolved);
}

/** A displayed measure read back to its number, with the format it is in. */
export interface ReadMeasure {
  number: number;
  format: MeasureFormat;
}

/**
 * The number behind a display string (`$4,942,150.43`, `$2.41M`, `0.41%`), or
 * null when it is not a plain measure (text with letters, an empty string).
 * The format is the declared one, else read from the string's own `$` or `%`.
 */
export function readMeasure(
  value: string,
  fmt?: MeasureFormat | null,
): ReadMeasure | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  const withoutUnit = trimmed.replace(POINTS_UNIT, "");
  if (/[A-Za-z]/.test(withoutUnit.replace(/[eE][+-]?\d+$/, "").replace(/[kmb]$/i, ""))) {
    return null;
  }
  const format = fmt ?? inferFormatFromDisplay(trimmed);
  const number = parseMeasureNumber(trimmed, format);
  return number === null ? null : { number, format };
}

export function formatMeasureValue(
  value: string | number,
  fmt?: MeasureFormat,
): string {
  if (typeof value === "number") return formatNumber(value, fmt);
  return formatMeasureDisplay(value, fmt);
}

export function isIntegerSeries(values: number[]): boolean {
  return values.every((v) => Number.isFinite(v) && Number.isInteger(v));
}

export function niceYTicks(values: number[]): number[] {
  const finite = values.filter((v) => Number.isFinite(v));
  if (finite.length === 0) return [0, 1];

  const min = Math.min(0, ...finite);
  const max = Math.max(...finite);
  const span = max - min;

  if (isIntegerSeries(finite) && max <= 10) {
    const top = Math.max(2, Math.ceil(max) + (max % 1 === 0 && max > 0 ? 1 : 0));
    const out: number[] = [];
    for (let i = Math.floor(min); i <= top; i += 1) out.push(i);
    return out;
  }

  const roughStep = span / 4;
  const magnitude = 10 ** Math.floor(Math.log10(roughStep));
  const normalized = roughStep / magnitude;
  const niceMultiplier =
    normalized < 1.5 ? 1 : normalized < 3 ? 2 : normalized < 7 ? 5 : 10;
  const step = niceMultiplier * magnitude;

  const niceMin = Math.floor(min / step) * step;
  const niceMax = Math.ceil(max / step) * step;
  const ticks: number[] = [];
  for (let v = niceMin; v <= niceMax + 1e-9; v += step) {
    ticks.push(Number(v.toFixed(10)));
  }
  return ticks;
}
