import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import type { TimeTrendWidgetSpec } from "@/lib/widgetSpecs";
import { seriesColor } from "@/widgets/chartPalette";
import { detectGrain, formatAtGrain, formatPeriodLabel, spanYears } from "@/widgets/axisGrain";
import { versusLabel } from "@/widgets/comparisonLabel";
import { formatTimestampLikeValue } from "@/widgets/formatTimestampLikeValue";
import {
  formatAxisTick,
  formatNumber,
  isIntegerSeries,
  niceYTicks,
} from "@/widgets/formatNumber";
import { alignTrend, ownDateFor, type AlignedTrend } from "@/widgets/trendAlignment";
import { normalizeGhosts, type RenderGhost } from "@/widgets/trendGhosts";

/** The least height the chart is drawn at, in a tile or out of one; see
 * `.widget-chart-fill` in widget-tokens.css for how it takes the rest. */
const TREND_MIN_HEIGHT = 160;

export interface TimeTrendProps {
  spec: TimeTrendWidgetSpec;
  suppressTitle?: boolean;
}

interface ChartRow {
  confidence: [number, number] | null;
  [seriesKey: `series_${number}`]: number | null;
  [trueValueKey: `true_${number}`]: number | null;
  [comparisonKey: `comparison_${number}`]: number | null;
  [trueComparisonKey: `true_comparison_${number}`]: number | null;
  // The date a value belongs to when its series was lined up by position.
  [ownDateKey: `own_${number}`]: string | null;
  x: string;
}

interface RenderSeries {
  color: string;
  key: `series_${number}`;
  name: string;
  peak: number;
  points: { x: string; y: number | null; y_low?: number | null; y_high?: number | null }[];
}

function normalizeSeries(spec: TimeTrendWidgetSpec): RenderSeries[] {
  const seriesList = Array.isArray(spec.series) ? spec.series : [spec.series];
  return seriesList.map((series, index) => ({
    color: seriesColor(index, seriesList.length),
    key: `series_${index}` as const,
    name: series.name,
    peak: series.points.reduce(
      (largest, point) =>
        point.y == null ? largest : Math.max(largest, Math.abs(Number(point.y))),
      0,
    ),
    points: series.points,
  }));
}

/** Where a series sits between zero and its own peak, as a percentage. */
function indexedToPeak(value: number, peak: number): number | null {
  if (!Number.isFinite(value)) return null;
  // A flat-zero series has no peak to index against. Drawing it along the
  // baseline is the truth: there is nothing happening to show a shape of.
  if (peak <= 0) return 0;
  return (value / peak) * 100;
}

function buildChartData(
  seriesList: RenderSeries[],
  aligned: AlignedTrend,
  ghosts: RenderGhost[],
  indexed: boolean,
): ChartRow[] {
  const primaryPoints = seriesList[0]?.points ?? [];
  const primaryPeak = seriesList[0]?.peak ?? 0;
  const plot = (value: number | null, peak: number) =>
    indexed && value != null ? indexedToPeak(value, peak) : value;
  return aligned.axis.map((x, index) => {
    // The confidence band exists only for a single series, which is always
    // aligned row by row, so its row is the primary series' own point.
    const point = primaryPoints[index];
    const band =
      point && point.y_low != null && point.y_high != null
        ? ([
            // The band belongs to the primary line, so it is drawn on whatever
            // scale that line is drawn on. Left raw on a rescaled chart it
            // would sit off the axis entirely.
            plot(Number(point.y_low), primaryPeak),
            plot(Number(point.y_high), primaryPeak),
          ] as [number | null, number | null])
        : null;
    const row: ChartRow = {
      confidence:
        band && band[0] != null && band[1] != null
          ? [band[0], band[1]]
          : null,
      x,
    };
    seriesList.forEach((series, seriesIndex) => {
      const value = aligned.values[seriesIndex]?.[index] ?? null;
      // The true value travels alongside the plotted one so the tooltip can
      // report what the query returned even when the line is drawn to scale.
      row[`true_${seriesIndex}`] = value;
      row[series.key] = plot(value, series.peak);
      row[`own_${seriesIndex}`] = ownDateFor(aligned, seriesIndex, index);
    });
    // A baseline window is a different set of days, so its points align to the
    // primary axis by position — the x labels belong to the period on screen.
    ghosts.forEach((ghost, ghostIndex) => {
      const value = ghost.points[index]?.y ?? null;
      row[`true_comparison_${ghostIndex}`] = value;
      row[ghost.key] = plot(value, ghost.peak);
    });
    return row;
  });
}

