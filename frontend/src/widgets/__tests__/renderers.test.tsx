import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import widgetFixtures from "../../../../shared/widget-fixtures.json";

import { WidgetRenderer } from "@/widgets/WidgetRenderer";

type WidgetFixture = (typeof widgetFixtures.valid)[number];
type InvalidWidgetFixture = (typeof widgetFixtures.invalid)[number];

function validFixture(name: WidgetFixture["name"]) {
  const fixture = widgetFixtures.valid.find((candidate) => candidate.name === name);
  if (!fixture) {
    throw new Error(`Missing valid fixture: ${name}`);
  }
  return fixture.spec;
}

function invalidFixture(name: InvalidWidgetFixture["name"]) {
  const fixture = widgetFixtures.invalid.find(
    (candidate) => candidate.name === name,
  );
  if (!fixture) {
    throw new Error(`Missing invalid fixture: ${name}`);
  }
  return fixture.spec;
}

beforeAll(() => {
  class ResizeObserverMock {
    observe() {}
    unobserve() {}
    disconnect() {}
  }

  Object.defineProperty(window, "ResizeObserver", {
    configurable: true,
    writable: true,
    value: ResizeObserverMock,
  });

  Object.defineProperty(SVGElement.prototype, "getBBox", {
    configurable: true,
    value: () => ({
      x: 0,
      y: 0,
      width: 0,
      height: 0,
    }),
  });
});

