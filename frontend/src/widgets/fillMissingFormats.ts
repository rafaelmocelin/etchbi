import type { NumberFormat, TabularColumn } from "@/lib/widgetSpecs";
import { parseMeasureNumber } from "@/widgets/formatNumber";

const RATE_NAME =
  /(?:^|_)(rate|pct|percent|percentage|cvr|ctr|conv|conversion)(?:_|$)|_rate$|_pct$|rate_|percent_/i;
const RATIO_NAME =
  /(?:^|_)(ratio|c2d|per|avg|average|mean|index)(?:_|$)|_per_|_ratio$|\//i;
const CURRENCY_NAME =
  /(?:^|_)(revenue|spend|cost|price|usd|ggr|ngr|sales|payout|dollar|currency|amount)(?:_|$)/i;

const GAP_FORMATS = new Set<NumberFormat>(["percent", "currency"]);
const UNIT_FORMATS = new Set<string>(["percent", "currency", "compact", "points"]);

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function widgetFamily(spec: Record<string, unknown>): string {
  return String(spec.widget ?? "").split("@")[0] ?? "";
}

function formatBlocksFill(value: unknown): boolean {
  return typeof value === "string" && UNIT_FORMATS.has(value);
}

function numericFromUnknown(value: unknown): number[] {
  if (typeof value === "number" && Number.isFinite(value)) return [value];
  if (typeof value === "string") {
    const parsed = parseMeasureNumber(value);
    return parsed == null ? [] : [parsed];
  }
  return [];
}

function allIntegral(values: number[]): boolean {
  return values.length > 0 && values.every((value) => Number.isInteger(value));
}

function resolvedGapFormat(key: string, values: number[]): NumberFormat | null {
  if (
    (RATE_NAME.test(key) || RATIO_NAME.test(key)) &&
    values.length > 0 &&
    values.every((value) => value >= -1 && value <= 1) &&
    !allIntegral(values)
  ) {
    return "percent";
  }
  if (CURRENCY_NAME.test(key) && values.length > 0) {
    return "currency";
  }
  return null;
}

function rowValues(rows: unknown, key: string): number[] {
  if (!Array.isArray(rows)) return [];
  const out: number[] = [];
  for (const row of rows) {
    if (!isRecord(row)) continue;
    const cells = row.cells;
    const raw =
      isRecord(cells) && key in cells ? cells[key] : row[key];
    out.push(...numericFromUnknown(raw));
  }
  return out;
}

/** Fill omitted table formats so a stored chat widget does not print `0.0134`. */
export function fillMissingTabularFormats(
  columns: TabularColumn[],
  rows: Array<Record<string, unknown>>,
): TabularColumn[] {
  return columns.map((column) => {
    if (formatBlocksFill(column.format)) return column;
    const format = resolvedGapFormat(column.key, rowValues(rows, column.key));
    if (!format || !GAP_FORMATS.has(format)) return column;
    return { ...column, format };
  });
}

function fillKpi(spec: Record<string, unknown>): Record<string, unknown> {
  if (formatBlocksFill(spec.format)) return spec;
  const key = spec.value_key;
  if (typeof key !== "string" || !key) return spec;
  const values = numericFromUnknown(spec.value);
  const format = resolvedGapFormat(key, values);
  if (!format) return spec;
  return { ...spec, format };
}

function trendSeriesList(series: unknown): Record<string, unknown>[] {
  if (Array.isArray(series)) {
    return series.filter(isRecord);
  }
  return isRecord(series) ? [series] : [];
}

function fillTrend(spec: Record<string, unknown>): Record<string, unknown> {
  if (formatBlocksFill(spec.y_format)) return spec;
  const resolved: NumberFormat[] = [];
  for (const series of trendSeriesList(spec.series)) {
    const key = series.value_key;
    if (typeof key !== "string" || !key) return spec;
    const points = Array.isArray(series.points) ? series.points : [];
    const values = points.flatMap((point) =>
      isRecord(point) ? numericFromUnknown(point.y) : [],
    );
    const format = resolvedGapFormat(key, values);
    if (!format) return spec;
    resolved.push(format);
  }
  if (resolved.length === 0 || new Set(resolved).size !== 1) return spec;
  return { ...spec, y_format: resolved[0] };
}

function fillBreakdown(spec: Record<string, unknown>): Record<string, unknown> {
  if (formatBlocksFill(spec.value_format)) return spec;
  const items = Array.isArray(spec.items) ? spec.items.filter(isRecord) : [];
  const nested = items[0] && Array.isArray(items[0].series) ? items[0].series : null;
  if (nested) {
    const resolved: NumberFormat[] = [];
    for (const entry of nested) {
      if (!isRecord(entry)) return spec;
      const key = entry.value_key;
      if (typeof key !== "string" || !key) return spec;
      const name = entry.name;
      const values = items.flatMap((item) => {
        const series = Array.isArray(item.series) ? item.series : [];
        return series.flatMap((candidate) =>
          isRecord(candidate) && candidate.name === name
            ? numericFromUnknown(candidate.value)
            : [],
        );
      });
      const format = resolvedGapFormat(key, values);
      if (!format) return spec;
      resolved.push(format);
    }
    if (resolved.length === 0 || new Set(resolved).size !== 1) return spec;
    return { ...spec, value_format: resolved[0] };
  }
  const key = spec.value_key;
  if (typeof key !== "string" || !key) return spec;
  const values = items.flatMap((item) => numericFromUnknown(item.value));
  const format = resolvedGapFormat(key, values);
  if (!format) return spec;
  return { ...spec, value_format: format };
}

function fillColumns(
  spec: Record<string, unknown>,
): Record<string, unknown> {
  const columns = spec.columns;
  const rows = spec.rows;
  if (!Array.isArray(columns) || !Array.isArray(rows)) return spec;
  let changed = false;
  const rewritten = columns.map((column) => {
    if (!isRecord(column)) return column;
    if (formatBlocksFill(column.format)) return column;
    const key = column.key;
    if (typeof key !== "string" || !key) return column;
    const format = resolvedGapFormat(key, rowValues(rows, key));
    if (!format) return column;
    changed = true;
    return { ...column, format };
  });
  return changed ? { ...spec, columns: rewritten } : spec;
}

/**
 * Fill omitted percent/currency formats on every data-bearing widget family.
 *
 * Chat cards, pin previews, and dashboard tiles all render through
 * WidgetRenderer. Running the fill here — before Zod parse — is what makes a
 * stored `format: null` KPI, trend, breakdown, table, or pivot paint `1.34%`
 * without re-asking the model. Unit tokens (`percent`, `currency`, `compact`)
 * win; `number` may be upgraded to percent or currency when the resolver is
 * confident.
 */
export function fillMissingFormats(spec: unknown): unknown {
  if (!isRecord(spec) || spec.source_values === true) return spec;
  switch (widgetFamily(spec)) {
    case "single_number":
      return fillKpi(spec);
    case "time_trend":
      return fillTrend(spec);
    case "ranked_breakdown":
      return fillBreakdown(spec);
    case "tabular":
    case "pivot_table":
      return fillColumns(spec);
    default:
      return spec;
  }
}
