import type { SingleNumberWidgetSpec } from "@/lib/widgetSpecs";
import { deltaTone } from "@/widgets/chartPalette";
import { cardValueSize, stripGridTemplate } from "@/widgets/cardStrip";
import { versusLabel } from "@/widgets/comparisonLabel";
import {
  formatChange,
  formatCompact,
  formatMeasureDisplay,
  formatNumber,
  readMeasure,
} from "@/widgets/formatNumber";

export interface SingleNumberProps {
  spec: SingleNumberWidgetSpec;
  suppressTitle?: boolean;
}

interface ResolvedComparison {
  direction: "up" | "down";
  delta: string;
  label: string;
  baseline_value?: string;
  baseline?: number | null;
}

/** What one card draws: the headline card and every strip card are the same thing. */
interface CardProps {
  /** The measure's name, drawn above the value; omitted when the tile carries it. */
  label: string | null;
  value: string;
  format?: SingleNumberWidgetSpec["format"];
  sourceValues?: boolean | null;
  comparison: ResolvedComparison | null;
  goodDirection: "up" | "down";
  /**
   * A lone card is drawn large under its title; a strip's headline card
   * smaller, under a quiet name; the strip's other cards smaller still, so a
   * row of five fits a tile.
   */
  variant: "single" | "strip" | "stripMore";
}

/** Room either side of the line, so the end dot and the stroke caps are not clipped. */
const SPARK_INSET = 4;

function Sparkline({ points }: { points: number[] }) {
  const w = 280;
  const h = 48;
  const max = Math.max(...points);
  const min = Math.min(...points);
  const span = max - min || 1;
  const step = w / Math.max(1, points.length - 1);

  const coords = points.map((p, i) => {
    const x = i * step;
    const y = h - ((p - min) / span) * (h - 6) - 3;
    return [x, y] as const;
  });

  const linePath = coords
    .map(([x, y], i) => (i === 0 ? `M${x},${y}` : `L${x},${y}`))
    .join(" ");
  const fillPath = `${linePath} L${w},${h} L0,${h} Z`;
  const last = coords[coords.length - 1];

  return (
    <svg
      aria-hidden="true"
      className="mt-3 block w-full"
      height={h}
      preserveAspectRatio="none"
      viewBox={`${-SPARK_INSET} 0 ${w + 2 * SPARK_INSET} ${h}`}
    >
      <defs>
        <linearGradient id="sn-spark-fill" x1="0" x2="0" y1="0" y2="1">
          <stop className="widget-spark-fill" offset="0" stopOpacity="0.08" />
          <stop className="widget-spark-fill" offset="1" stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={fillPath} fill="url(#sn-spark-fill)" />
      <path className="widget-spark-line" d={linePath} />
      {last ? <circle className="widget-spark-dot" cx={last[0]} cy={last[1]} r={3} /> : null}
    </svg>
  );
}

/** "vs July $3.83M". */
function versusLine(label: string, baseline: string): string {
  return `${versusLabel(label)} ${baseline}`;
}