function pickXTicks(data: ChartRow[]): string[] {
  if (data.length <= 6) return data.map((d) => d.x);
  const target = 5;
  const step = Math.max(1, Math.floor((data.length - 1) / (target - 1)));
  const last = data.length - 1;
  const indexes: number[] = [];
  for (let i = 0; i < data.length; i += step) indexes.push(i);
  if (indexes[indexes.length - 1] !== last) {
    // The final label is always kept. Its neighbour is dropped when the two
    // would sit closer than most of a step, so they never print over each other.
    if (last - indexes[indexes.length - 1] < step * 0.75) indexes.pop();
    indexes.push(last);
  }
  return indexes.map((i) => data[i].x);
}

interface EdgeAnchoredTickProps {
  x?: number;
  y?: number;
  index?: number;
  lastIndex: number;
  label: string;
}

/**
 * An x tick label. The first starts at the plot's left edge and the last ends at
 * its right edge, so neither overflows the chart; the rest are centred.
 */
function EdgeAnchoredTick({ x = 0, y = 0, index = 0, lastIndex, label }: EdgeAnchoredTickProps) {
  const anchor = index === 0 ? "start" : index === lastIndex ? "end" : "middle";
  return (
    <text
      className="recharts-cartesian-axis-tick-value"
      fill="var(--muted)"
      fontSize={11.5}
      textAnchor={anchor}
      x={Number(x)}
      y={Number(y)}
    >
      <tspan dy="0.71em" x={x}>
        {label}
      </tspan>
    </text>
  );
}

