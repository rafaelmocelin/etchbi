import type { RankedBreakdownWidgetSpec } from "@/lib/widgetSpecs";
import { MULTI_SERIES_COLORS, PRIMARY_SERIES_COLOR, deltaTone } from "@/widgets/chartPalette";
import {
  barExtent,
  barGeometry,
  barLabels,
  barMode,
  barRowHeight,
  BAR_LABEL_LINE,
  BAR_TRACK_GAP,
  BAR_TRACK_HEIGHT,
  BAR_GROUPED_TRACK_HEIGHT,
  COMPARISON_BAR_HEIGHT,
  comparisonBar,
  comparisonLegend,
  comparisonStyle,
  detailTone,
  detailsAreSigned,
  markerPosition,
  markerTitle,
  rowParts,
  type DetailTone,
  zeroPosition,
  type BarExtent,
  type BarMode,
} from "@/widgets/barLayout";
import { versusLabel } from "@/widgets/comparisonLabel";
import { formatNumber } from "@/widgets/formatNumber";

export interface RankedBreakdownProps {
  spec: RankedBreakdownWidgetSpec;
  suppressTitle?: boolean;
}

const BAR_ROW_GAP = 10;

/** A signed change reads positive up and negative down; zero stays neutral. */
const TONE_COLOR: Record<DetailTone, string> = {
  positive: "var(--positive)",
  negative: "var(--negative)",
  neutral: "var(--ink-soft)",
};

/** The colour of the single-series bar that is neither highlighted nor diverging. */
const MUTED_BAR_COLOR = "var(--series-comparison)";

function DeltaPill({ direction, text }: { direction: "up" | "down"; text: string }) {
  const isUp = direction === "up";
  const tone = deltaTone(isUp);
  return (
    <span
      className="widget-delta widget-delta--compact figures"
      style={{ background: tone.bg, color: tone.fg }}
    >
      <span aria-hidden="true" className={`widget-arrow widget-arrow--${direction}`} />
      {text}
    </span>
  );
}

interface NormalizedItem {
  /** The label as the spec has it: the row's identity and the highlight match. */
  key: string;
  /** The label as the reader sees it (dates at their grain). */
  label: string;
  /** Single-series mode: one value. Multi-series mode: null. */
  value: number | null;
  /** Multi-series mode: named values. Single-series mode: null. */
  series: { name: string; value: number }[] | null;
  baseline: number | null;
  detail: number | null;
  detailText: string | null;
  delta?: { direction: "up" | "down"; text: string } | null;
}

function isMultiSeries(spec: RankedBreakdownWidgetSpec): boolean {
  return spec.items.some((item) => item.series != null);
}

/** The items in the order the spec has them: the query's order, never re-sorted. */
function normalizeItems(spec: RankedBreakdownWidgetSpec): NormalizedItem[] {
  const labels = barLabels(spec.items.map((item) => item.label));
  return spec.items.map((item, index) => ({
    key: item.label,
    label: labels[index] ?? item.label,
    value: item.value ?? null,
    series: item.series?.map((s) => ({ name: s.name, value: s.value })) ?? null,
    baseline: item.baseline ?? null,
    detail: item.detail ?? null,
    detailText: item.detail_text ?? null,
    delta: item.delta ?? null,
  }));
}

/** A bar's drawn width never falls under this, so a small value is still a bar. */
const MIN_BAR_PX = 2;

function Bar({
  value,
  extent,
  mode,
  color,
}: {
  value: number;
  extent: BarExtent;
  mode: BarMode;
  color: string;
}) {
  const { left, width } = barGeometry(value, extent);
  // A zero value draws no bar; anything else is at least a visible sliver.
  if (width === 0) return null;
  const negative = value < 0;
  return (
    <div
      data-testid="ranked-breakdown-bar"
      data-direction={mode === "diverging" ? (negative ? "negative" : "positive") : undefined}
      style={{
        position: "absolute",
        top: 0,
        bottom: 0,
        left: `${left}%`,
        width: `${width}%`,
        minWidth: MIN_BAR_PX,
        background: color,
        transition: "width 200ms ease",
      }}
    />
  );
}