describe("WidgetRenderer", () => {
  it("shows literal identifiers and all source rows without inferring units", () => {
    render(<WidgetRenderer spec={validFixture("snapshot_detail_rows")} />);
    for (const cell of ["001", "1", "detail", "total", "0.35", "0.4"]) {
      expect(screen.getByText(cell)).toBeInTheDocument();
    }
  });

  it("keeps the number declared by a snapshot even for a rate-like name", () => {
    render(<WidgetRenderer spec={validFixture("snapshot_explicit_number")} />);
    expect(screen.getByText("0.35")).toBeInTheDocument();
    expect(screen.queryByText("35%")).not.toBeInTheDocument();
  });

  it("renders a section heading widget with optional eyebrow text", () => {
    render(
      <WidgetRenderer spec={validFixture("section_heading_with_eyebrow")} />,
    );

    expect(screen.getByText("Executive summary")).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Revenue performance" }),
    ).toBeInTheDocument();
  });

  it("renders a single number widget with a tabular value and delta, and no eyebrow", () => {
    render(
      <WidgetRenderer spec={validFixture("single_number_with_comparison")} />,
    );

    // The spec keeps its `eyebrow`; it is not drawn.
    expect(screen.queryByText("Metric")).not.toBeInTheDocument();

    const value = screen.getByText("$2.41M");
    expect(value).toHaveClass("figures");

    expect(screen.getByText("+12.4%")).toBeInTheDocument();
    expect(screen.getByText("vs. previous 30 days")).toBeInTheDocument();
  });

  it("shows a raw integer KPI at a glance, with the exact count on hover", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "single_number",
          version: 1,
          eyebrow: "Traffic",
          label: "Total clicks",
          value: "30560",
        }}
      />,
    );

    const value = screen.getByText("30.6K");
    expect(value).toHaveAttribute("title", "30,560");
    expect(screen.queryByText("30560")).not.toBeInTheDocument();
  });

  it("shows a raw currency KPI compactly, with the exact amount on hover", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "single_number",
          version: 1,
          eyebrow: "Revenue",
          label: "Net revenue",
          value: "$30560",
        }}
      />,
    );

    const value = screen.getByText("$30.6K");
    expect(value).toHaveAttribute("title", "$30,560");
    expect(screen.queryByText("$30.56K")).not.toBeInTheDocument();
    expect(screen.queryByText("$30560")).not.toBeInTheDocument();
  });

  it("renders a KPI through its declared format, not by sniffing its string", () => {
    // The `format` field was added so the renderer would stop inferring currency
    // from a `$` and percent from a `%`, then the KPI kept inferring anyway: a
    // tile declaring currency over a bare `30560` read `30,560` with no unit.
    render(
      <WidgetRenderer
        spec={{
          widget: "single_number",
          version: 1,
          eyebrow: "Revenue",
          label: "Net revenue",
          value: "30560",
          format: "currency",
        }}
      />,
    );

    expect(screen.getByText("$30.6K")).toHaveAttribute("title", "$30,560");
    expect(screen.queryByText("30.6K")).not.toBeInTheDocument();
  });

  it("keeps a declared-percent KPI at the precision the server rendered it", () => {
    // A rate KPI arrives already rendered by the server. Re-rendering it must
    // reproduce it: reading "0.41%" as 0.41 and re-applying percent gave "41%".
    render(
      <WidgetRenderer
        spec={{
          widget: "single_number",
          version: 1,
          eyebrow: "Conversion",
          label: "Click to deposit",
          value: "0.41%",
          format: "percent",
        }}
      />,
    );

    expect(screen.getByText("0.41%")).toBeInTheDocument();
    expect(screen.queryByText("41%")).not.toBeInTheDocument();
  });

  it("renders a time trend widget with a comparison series and confidence band", () => {
    render(
      <WidgetRenderer spec={validFixture("time_trend_with_band_and_comparison")} />,
    );

    expect(
      screen.getByRole("heading", { name: "Daily active users" }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Daily active users chart")).toBeInTheDocument();
    expect(screen.getByText("vs Previous period")).toBeInTheDocument();
    expect(screen.getByText("Confidence band")).toBeInTheDocument();
  });

  it("renders a time trend with a series legend and no latest readout", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "time_trend",
          version: 1,
          eyebrow: "Time series",
          title: "Orders by day",
          x_label: "Day",
          y_label: "Orders",
          series: {
            name: "Orders",
            points: [
              { x: "2026-03-12 00:00:00.123456", y: 18 },
              { x: "2026-03-13T00:00:00Z", y: 21 },
              { x: "2026-03-14T00:00:00Z", y: 25 },
            ],
          },
        }}
      />,
    );

    // Legend rendered above the chart in regular DOM (not recharts SVG ticks)
    expect(screen.getByText("Orders")).toBeInTheDocument();
    // The headline number is not repeated beside the legend.
    expect(screen.queryByText(/latest/i)).not.toBeInTheDocument();
    expect(screen.queryByText("25")).not.toBeInTheDocument();
    // Raw timestamp strings do not appear as visible text
    expect(
      screen.queryByText("2026-03-12 00:00:00.123456"),
    ).not.toBeInTheDocument();
  });

  it("draws a percent time-trend without a raw float on screen", () => {
    render(
      <WidgetRenderer spec={validFixture("time_trend_percent_y_format")} />,
    );

    expect(screen.getByRole("heading", { name: "Daily C2D" })).toBeInTheDocument();
    expect(screen.queryByText("0.0033")).not.toBeInTheDocument();
  });

  it("formats a percent ranked-breakdown as a percentage, not a raw float", () => {
    render(
      <WidgetRenderer spec={validFixture("ranked_breakdown_percent_value_format")} />,
    );

    expect(screen.getByText("1.2%")).toBeInTheDocument();
    expect(screen.getByText("0.8%")).toBeInTheDocument();
  });

  it("renders a multi-series time trend with one legend entry per series", () => {
    render(
      <WidgetRenderer spec={validFixture("time_trend_multi_series_metrics")} />,
    );

    expect(
      screen.getByRole("heading", { name: "Clicks, signups, and FTDs" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Clicks")).toBeInTheDocument();
    expect(screen.getByText("Signups")).toBeInTheDocument();
    expect(screen.getByText("FTDs")).toBeInTheDocument();
  });

  it("renders a pivoted time trend with one legend entry per group value", () => {
    render(<WidgetRenderer spec={validFixture("time_trend_pivoted")} />);

    expect(
      screen.getByRole("heading", { name: "First-time deposits by region" }),
    ).toBeInTheDocument();
    expect(screen.getByText("EMEA")).toBeInTheDocument();
    expect(screen.getByText("APAC")).toBeInTheDocument();
  });

  it("renders two periods whose columns are empty on each other's weeks", () => {
    render(
      <WidgetRenderer spec={validFixture("time_trend_two_periods_with_gaps")} />,
    );

    expect(screen.getByText("Current")).toBeInTheDocument();
    expect(screen.getByText("Previous")).toBeInTheDocument();
  });

  it("keeps a dwarfed series visible by drawing each line to its own peak", () => {
    // Clicks in the thousands beside FTDs in single digits: on one absolute axis
    // the FTD line sits flat on the baseline and its trend — the thing the tile
    // was asked for — cannot be seen at all. Each line is drawn against its own
    // maximum instead, and the chart says so: the axis stops claiming to be
    // counts, and each legend entry carries the real peak it was scaled to, so
    // magnitude is still on screen rather than merely available on hover.
    render(
      <WidgetRenderer
        spec={{
          widget: "time_trend",
          version: 1,
          eyebrow: "Daily",
          title: "Daily clicks, signups & FTDs",
          x_label: "Day",
          y_label: "Count",
          x_key: "activity_date",
          series_scaling: "indexed_to_peak",
          series: [
            {
              name: "Clicks",
              value_key: "clicks",
              points: [
                { x: "2026-05-01", y: 3410 },
                { x: "2026-05-02", y: 2980 },
              ],
            },
            {
              name: "FTDs",
              value_key: "ftds",
              points: [
                { x: "2026-05-01", y: 9 },
                { x: "2026-05-02", y: 14 },
              ],
            },
          ],
        }}
      />,
    );

    expect(screen.getByText("Clicks (peak 3,410)")).toBeInTheDocument();
    expect(screen.getByText("FTDs (peak 14)")).toBeInTheDocument();
    expect(screen.queryByText("87")).not.toBeInTheDocument();
  });

  it("leaves an ordinary multi-series trend on one absolute axis", () => {
    render(
      <WidgetRenderer spec={validFixture("time_trend_multi_series_metrics")} />,
    );

    // No peak annotations, because nothing was rescaled — the legend must not
    // imply a caveat that does not apply.
    expect(screen.getByText("Clicks")).toBeInTheDocument();
    expect(screen.queryByText(/peak/)).not.toBeInTheDocument();
  });

  it("draws a large integer chart without a latest readout", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "time_trend",
          version: 1,
          eyebrow: "Time series",
          title: "Clicks by day",
          x_label: "Day",
          y_label: "Clicks",
          series: {
            name: "Clicks",
            points: [
              { x: "2026-08-01", y: 1200 },
              { x: "2026-08-02", y: 30560 },
            ],
          },
        }}
      />,
    );

    expect(screen.queryByText(/latest/i)).not.toBeInTheDocument();
    expect(screen.queryByText("30,560")).not.toBeInTheDocument();
  });

  it("renders the time trend chart container for short series", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "time_trend",
          version: 1,
          eyebrow: "Time series",
          title: "Orders by day",
          x_label: "Day",
          y_label: "Orders",
          series: {
            name: "Orders",
            points: [
              { x: "2026-03-10", y: 12 },
              { x: "2026-03-11", y: 15 },
              { x: "2026-03-12", y: 18 },
              { x: "2026-03-13", y: 21 },
              { x: "2026-03-14", y: 25 },
            ],
          },
        }}
      />,
    );

    expect(screen.getByLabelText("Orders by day chart")).toBeInTheDocument();
  });

  it("renders a time trend with a single point", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "time_trend",
          version: 1,
          eyebrow: "Time series",
          title: "Orders by week",
          x_label: "Week",
          y_label: "Orders",
          series: {
            name: "Orders",
            points: [{ x: "2026-04-13", y: 1 }],
          },
        }}
      />,
    );

    expect(screen.getByLabelText("Orders by week chart")).toBeInTheDocument();
  });

  it("renders ranked breakdown items in the order the spec has them, never re-sorted", () => {
    render(
      <WidgetRenderer spec={validFixture("ranked_breakdown_unsorted_input")} />,
    );

    const rankedLabels = screen
      .getAllByTestId("ranked-breakdown-label")
      .map((node) => node.textContent);

    expect(rankedLabels).toEqual(["EMEA", "North America", "APAC"]);
    expect(screen.queryByText(/Total:/)).not.toBeInTheDocument();
  });

  it("renders a multi-series ranked breakdown with legend and grouped bars", () => {
    render(
      <WidgetRenderer spec={validFixture("ranked_breakdown_multi_series")} />,
    );

    expect(
      screen.getByRole("heading", {
        name: "Clicks, signups, and FTDs by operator",
      }),
    ).toBeInTheDocument();

    // Legend shows one entry per series
    expect(screen.getByText("Clicks")).toBeInTheDocument();
    expect(screen.getByText("Signups")).toBeInTheDocument();
    expect(screen.getByText("FTDs")).toBeInTheDocument();

    // Items sorted by first series descending
    const labels = screen
      .getAllByTestId("ranked-breakdown-label")
      .map((node) => node.textContent);
    expect(labels).toEqual(["duckyluck", "bovada"]);

    // No total footer in multi-series mode
    expect(screen.queryByText(/Total:/)).not.toBeInTheDocument();
  });

  it("renders tabular widgets with eyebrow-style headers and tabular numeric cells", () => {
    render(<WidgetRenderer spec={validFixture("tabular_mixed_columns")} />);

    const revenueHeader = screen.getByRole("columnheader", { name: "Revenue" });
    expect(revenueHeader).toHaveClass("uppercase");
    expect(revenueHeader).toHaveStyle({
      position: "sticky",
      top: "0px",
      zIndex: "2",
    });

    const revenueCell = screen.getByRole("cell", { name: "$184,210" });
    expect(revenueCell).toHaveClass("figures");
  });

  it("formats a raw integer table cell and declared currency without compacting", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "tabular",
          version: 1,
          eyebrow: "Table",
          title: "Clicks and revenue",
          columns: [
            { key: "operator", label: "Operator", type: "string" },
            { key: "clicks", label: "Clicks", type: "number" },
            {
              key: "revenue",
              label: "Revenue",
              type: "number",
              format: "currency",
            },
          ],
          rows: [{ operator: "GSORG", clicks: 30560, revenue: 30560 }],
        }}
      />,
    );

    expect(screen.getByRole("cell", { name: "30,560" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "$30,560" })).toBeInTheDocument();
    expect(screen.queryByRole("cell", { name: "30560" })).not.toBeInTheDocument();
    expect(screen.queryByRole("cell", { name: "$30.56K" })).not.toBeInTheDocument();
  });

  it("formats a string-typed raw integer table cell after refresh-style stringify", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "tabular",
          version: 1,
          eyebrow: "Table",
          title: "Clicks",
          columns: [
            { key: "operator", label: "Operator", type: "string" },
            { key: "clicks", label: "Clicks", type: "number" },
          ],
          rows: [{ operator: "GSORG", clicks: "30560" }],
        }}
      />,
    );

    expect(screen.getByRole("cell", { name: "30,560" })).toBeInTheDocument();
    expect(screen.queryByRole("cell", { name: "30560" })).not.toBeInTheDocument();
  });

  it("formats a string-typed table cell whose value is the raw integer 30560", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "tabular",
          version: 1,
          eyebrow: "Table",
          title: "Period-total clicks, signups & FTDs",
          columns: [
            { key: "total_clicks", label: "Total Clicks", type: "string" },
            { key: "total_signups", label: "Total Signups", type: "string" },
            { key: "total_ftds", label: "Total Ftds", type: "string" },
          ],
          rows: [{ total_clicks: "30560", total_signups: "336", total_ftds: "101" }],
        }}
      />,
    );

    expect(screen.getByRole("cell", { name: "30,560" })).toBeInTheDocument();
    expect(screen.queryByRole("cell", { name: "30560" })).not.toBeInTheDocument();
  });

  it("formats string-typed refresh-stringified measure cells, not raw 128303", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "tabular",
          version: 1,
          eyebrow: "Period total",
          title: "Period-total",
          columns: [
            { key: "clicks", label: "Clicks", type: "string" },
            { key: "ftds", label: "FTDs", type: "string" },
          ],
          rows: [{ clicks: "128303", ftds: "1327" }],
        }}
      />,
    );

    expect(screen.getByRole("cell", { name: "128,303" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "1,327" })).toBeInTheDocument();
    expect(screen.queryByRole("cell", { name: "128303" })).not.toBeInTheDocument();
    expect(screen.queryByRole("cell", { name: "1327" })).not.toBeInTheDocument();
  });

  it("formats a percent-formatted tabular column as a percentage, not a raw float", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "tabular",
          version: 1,
          eyebrow: "Table",
          title: "Conversion by region",
          columns: [
            { key: "region", label: "Region", type: "string" },
            { key: "clicks", label: "Clicks", type: "number", format: "number" },
            { key: "conv_rate", label: "CVR", type: "number", format: "percent" },
          ],
          rows: [
            { region: "United States", clicks: 13379, conv_rate: 0.0058 },
          ],
        }}
      />,
    );

    // A percentage, never the raw "0.0058" — and at the same precision the
    // server renders a KPI with, because this is the conversion rate that read
    // 0.58% on a headline and 0.6% one tile away.
    expect(screen.getByRole("cell", { name: "0.58%" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "13,379" })).toBeInTheDocument();
    expect(screen.queryByText("0.0058")).not.toBeInTheDocument();
  });

  it("formats a rate table with a missing format as a percentage", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "tabular",
          version: 1,
          eyebrow: "Operators",
          title: "Top 5 operators by FTDs",
          subtitle: "Jun 4-10, 2026",
          columns: [
            { key: "operator_tag", label: "Operator", type: "string" },
            { key: "total_clicks", label: "Clicks", type: "number" },
            { key: "total_ftds", label: "FTDs", type: "number" },
            {
              key: "c2d_rate",
              label: "Click-to-FTD",
              type: "number",
              format: null,
            },
          ],
          rows: [
            {
              operator_tag: "WCINO",
              total_clicks: 372,
              total_ftds: 5,
              c2d_rate: 0.013440860215053764,
            },
          ],
        }}
      />,
    );

    expect(screen.getByRole("cell", { name: "1.34%" })).toBeInTheDocument();
    expect(screen.queryByRole("cell", { name: "0.0134" })).not.toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "372" })).toBeInTheDocument();
  });

  it("formats a rate KPI with a missing format as a percentage", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "single_number",
          version: 1,
          eyebrow: "Conversion",
          label: "Click to deposit",
          value: "0.0036",
          value_key: "c2d_rate",
        }}
      />,
    );

    expect(screen.getByText("0.36%")).toBeInTheDocument();
    expect(screen.queryByText("0.0036")).not.toBeInTheDocument();
  });

  it("formats a rate breakdown with a missing value_format as a percentage", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "ranked_breakdown",
          version: 1,
          eyebrow: "Operators",
          title: "C2D by operator last 7 days",
          x_label: "C2D",
          label_key: "operator_tag",
          value_key: "c2d_rate",
          items: [{ label: "WCINO", value: 0.013440860215053764 }],
        }}
      />,
    );

    expect(screen.getByText("1.3%")).toBeInTheDocument();
    expect(screen.queryByText("0.0134")).not.toBeInTheDocument();
  });

  it("formats a revenue breakdown with a missing value_format as currency", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "ranked_breakdown",
          version: 1,
          eyebrow: "Operators",
          title: "Revenue by operator last 7 days",
          x_label: "Revenue",
          label_key: "operator_tag",
          value_key: "revenue",
          items: [{ label: "WCINO", value: 30560 }],
        }}
      />,
    );

    expect(screen.getByText("$30.6K")).toBeInTheDocument();
    expect(screen.queryByText("30.6K")).not.toBeInTheDocument();
  });

  it("formats a revenue breakdown declared as number as currency", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "ranked_breakdown",
          version: 1,
          eyebrow: "Operators",
          title: "Revenue by operator last 7 days",
          x_label: "Revenue",
          label_key: "operator_tag",
          value_key: "revenue",
          value_format: "number",
          items: [{ label: "WCINO", value: 30560 }],
        }}
      />,
    );

    expect(screen.getByText("$30.6K")).toBeInTheDocument();
    expect(screen.queryByText("30.6K")).not.toBeInTheDocument();
  });

  it("does not grow a currency sign on a clicks breakdown", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "ranked_breakdown",
          version: 1,
          eyebrow: "Operators",
          title: "Clicks by operator last 7 days",
          x_label: "Clicks",
          label_key: "operator_tag",
          value_key: "clicks",
          items: [{ label: "WCINO", value: 30560 }],
        }}
      />,
    );

    expect(screen.getByText("30.6K")).toBeInTheDocument();
    expect(screen.queryByText("$30.6K")).not.toBeInTheDocument();
  });

  it("formats a rate pivot with a missing column format as a percentage", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "pivot_table",
          version: 1,
          eyebrow: "Conversion",
          title: "C2D by operator last 7 days",
          group_label: "Operator",
          group_key: "operator_tag",
          columns: [{ key: "c2d_rate", label: "Click-to-FTD" }],
          rows: [
            {
              row_role: "detail",
              group: "WCINO",
              cells: { c2d_rate: 0.013440860215053764 },
            },
          ],
        }}
      />,
    );

    expect(screen.getByRole("cell", { name: "1.34%" })).toBeInTheDocument();
    expect(screen.queryByRole("cell", { name: "0.0134" })).not.toBeInTheDocument();
  });

  it("sorts tabular rows by the clicked column and toggles direction", async () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "tabular",
          version: 1,
          eyebrow: "Table",
          title: "Regional revenue",
          columns: [
            { key: "region", label: "Region", type: "string" },
            { key: "revenue", label: "Revenue", type: "number" },
          ],
          rows: [
            { region: "West", revenue: 100 },
            { region: "East", revenue: 50 },
            { region: "North", revenue: 200 },
          ],
        }}
      />,
    );

    const rowLabels = () =>
      screen
        .getAllByRole("row")
        .slice(1)
        .map((row) => row.querySelector("td")?.textContent);

    expect(rowLabels()).toEqual(["West", "East", "North"]);

    await userEvent.click(screen.getByRole("button", { name: "Revenue" }));
    expect(screen.getByRole("columnheader", { name: "Revenue" })).toHaveAttribute(
      "aria-sort",
      "ascending",
    );
    expect(rowLabels()).toEqual(["East", "West", "North"]);

    await userEvent.click(screen.getByRole("button", { name: "Revenue" }));
    expect(screen.getByRole("columnheader", { name: "Revenue" })).toHaveAttribute(
      "aria-sort",
      "descending",
    );
    expect(rowLabels()).toEqual(["North", "West", "East"]);

    await userEvent.click(screen.getByRole("button", { name: "Region" }));
    expect(screen.getByRole("columnheader", { name: "Region" })).toHaveAttribute(
      "aria-sort",
      "ascending",
    );
    expect(rowLabels()).toEqual(["East", "North", "West"]);
  });

  it("renders tabular conditional formatting on matching cells", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "tabular",
          version: 1,
          eyebrow: "Table",
          title: "Operator conversion",
          columns: [
            { key: "operator", label: "Operator", type: "string" },
            {
              key: "ftd_rate",
              label: "FTD rate",
              type: "number",
              kind: "percent",
            },
          ],
          rows: [
            { operator: "duckyluck", ftd_rate: 0.083 },
            { operator: "bovada", ftd_rate: 0.142 },
          ],
          conditional_formatting: [
            {
              column_key: "ftd_rate",
              operator: "lt",
              value: 0.1,
              tone: "crimson",
            },
          ],
        }}
      />,
    );

    expect(screen.getByRole("cell", { name: "8.3%" })).toHaveAttribute(
      "data-formatting-tone",
      "crimson",
    );
    expect(screen.getByRole("cell", { name: "14.2%" })).not.toHaveAttribute(
      "data-formatting-tone",
    );
  });

  it("renders timestamp-like tabular cells as short readable dates", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "tabular",
          version: 1,
          eyebrow: "Table",
          title: "Recent orders",
          columns: [
            { key: "placed_at", label: "Placed at", type: "string" },
            { key: "orders", label: "Orders", type: "number" },
          ],
          rows: [
            {
              placed_at: "2026-03-12 00:00:00.123456+00",
              orders: 18,
            },
            {
              placed_at: "2026-03-13 00:00:00",
              orders: 21,
            },
          ],
        }}
      />,
    );

    expect(screen.getByRole("cell", { name: "Mar 12, 2026" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "Mar 13, 2026" })).toBeInTheDocument();
    expect(
      screen.queryByRole("cell", { name: "2026-03-12 00:00:00.123456+00" }),
    ).not.toBeInTheDocument();
  });

  it("renders a pivot table with group headers and emphasized total rows", () => {
    render(
      <WidgetRenderer
        spec={validFixture("pivot_table_operators_by_sitemap_with_totals")}
      />,
    );

    // Group header rows carry the group value once per group.
    expect(screen.getByText("Best Online Casinos")).toBeInTheDocument();
    expect(screen.getByText("Bitcoin Casinos")).toBeInTheDocument();

    // Subtotal and grand-total rows come from SQL and get renderer labels.
    expect(screen.getAllByText("Subtotal")).toHaveLength(2);
    expect(screen.getByText("Grand total")).toBeInTheDocument();

    // Formats: integer grouped, percent scaled, ratio with one decimal.
    expect(screen.getByRole("columnheader", { name: "Operator" })).toHaveStyle({
      position: "sticky",
      top: "0px",
      zIndex: "2",
    });
    expect(screen.getByRole("cell", { name: "613" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "306.5" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "8.3%" })).toBeInTheDocument();

    // Null ratio cells render as an em dash, never a computed value.
    expect(screen.getAllByRole("cell", { name: "—" }).length).toBeGreaterThan(0);

    const totalRow = screen.getByText("Grand total").closest("tr");
    expect(totalRow).toHaveAttribute("data-row-role", "total");

    const integerCell = screen.getByRole("cell", { name: "613" });
    expect(integerCell).toHaveClass("figures");
  });

  it("renders pivot table conditional formatting on matching detail rows", () => {
    render(
      <WidgetRenderer spec={validFixture("pivot_table_with_conditional_formatting")} />,
    );

    const underperformingRow = screen.getByRole("cell", { name: "duckyluck" })
      .closest("tr");
    const subtotalRow = screen.getByRole("cell", { name: "Subtotal" }).closest("tr");

    expect(underperformingRow).toHaveAttribute(
      "data-formatting-tone",
      "ochre",
    );
    expect(subtotalRow).not.toHaveAttribute("data-formatting-tone");
  });

  it("blends a total-row conditional-formatting tone over the highlight background", () => {
    render(
      <WidgetRenderer spec={validFixture("pivot_table_conditional_formatting_total_row")} />,
    );

    const totalRow = screen.getByRole("cell", { name: "Grand total" }).closest("tr");
    const detailRow = screen.getByRole("cell", { name: "duckyluck" }).closest("tr");

    expect(totalRow).toHaveAttribute("data-formatting-tone", "crimson");
    expect(totalRow).toHaveAttribute("data-row-role", "total");
    expect(detailRow).not.toHaveAttribute("data-formatting-tone");
  });

  it("never renders totals it did not receive from SQL", () => {
    render(
      <WidgetRenderer spec={validFixture("pivot_table_single_group_no_totals")} />,
    );

    // The degenerate single-group pivot has no SQL total rows, so the
    // renderer must not invent Subtotal/Grand total rows (ADR 0003).
    expect(screen.getByText("All rows")).toBeInTheDocument();
    expect(screen.queryByText("Subtotal")).not.toBeInTheDocument();
    expect(screen.queryByText("Grand total")).not.toBeInTheDocument();
  });

  it("formats a string-format pivot cell whose value is the raw integer 30560", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "pivot_table",
          version: 1,
          eyebrow: "Pivot",
          title: "Clicks by region",
          group_label: "Region",
          group_key: "region",
          columns: [
            { key: "channel", label: "Channel", format: "string" },
            { key: "clicks", label: "Clicks", format: "string" },
          ],
          rows: [
            {
              row_role: "detail",
              group: "United States",
              cells: { channel: "Paid", clicks: "30560" },
            },
          ],
        }}
      />,
    );

    expect(screen.getByRole("cell", { name: "30,560" })).toBeInTheDocument();
    expect(screen.queryByRole("cell", { name: "30560" })).not.toBeInTheDocument();
  });

  it("renders pivot-table number columns without truncating decimals", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "pivot_table",
          version: 1,
          eyebrow: "Pivot",
          title: "Average revenue by region",
          group_label: "Region",
          group_key: "region",
          columns: [
            { key: "channel", label: "Channel", format: "string" },
            { key: "avg_revenue", label: "Avg. revenue", format: "number" },
          ],
          rows: [
            {
              row_role: "detail",
              group: "North America",
              cells: { channel: "Paid", avg_revenue: 12.4 },
            },
          ],
        }}
      />,
    );

    expect(screen.getByRole("cell", { name: "$12.40" })).toBeInTheDocument();
  });

  it("renders prose widgets through the shared dispatcher", () => {
    render(<WidgetRenderer spec={validFixture("happy_path")} />);

    expect(
      screen.getByText("Revenue increased week over week."),
    ).toBeInTheDocument();
  });

  it("renders prose widget markdown links instead of raw syntax", () => {
    render(
      <WidgetRenderer
        spec={{
          widget: "prose",
          version: 1,
          markdown: "# Revenue\n\n[Open dashboard](https://example.com)",
        }}
      />,
    );

    expect(screen.getByRole("heading", { name: "Revenue" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open dashboard" })).toHaveAttribute(
      "href",
      "https://example.com",
    );
    expect(
      screen.queryByText("[Open dashboard](https://example.com)"),
    ).not.toBeInTheDocument();
  });

  it("shows an inline fallback for invalid widget specs without rows", () => {
    render(<WidgetRenderer spec={invalidFixture("single_number_missing_value")} />);

    expect(screen.getByRole("alert")).toHaveTextContent(
      "Invalid widget specification.",
    );
  });

  it("degrades invalid tabular specs to a table instead of erasing", () => {
    render(<WidgetRenderer spec={invalidFixture("tabular_invalid_column_type")} />);

    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText("Top customers by revenue")).toBeInTheDocument();
    expect(screen.getByText("$184,210")).toBeInTheDocument();
  });

  it("states under a chart what could not be drawn of its request", () => {
    render(<WidgetRenderer spec={validFixture("time_trend_with_caption")} />);

    expect(screen.getByTestId("widget-caption")).toHaveTextContent(
      "No Previous Revenue values to compare with.",
    );
  });

  it("states under a table why it is not the chart that was asked for", () => {
    render(<WidgetRenderer spec={validFixture("tabular_with_caption")} />);

    expect(screen.getByTestId("widget-caption")).toHaveTextContent(
      "shown as a table instead of a single number",
    );
  });

  it("draws no caption for a widget that has none", () => {
    render(<WidgetRenderer spec={validFixture("time_trend_bound_single_series")} />);

    expect(screen.queryByTestId("widget-caption")).not.toBeInTheDocument();
  });

  it("leaves the caption out when asked to hide it", () => {
    render(
      <WidgetRenderer spec={validFixture("time_trend_with_caption")} hideCaption />,
    );

    expect(screen.queryByTestId("widget-caption")).not.toBeInTheDocument();
  });

  it("draws the model's note under the visual, as written", () => {
    render(
      <WidgetRenderer
        spec={{ ...validFixture("time_trend_bound_single_series"), note: "Share of 13,152 signups" }}
      />,
    );

    expect(screen.getByTestId("widget-note").textContent).toBe("Share of 13,152 signups");
  });

  it("keeps the note where the caption is hidden (a report tile)", () => {
    render(
      <WidgetRenderer
        spec={{ ...validFixture("time_trend_with_caption"), note: "Per week" }}
        hideCaption
      />,
    );

    expect(screen.getByTestId("widget-note")).toHaveTextContent("Per week");
    expect(screen.queryByTestId("widget-caption")).not.toBeInTheDocument();
  });

  it("draws no note for a widget that has none or a blank one", () => {
    const { rerender } = render(
      <WidgetRenderer spec={validFixture("time_trend_bound_single_series")} />,
    );
    expect(screen.queryByTestId("widget-note")).not.toBeInTheDocument();

    rerender(
      <WidgetRenderer
        spec={{ ...validFixture("time_trend_bound_single_series"), note: "  " }}
      />,
    );
    expect(screen.queryByTestId("widget-note")).not.toBeInTheDocument();
  });

  it("draws no caption for a blank one", () => {
    render(
      <WidgetRenderer
        spec={{ ...validFixture("single_number_with_caption"), caption: "  " }}
      />,
    );

    expect(screen.queryByTestId("widget-caption")).not.toBeInTheDocument();
  });

  it("renders a ranked breakdown that carries a comparison slot and baselines", () => {
    render(
      <WidgetRenderer
        spec={validFixture(
          "ranked_breakdown_bound_with_comparison_and_baselines",
        )}
      />,
    );

    expect(screen.getByText("Europe")).toBeInTheDocument();
    expect(screen.getByTestId("widget-caption")).toBeInTheDocument();
  });
});