export function TimeTrend({ spec, suppressTitle = false }: TimeTrendProps) {
  const comparisonLabel = spec.comparison?.name ?? null;
  const seriesList = normalizeSeries(spec);
  // Series too far apart in magnitude to share a scale are drawn against their
  // own peaks, so a line in single digits keeps the shape a reader came for
  // instead of flattening onto the axis beside one in the thousands. What is
  // given up is the comparison of levels *between* lines, which is why the
  // y axis is relabelled and the legend states each peak outright.
  const indexed = spec.series_scaling === "indexed_to_peak" && seriesList.length > 1;
  const ghosts = normalizeGhosts({
    series: seriesList,
    authoredPoints: spec.comparison?.points ?? [],
    label: comparisonLabel,
  });
  // Several periods in separate columns are each empty on the others' rows;
  // lined up by position (or drawn across a gap) they are lines, not dots.
  const aligned = alignTrend(seriesList);
  const data = buildChartData(seriesList, aligned, ghosts, indexed);

  const yValues = seriesList.flatMap((series) =>
    data
      .map((row) => row[series.key])
      .filter((value): value is number => typeof value === "number"),
  );
  if (spec.source_values && yValues.length === 0) {
    return (
      <section className="widget-frame widget-frame--chart">
        {suppressTitle ? null : <h3 className="widget-title">{spec.title}</h3>}
        <p className="caption">No numeric values in this selection.</p>
      </section>
    );
  }
  const integerOnly = !indexed && isIntegerSeries(yValues) && spec.y_format !== "percent";
  const yTicks = indexed ? [0, 25, 50, 75, 100] : niceYTicks(yValues);
  const yMax = yTicks[yTicks.length - 1] ?? Math.max(...yValues, 1);
  // Ticks are read at a glance ("$1.2M"); the tooltip is where exact numbers live.
  const formatY = (value: number) =>
    indexed ? `${Math.round(value)}%` : formatAxisTick(value, spec.y_format);

  // The axis is labelled at the grain of the data: months say "June", not "Jun 1".
  const xValues = data.map((row) => row.x);
  const grain = detectGrain(xValues);
  const years = spanYears(xValues);
  const xTicks = pickXTicks(data);
  // A line broken by gaps can consist entirely of isolated points.
  const hasGaps = spec.source_values && seriesList.length === 1 && yValues.length < data.length;
  const showDots = data.length <= 12 || hasGaps;
  const hasBand = data.some((row) => row.confidence !== null);

  return (
    <section className="widget-frame widget-frame--chart">
      {suppressTitle ? null : <h3 className="widget-title">{spec.title}</h3>}
      {spec.subtitle && !suppressTitle ? (
        <p className="widget-subtitle mt-1">{spec.subtitle}</p>
      ) : null}

      {/* One quiet legend row above the chart */}
      <div
        className={`${suppressTitle ? "mt-0" : "mt-4"} widget-legend`}
      >
        {seriesList.map((series) => (
          <span className="widget-legend-item" key={series.key}>
            <span
              className="widget-key widget-key--line"
              style={{ background: series.color }}
            />
            {indexed
              ? `${series.name} (peak ${formatNumber(series.peak, spec.y_format)})`
              : series.name}
          </span>
        ))}
        {hasGaps ? <span className="widget-legend-item">Gaps show missing values</span> : null}
        {comparisonLabel ? (
          <span className="widget-legend-item">
            <span className="widget-key widget-key--line widget-key--dashed" />
            {versusLabel(comparisonLabel)}
          </span>
        ) : null}
        {hasBand ? (
          <span className="widget-legend-item">
            <span className="widget-key widget-key--band" />
            Confidence band
          </span>
        ) : null}
      </div>

      <div
        aria-label={`${spec.title} chart`}
        className="widget-chart-fill mt-3 w-full"
        role="img"
      >
        <ResponsiveContainer width="100%" height="100%" minHeight={TREND_MIN_HEIGHT}>
          <ComposedChart
            data={data}
            margin={{ top: 8, right: indexed ? 18 : 4, bottom: 4, left: 12 }}
          >
            <CartesianGrid stroke="var(--grid)" strokeDasharray="1 3" vertical={false} />
            <XAxis
              axisLine={false}
              dataKey="x"
              // The ticks are chosen by pickXTicks, so Recharts must not cull any:
              // it would drop a first label that overflows the plot's left edge.
              interval={0}
              padding={{ left: 4, right: 4 }}
              tick={({ x, y, index, payload }) => (
                <EdgeAnchoredTick
                  index={index}
                  label={formatAtGrain(String(payload.value), grain, years)}
                  lastIndex={xTicks.length - 1}
                  x={Number(x)}
                  y={Number(y)}
                />
              )}
              tickFormatter={(value) => formatAtGrain(String(value), grain, years)}
              tickLine={false}
              ticks={xTicks}
            />
            <YAxis
              allowDecimals={!integerOnly}
              axisLine={false}
              domain={[0, yMax]}
              orientation="right"
              padding={{ top: 12, bottom: 4 }}
              tick={{ fill: "var(--muted)", fontSize: 11.5 }}
              tickFormatter={formatY}
              tickLine={false}
              ticks={yTicks}
              width={indexed ? 56 : "auto"}
              // No axis titles: the card title and the legend name the measure.
              // A rescaled chart is the exception, because its numbers are a
              // position and the axis has to say of what.
              label={
                indexed
                  ? {
                      value: "% of each series' peak",
                      angle: -90,
                      position: "insideRight",
                      offset: -8,
                      style: {
                        fill: "var(--muted)",
                        fontSize: 11.5,
                        fontWeight: 500,
                        textAnchor: "middle",
                      },
                    }
                  : undefined
              }
            />
            <ReferenceLine stroke="var(--ink)" y={0} />
            <Tooltip
              wrapperClassName="widget-tooltip"
              formatter={(value, name, item) => {
                // On a rescaled chart the plotted number is a position, not an
                // answer. The tooltip is where the real value has to be, so a
                // reader is never left with a percentage of something unstated.
                // Every plotted key — each line and each baseline — carries its
                // own true value, so none of them reports a position instead.
                const payload = (item as { payload?: Record<string, unknown> })
                  ?.payload;
                const dataKey = String(
                  (item as { dataKey?: unknown })?.dataKey ?? '',
                );
                // `series_0` → `true_0`; `comparison_0` → `true_comparison_0`.
                const trueKey = `true_${dataKey.replace(/^series_/, '')}`;
                const trueValue =
                  indexed && dataKey ? (payload?.[trueKey] ?? value) : value;
                // A series lined up by position is on its own dates, not the
                // axis's: say which one this value belongs to.
                const own = payload?.[`own_${dataKey.replace(/^series_/, '')}`];
                const label =
                  typeof own === 'string'
                    ? `${String(name ?? '')}, ${formatTimestampLikeValue(own)}`
                    : String(name ?? '');
                return [
                  formatNumber(
                    typeof trueValue === 'number'
                      ? trueValue
                      : Number(trueValue ?? 0),
                    spec.y_format,
                  ),
                  label,
                ];
              }}
              labelFormatter={(value) => formatPeriodLabel(String(value), grain)}
            />
            {/* The band is drawn first, so the lines sit on top. It is not in the tooltip: it has no single value. */}
            {hasBand ? (
              <Area
                activeDot={false}
                dataKey="confidence"
                fill="var(--series-band)"
                fillOpacity={1}
                isAnimationActive={false}
                stroke="none"
                tooltipType="none"
                type="monotone"
              />
            ) : null}
            {ghosts.map((ghost) => (
              <Line
                dataKey={ghost.key}
                dot={false}
                isAnimationActive={false}
                key={ghost.key}
                name={ghost.name}
                stroke={ghost.color}
                strokeDasharray="6 4"
                strokeWidth={1.25}
                type="monotone"
              />
            ))}
            {seriesList.map((series) => (
              <Line
                activeDot={{ r: 5, strokeWidth: 0 }}
                dataKey={series.key}
                dot={
                  showDots
                    ? { r: 3, fill: series.color, stroke: series.color }
                    : false
                }
                isAnimationActive={false}
                connectNulls={aligned.connectNulls}
                key={series.key}
                name={series.name}
                stroke={series.color}
                strokeWidth={2}
                type="linear"
              />
            ))}
          </ComposedChart>
        </ResponsiveContainer>
      </div>
    </section>
  );
}