function NumberCard({
  label,
  value,
  format,
  sourceValues,
  comparison,
  goodDirection,
  variant,
}: CardProps) {
  const isGoodChange = comparison?.direction === goodDirection;
  // Good and bad follow good_direction, never the arrow: a rising cost is bad.
  const tone = deltaTone(isGoodChange);
  const directionColor = tone.fg;

  // The card is read at a glance ("$4.94M"); the exact value is one hover away.
  const read = readMeasure(value, format);
  const shownValue = read
    ? formatCompact(read.number, read.format, sourceValues)
    : formatMeasureDisplay(value, format ?? undefined);
  const exactValue = formatMeasureDisplay(value, format ?? undefined);

  // A comparison that carries its baseline is drawn as the change plus what it
  // was compared with. One without (a spec older than `baseline`) keeps its pill.
  const baseline = comparison?.baseline ?? null;
  const change =
    comparison && read && baseline !== null
      ? formatChange(read.number, baseline, read.format)
      : null;

  return (
    // A container of its own, so the value is sized from the card's width.
    <div className="min-w-0" style={{ containerType: "inline-size" }}>
      {label ? (
        <h3
          className={
            variant !== "single"
              ? "widget-card-label"
              : "widget-card-label widget-card-label--single"
          }
          data-testid="single-number-label"
        >
          {label}
        </h3>
      ) : null}

      <div
        className={`${label ? (variant !== "single" ? "mt-2" : "mt-4") : "mt-0"} flex flex-wrap items-end gap-3`}
      >
        <p
          className="widget-figure figures"
          data-variant={variant}
          style={{ fontSize: cardValueSize(variant) }}
          title={exactValue}
        >
          {shownValue}
        </p>
        {comparison && !change && comparison.delta ? (
          <span
            className="widget-delta widget-delta--single figures"
            style={{ background: tone.bg, color: tone.fg }}
          >
            <span
              aria-hidden="true"
              className={`widget-arrow widget-arrow--${comparison.direction}`}
            />
            {comparison.delta}
          </span>
        ) : null}
      </div>

      {comparison && change && read ? (
        <>
          <p
            className={`widget-change mt-2 figures ${variant === "stripMore" ? "text-[length:var(--text-delta-compact)]" : "text-[length:var(--text-delta)]"}`}
            data-testid="single-number-change"
            style={{ color: directionColor }}
          >
            {change.relative ? `${change.absolute} (${change.relative})` : change.absolute}
          </p>
          <p
            className="widget-versus mt-0.5 figures"
            data-testid="single-number-versus"
            title={formatNumber(baseline as number, read.format)}
          >
            {versusLine(comparison.label, formatCompact(baseline as number, read.format))}
          </p>
        </>
      ) : comparison && (comparison.baseline_value || comparison.delta) ? (
        <p className="widget-card-note mt-1.5">
          {comparison.baseline_value
            ? `vs. ${comparison.baseline_value} · ${comparison.label}`
            : comparison.label}
        </p>
      ) : null}
    </div>
  );
}

export function SingleNumber({ spec, suppressTitle = false }: SingleNumberProps) {
  const goodDirection = spec.good_direction ?? "up";
  const strip = spec.cards ?? [];

  return (
    <section className="widget-frame">
      {strip.length === 0 ? (
        <NumberCard
          comparison={spec.comparison ?? null}
          format={spec.format}
          sourceValues={spec.source_values}
          goodDirection={goodDirection}
          label={suppressTitle ? null : spec.label}
          value={spec.value}
          variant="single"
        />
      ) : (
        // A strip: every card is named by its own measure, so the names stay
        // even where the tile header carries the view's title.
        <div
          className="grid gap-x-4 gap-y-5"
          data-testid="single-number-strip"
          style={{
            gridTemplateColumns: stripGridTemplate(),
          }}
        >
          <NumberCard
            comparison={spec.comparison ?? null}
            format={spec.format}
            sourceValues={spec.source_values}
            goodDirection={goodDirection}
            label={spec.label}
            value={spec.value}
            variant="strip"
          />
          {strip.map((card) => (
            <NumberCard
              comparison={card.comparison ?? null}
              format={card.format}
              sourceValues={spec.source_values}
              goodDirection={goodDirection}
              key={card.value_key}
              label={card.label}
              value={card.value}
              variant="stripMore"
            />
          ))}
        </div>
      )}

      {spec.sparkline ? <Sparkline points={spec.sparkline.points} /> : null}

      {spec.meta && (spec.meta.source || spec.meta.freshness) ? (
        <div
          className="widget-meta"
        >
          <span>{spec.meta.freshness ?? ""}</span>
          {spec.meta.source ? (
            <span>
              <strong>{spec.meta.source}</strong>
            </span>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