export function RankedBreakdown({ spec, suppressTitle = false }: RankedBreakdownProps) {
  const multi = isMultiSeries(spec);
  const items = normalizeItems(spec);
  const mode = barMode(spec);
  const extent = barExtent(spec.items, mode);
  const zero = mode === "diverging" ? zeroPosition(extent) : null;
  const signDetail = spec.detail_signed ?? detailsAreSigned(spec.items);
  const style = comparisonStyle(spec, mode);
  const legend = comparisonLegend(spec, mode);
  const hasMarkers = style === "ticks";

  const seriesNames = multi ? (items[0]?.series?.map((s) => s.name) ?? []) : [];

  return (
    <section
      className="widget-frame widget-frame--chart"
      style={{ height: "100%", display: "flex", flexDirection: "column", minHeight: 0 }}
    >
      {suppressTitle ? null : <h3 className="widget-title">{spec.title}</h3>}
      {spec.subtitle && !suppressTitle ? (
        <p className="widget-subtitle mt-1">{spec.subtitle}</p>
      ) : null}

      {/* One quiet legend row: the series, or what the comparison tick is. */}
      {multi ? (
        <div
          className={`${suppressTitle ? "mt-0" : "mt-3"} widget-legend`}
        >
          {seriesNames.map((name, index) => (
            <span className="widget-legend-item" key={name}>
              <span
                className="widget-key"
                style={{
                  background: MULTI_SERIES_COLORS[index % MULTI_SERIES_COLORS.length],
                }}
              />
              {name}
            </span>
          ))}
        </div>
      ) : legend ? (
        <div
          className={`${suppressTitle ? "mt-0" : "mt-3"} widget-legend`}
          data-testid="ranked-breakdown-comparison-legend"
        >
          <span className="widget-legend-item">
            <span
              aria-hidden="true"
              className="widget-key"
              style={{ background: PRIMARY_SERIES_COLOR }}
            />
            {legend.measure}
          </span>
          <span className="widget-legend-item">
            <span
              aria-hidden="true"
              className="widget-key"
              style={{ background: MUTED_BAR_COLOR }}
            />
            {legend.comparison}
          </span>
        </div>
      ) : hasMarkers && spec.comparison ? (
        <div
          className={`${suppressTitle ? "mt-0" : "mt-3"} widget-legend`}
          data-testid="ranked-breakdown-comparison-legend"
        >
          <span aria-hidden="true" className="widget-key widget-key--marker" />
          {versusLabel(spec.comparison.name)}
        </div>
      ) : null}

      <div
        data-testid="ranked-breakdown-scroll-region"
        className={`widget-bars-rows ${multi ? "mt-4" : suppressTitle && !hasMarkers && !legend ? "mt-0" : "mt-4"}`}
        style={{
          flex: 1,
          minHeight: 0,
          overflowX: "hidden",
          overflowY: "auto",
          paddingRight: 4,
          display: "flex",
          flexDirection: "column",
          gap: BAR_ROW_GAP,
        }}
      >
        {items.map((item, index) => {
          // Single-series highlight: when highlight_label is set, non-matching
          // bars are muted to the comparison grey to draw attention to the match.
          const isHighlighted =
            !multi && spec.highlight_label != null && item.key === spec.highlight_label;
          const isMuted = !multi && spec.highlight_label != null && !isHighlighted;
          const value = item.value;
          const barColor = isMuted
            ? MUTED_BAR_COLOR
            : mode === "diverging"
              ? value != null && value < 0
                ? "var(--negative)"
                : "var(--positive)"
              : PRIMARY_SERIES_COLOR;
          const tickTitle =
            hasMarkers && item.baseline !== null && spec.comparison
              ? markerTitle(spec.comparison.name, item.baseline, spec.value_format, mode)
              : null;
          const rowTitle = tickTitle ?? (value != null ? formatNumber(value, spec.value_format) : undefined);
          const compared =
            style === "bars" && spec.comparison != null && item.baseline !== null
              ? comparisonBar(
                  spec.comparison.name,
                  item.baseline,
                  spec.value_format,
                  extent,
                  mode,
                )
              : null;
          const parts = multi
            ? null
            : rowParts({ label: item.key, value, detail: item.detail }, spec, mode, signDetail);
          const tone = detailTone(item.detail, signDetail);

          return (
            // A row is as tall as its content and never shrinks below it: a tile
            // shorter than its rows scrolls them rather than squeezing one onto
            // the next (its fixed minimum used to let a compared row's bar and
            // value spill into the row below).
            <div
              key={`${index}:${item.key}`}
              style={{
                flexShrink: 0,
                minHeight: barRowHeight({
                  tracks: multi ? (item.series?.length ?? 1) : 1,
                  grouped: multi,
                  compared: compared !== null,
                }),
              }}
              title={rowTitle}
            >
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  minHeight: BAR_LABEL_LINE,
                  marginBottom: BAR_TRACK_GAP,
                  gap: 8,
                }}
              >
                <span
                  data-testid="ranked-breakdown-label"
                  className="widget-bar-label"
                  title={item.label}
                  style={{
                    minWidth: 0,
                    flex: "1 1 auto",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                  }}
                >
                  {item.label}
                </span>
                <div
                  style={{ display: "flex", alignItems: "center", gap: 8, flexShrink: 0 }}
                >
                  <span
                    className="widget-bar-value figures"
                    data-testid="ranked-breakdown-value"
                  >
                    {multi
                      ? item.series?.[0] != null
                        ? rowParts({ label: item.key, value: item.series[0].value }, spec, mode, signDetail).value
                        : "—"
                      : parts?.value}
                    {parts?.detail != null ? (
                      <>
                        {" · "}
                        <span
                          data-testid="ranked-breakdown-detail"
                          data-tone={tone ?? undefined}
                          style={tone ? { color: TONE_COLOR[tone] } : undefined}
                        >
                          {parts.detail}
                        </span>
                      </>
                    ) : null}
                  </span>
                  {!multi && item.delta ? (
                    <DeltaPill direction={item.delta.direction} text={item.delta.text} />
                  ) : null}
                </div>
              </div>

              {item.detailText != null ? (
                <div className="widget-bar-detail figures" data-testid="ranked-breakdown-detail">
                  {item.detailText}
                </div>
              ) : null}

              {/* Multi-series: grouped tracks, one per series; single: one track */}
              <div style={{ display: "flex", flexDirection: "column", gap: BAR_TRACK_GAP }}>
                {(multi
                  ? (item.series ?? []).map((s, seriesIndex) => ({
                      key: s.name,
                      value: s.value,
                      color: MULTI_SERIES_COLORS[seriesIndex % MULTI_SERIES_COLORS.length],
                    }))
                  : value == null ? [] : [{ key: "value", value, color: barColor }]
                ).map((track) => (
                  <div
                    key={track.key}
                    className="widget-bar-track"
                    style={{
                      height: multi ? BAR_GROUPED_TRACK_HEIGHT : BAR_TRACK_HEIGHT,
                    }}
                  >
                    <Bar color={track.color} extent={extent} mode={mode} value={track.value} />
                    {zero !== null ? (
                      <div
                        aria-hidden="true"
                        className="widget-bar-zero"
                        data-testid="ranked-breakdown-zero-line"
                        style={{ top: -2, bottom: -2, left: `${zero}%` }}
                      />
                    ) : null}
                    {hasMarkers && item.baseline !== null && spec.comparison ? (
                      <div
                        aria-hidden="true"
                        className="widget-bar-marker"
                        data-testid="ranked-breakdown-marker"
                        style={{
                          top: -3,
                          bottom: -3,
                          left: `calc(${markerPosition(item.baseline, extent)}% - 1px)`,
                        }}
                      />
                    ) : null}
                  </div>
                ))}
                {compared ? (
                  <div title={compared.title} data-testid="ranked-breakdown-comparison">
                    <div
                      className="widget-bar-track"
                      style={{ height: COMPARISON_BAR_HEIGHT }}
                    >
                      {compared.width > 0 ? (
                        <div
                          data-testid="ranked-breakdown-comparison-bar"
                          style={{
                            position: "absolute",
                            top: 0,
                            bottom: 0,
                            left: `${compared.left}%`,
                            width: `${compared.width}%`,
                            minWidth: MIN_BAR_PX,
                            background: MUTED_BAR_COLOR,
                            transition: "width 200ms ease",
                          }}
                        />
                      ) : null}
                    </div>
                    <div
                      className="widget-bar-compared figures"
                      data-testid="ranked-breakdown-comparison-value"
                    >
                      {compared.text}
                    </div>
                  </div>
                ) : null}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
