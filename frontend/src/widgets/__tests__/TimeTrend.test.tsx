import { render, screen } from "@testing-library/react";
import { cloneElement, type ReactElement } from "react";

import { WidgetRenderer } from "@/widgets/WidgetRenderer";

// jsdom has no layout, so Recharts' ResponsiveContainer draws nothing. A fixed
// size makes the axes (and so the ticks a reader sees) render.
vi.mock("recharts", async () => {
  const actual = await vi.importActual<typeof import("recharts")>("recharts");
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: ReactElement }) =>
      cloneElement(children, { width: 600, height: 240 } as never),
  };
});

beforeAll(() => {
  Object.defineProperty(SVGElement.prototype, "getBBox", {
    configurable: true,
    value: () => ({ x: 0, y: 0, width: 40, height: 12 }),
  });
});

function trend(over: Record<string, unknown>) {
  return {
    widget: "time_trend",
    version: 1,
    eyebrow: "Trend",
    title: "Revenue · 2026",
    x_label: "Month",
    y_label: "Revenue",
    series: {
      name: "Revenue",
      points: [
        { x: "2026-04-01", y: 1_100_000 },
        { x: "2026-05-01", y: 1_300_000 },
        { x: "2026-06-01", y: 1_250_000 },
        { x: "2026-07-01", y: 1_500_000 },
      ],
    },
    y_format: "currency",
    ...over,
  };
}

const ticks = (container: HTMLElement) =>
  Array.from(container.querySelectorAll(".recharts-cartesian-axis-tick-value")).map(
    (node) => node.textContent,
  );

describe("TimeTrend as a number-first chart", () => {
  it("keeps isolated values around source gaps and explains an all-missing view", () => {
    const points = Array.from({ length: 15 }, (_, i) => ({
      x: String(i), y: i === 2 || i === 12 ? i : null,
    }));
    const spec = trend({ source_values: true, series: { name: "Revenue", points } });
    const { container, rerender } = render(<WidgetRenderer spec={spec} />);
    expect(screen.getByText("Gaps show missing values")).toBeInTheDocument();
    expect(container.querySelectorAll(".recharts-line-dot")).toHaveLength(2);
    rerender(<WidgetRenderer spec={trend({
      source_values: true,
      series: { name: "Revenue", points: [{ x: "June", y: null }] },
    })} />);
    expect(screen.getByText("No numeric values in this selection.")).toBeInTheDocument();
  });

  it("draws compact y ticks and x ticks at the grain of the data", () => {
    const { container } = render(<WidgetRenderer spec={trend({})} />);

    const all = ticks(container);
    expect(all).toEqual(
      expect.arrayContaining(["April", "May", "June", "July", "$500K", "$1M", "$1.5M"]),
    );
    expect(all).not.toContain("Apr 1");
    expect(all.some((tick) => /\d{1,3},\d{3}/.test(tick ?? ""))).toBe(false);
  });

  it("names the year on monthly ticks only when the series spans years", () => {
    const { container } = render(
      <WidgetRenderer
        spec={trend({
          series: {
            name: "Revenue",
            points: [
              { x: "2025-11-01", y: 100 },
              { x: "2025-12-01", y: 120 },
              { x: "2026-01-01", y: 110 },
            ],
          },
          y_format: "number",
        })}
      />,
    );

    expect(ticks(container)).toEqual(expect.arrayContaining(["Nov 2025", "Jan 2026"]));
  });

  it("draws days as month and day", () => {
    const { container } = render(
      <WidgetRenderer
        spec={trend({
          series: {
            name: "Revenue",
            points: [
              { x: "2026-08-01", y: 10 },
              { x: "2026-08-02", y: 12 },
              { x: "2026-08-03", y: 11 },
            ],
          },
          y_format: "number",
        })}
      />,
    );

    expect(ticks(container)).toEqual(expect.arrayContaining(["Aug 1", "Aug 3"]));
  });

  it("has no axis titles, no latest readout and no eyebrow", () => {
    const { container } = render(<WidgetRenderer spec={trend({})} />);

    expect(container.querySelector(".recharts-label")).toBeNull();
    expect(screen.queryByText(/latest/i)).not.toBeInTheDocument();
    expect(screen.queryByText("Trend")).not.toBeInTheDocument();
    expect(screen.queryByText("Month")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Revenue · 2026" })).toBeInTheDocument();
  });

  it("names the reference line beside the series in one quiet legend row", () => {
    render(
      <WidgetRenderer
        spec={trend({
          comparison: {
            name: "July",
            points: [
              { x: "2026-04-01", y: 900_000 },
              { x: "2026-05-01", y: 1_000_000 },
              { x: "2026-06-01", y: 1_100_000 },
              { x: "2026-07-01", y: 1_200_000 },
            ],
          },
        })}
      />,
    );

    expect(screen.getByText("Revenue")).toBeInTheDocument();
    expect(screen.getByText("vs July")).toBeInTheDocument();
  });

  it("does not say vs twice when the label already does", () => {
    render(
      <WidgetRenderer
        spec={trend({
          comparison: {
            name: "vs. last year",
            points: [{ x: "2026-04-01", y: 900_000 }],
          },
        })}
      />,
    );

    expect(screen.getByText("vs. last year")).toBeInTheDocument();
  });

  it("draws the reference beneath the current line, thinner and dashed", () => {
    const { container } = render(
      <WidgetRenderer
        spec={trend({
          comparison: {
            name: "July",
            points: [
              { x: "2026-04-01", y: 900_000 },
              { x: "2026-05-01", y: 1_000_000 },
              { x: "2026-06-01", y: 1_100_000 },
              { x: "2026-07-01", y: 1_200_000 },
            ],
          },
        })}
      />,
    );

    const lines = Array.from(container.querySelectorAll("path.recharts-line-curve"));
    expect(lines).toHaveLength(2);
    const [reference, current] = lines;
    expect(reference.getAttribute("stroke")).toBe("var(--series-comparison)");
    expect(reference.getAttribute("stroke-width")).toBe("1.25");
    expect(reference.getAttribute("stroke-dasharray")).toBeTruthy();
    expect(current.getAttribute("stroke-width")).toBe("2");
    expect(current.getAttribute("stroke-dasharray")).toBeNull();
  });

  it("leaves the plot height to CSS so a report tile can size it to the space it has", () => {
    render(<WidgetRenderer spec={trend({})} />);

    const plot = screen.getByLabelText("Revenue · 2026 chart");
    // No inline height: `.widget-chart-fill` is 240px on its own and takes the
    // tile's remaining height inside `.dx-tile__widget` (see dashboardStyles).
    expect(plot).toHaveClass("widget-chart-fill");
    expect(plot.style.height).toBe("");
  });

  it("draws a single point without failing", () => {
    const { container } = render(
      <WidgetRenderer
        spec={trend({
          series: { name: "Revenue", points: [{ x: "2026-04-01", y: 1_100_000 }] },
        })}
      />,
    );

    expect(screen.getByLabelText("Revenue · 2026 chart")).toBeInTheDocument();
    expect(ticks(container).length).toBeGreaterThan(0);
  });

  it("keeps the explanation on a rescaled axis, where the numbers are positions", () => {
    const { container } = render(
      <WidgetRenderer
        spec={trend({
          series_scaling: "indexed_to_peak",
          y_format: "number",
          series: [
            {
              name: "Clicks",
              points: [
                { x: "2026-05-01", y: 3410 },
                { x: "2026-05-02", y: 2980 },
              ],
            },
            {
              name: "FTDs",
              points: [
                { x: "2026-05-01", y: 9 },
                { x: "2026-05-02", y: 14 },
              ],
            },
          ],
        })}
      />,
    );

    expect(container.textContent).toContain("% of each series' peak");
  });

  it("reads a rate series with no declared format as a percentage", () => {
    const { container } = render(
      <WidgetRenderer
        spec={{
          widget: "time_trend",
          version: 1,
          eyebrow: "Conversion",
          title: "Daily C2D",
          x_label: "Day",
          y_label: "C2D",
          x_key: "day",
          series: {
            name: "C2D",
            value_key: "c2d_rate",
            points: [
              { x: "2026-06-04", y: 0.0036 },
              { x: "2026-06-05", y: 0.0041 },
            ],
          },
        }}
      />,
    );

    const all = ticks(container);
    expect(all.some((tick) => tick?.endsWith("%"))).toBe(true);
    expect(all).not.toContain("0.0036");
  });

  it("reads a revenue series with no declared format as money", () => {
    const { container } = render(
      <WidgetRenderer
        spec={{
          widget: "time_trend",
          version: 1,
          eyebrow: "Revenue",
          title: "Daily revenue",
          x_label: "Day",
          y_label: "Revenue",
          x_key: "day",
          series: {
            name: "Revenue",
            value_key: "revenue",
            points: [
              { x: "2026-06-04", y: 30560 },
              { x: "2026-06-05", y: 40000 },
            ],
          },
        }}
      />,
    );

    expect(ticks(container)).toEqual(expect.arrayContaining(["$40K"]));
  });

  it("draws ordered text labels as given, in the order returned", () => {
    const { container } = render(
      <WidgetRenderer
        spec={trend({
          x_label: "Period",
          y_format: "number",
          series: {
            name: "Signups",
            points: [
              { x: "Days 1-7", y: 40 },
              { x: "Days 8-14", y: 55 },
              { x: "Days 15-30", y: 31 },
            ],
          },
        })}
      />,
    );

    const labels = ticks(container).filter((tick) => tick?.startsWith("Days"));
    expect(labels).toEqual(["Days 1-7", "Days 8-14", "Days 15-30"]);
  });
});

describe("TimeTrend confidence band", () => {
  const banded = (low: number, high: number) =>
    trend({
      series: {
        name: "Revenue",
        points: [
          { x: "2026-04-01", y: 1_100_000, y_low: 1_000_000, y_high: 1_200_000 },
          { x: "2026-05-01", y: 1_300_000, y_low: 1_200_000, y_high: 1_400_000 },
          { x: "2026-06-01", y: 1_250_000, y_low: low, y_high: high },
        ],
      },
    });

  it("draws the band as an area behind the line when points carry a range", () => {
    const { container } = render(<WidgetRenderer spec={banded(1_100_000, 1_350_000)} />);

    const area = container.querySelector(".recharts-area-area");
    expect(area).not.toBeNull();
    expect(area?.getAttribute("fill")).toBe("var(--series-band)");
    expect(container.querySelector(".recharts-line-curve")).not.toBeNull();
  });

  it("draws no band when no point carries a range", () => {
    const { container } = render(<WidgetRenderer spec={trend({})} />);

    expect(container.querySelector(".recharts-area-area")).toBeNull();
    expect(container.querySelector(".recharts-line-curve")).not.toBeNull();
  });

  it("draws the band across the points that have a range and skips the rest", () => {
    const { container } = render(
      <WidgetRenderer
        spec={trend({
          series: {
            name: "Revenue",
            points: [
              { x: "2026-04-01", y: 1_100_000, y_low: 1_000_000, y_high: 1_200_000 },
              { x: "2026-05-01", y: 1_300_000 },
              { x: "2026-06-01", y: 1_250_000, y_low: 1_150_000, y_high: 1_350_000 },
            ],
          },
        })}
      />,
    );

    expect(container.querySelector(".recharts-area-area")).not.toBeNull();
  });
});
