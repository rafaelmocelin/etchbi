import {
  fillMissingFormats,
  fillMissingTabularFormats,
} from "../fillMissingFormats";
import type { TabularColumn } from "@/lib/widgetSpecs";

const columns: TabularColumn[] = [
  { key: "operator_tag", label: "Operator", type: "string" },
  { key: "total_clicks", label: "Clicks", type: "number" },
  { key: "total_ftds", label: "FTDs", type: "number" },
  { key: "c2d_rate", label: "Click-to-FTD", type: "number", format: null },
];

const rows = [
  {
    operator_tag: "WCINO",
    total_clicks: 372,
    total_ftds: 5,
    c2d_rate: 0.013440860215053764,
  },
];

describe("fillMissingTabularFormats", () => {
  it("fills a 0–1 c2d_rate column as percent", () => {
    const filled = fillMissingTabularFormats(columns, rows);
    const byKey = Object.fromEntries(filled.map((column) => [column.key, column]));
    expect(byKey.c2d_rate.format).toBe("percent");
    expect(byKey.total_clicks.format).toBeUndefined();
    expect(byKey.total_ftds.format).toBeUndefined();
  });

  it("upgrades a declared number on a 0–1 rate column to percent", () => {
    const filled = fillMissingTabularFormats(
      [{ key: "c2d_rate", label: "C2D", type: "number", format: "number" }],
      [{ c2d_rate: 0.0134 }],
    );
    expect(filled[0].format).toBe("percent");
  });

  it("does not overrule a declared percent or compact format", () => {
    const percent = fillMissingTabularFormats(
      [{ key: "c2d_rate", label: "C2D", type: "number", format: "percent" }],
      [{ c2d_rate: 0.0134 }],
    );
    expect(percent[0].format).toBe("percent");

    const compact = fillMissingTabularFormats(
      [{ key: "revenue", label: "Revenue", type: "number", format: "compact" }],
      [{ revenue: 123456 }],
    );
    expect(compact[0].format).toBe("compact");
  });
});

describe("fillMissingFormats", () => {
  it("fills an omitted KPI format from the bound 0–1 rate", () => {
    const filled = fillMissingFormats({
      widget: "single_number",
      value: "0.0036",
      value_key: "c2d_rate",
    }) as { format?: string };
    expect(filled.format).toBe("percent");
  });

  it("fills an omitted time-trend y_format from authored points", () => {
    const filled = fillMissingFormats({
      widget: "time_trend",
      series: {
        name: "C2D",
        value_key: "c2d_rate",
        points: [{ x: "Jun 4", y: 0.0036 }],
      },
    }) as { y_format?: string };
    expect(filled.y_format).toBe("percent");
  });

  it("fills an omitted ranked-breakdown value_format from authored items", () => {
    const filled = fillMissingFormats({
      widget: "ranked_breakdown",
      value_key: "c2d_rate",
      items: [{ label: "WCINO", value: 0.0134 }],
    }) as { value_format?: string };
    expect(filled.value_format).toBe("percent");
  });

  it("fills an omitted pivot column format from cells", () => {
    const filled = fillMissingFormats({
      widget: "pivot_table",
      columns: [{ key: "c2d_rate", label: "Click-to-FTD" }],
      rows: [{ row_role: "detail", group: "WCINO", cells: { c2d_rate: 0.0134 } }],
    }) as { columns: Array<{ format?: string }> };
    expect(filled.columns[0].format).toBe("percent");
  });

  it("does not invent a shared format for a mixed rate-and-count trend", () => {
    const filled = fillMissingFormats({
      widget: "time_trend",
      series: [
        {
          name: "C2D",
          value_key: "c2d_rate",
          points: [{ x: "Jun 4", y: 0.0036 }],
        },
        {
          name: "Clicks",
          value_key: "clicks",
          points: [{ x: "Jun 4", y: 190 }],
        },
      ],
    }) as { y_format?: string };
    expect(filled.y_format).toBeUndefined();
  });

  it("fills omitted currency from a revenue value_key", () => {
    const trend = fillMissingFormats({
      widget: "time_trend",
      series: {
        name: "Revenue",
        value_key: "revenue",
        points: [{ x: "Jun 4", y: 30560 }],
      },
    }) as { y_format?: string };
    expect(trend.y_format).toBe("currency");

    const breakdown = fillMissingFormats({
      widget: "ranked_breakdown",
      value_key: "total_revenue",
      items: [{ label: "WCINO", value: 30560 }],
    }) as { value_format?: string };
    expect(breakdown.value_format).toBe("currency");
  });

  it("upgrades a declared number on a 0–1 rate KPI to percent", () => {
    const filled = fillMissingFormats({
      widget: "single_number",
      value: "0.0036",
      value_key: "c2d_rate",
      format: "number",
    }) as { format?: string };
    expect(filled.format).toBe("percent");
  });

  it("upgrades a declared number on a revenue breakdown to currency", () => {
    const filled = fillMissingFormats({
      widget: "ranked_breakdown",
      value_key: "revenue",
      value_format: "number",
      items: [{ label: "WCINO", value: 30560 }],
    }) as { value_format?: string };
    expect(filled.value_format).toBe("currency");
  });

  it("does not overrule a declared percent or compact format", () => {
    const percent = fillMissingFormats({
      widget: "single_number",
      value: "0.0036",
      value_key: "c2d_rate",
      format: "percent",
    }) as { format?: string };
    expect(percent.format).toBe("percent");

    const compact = fillMissingFormats({
      widget: "time_trend",
      y_format: "compact",
      series: {
        name: "Revenue",
        value_key: "revenue",
        points: [{ x: "Jun 4", y: 123456 }],
      },
    }) as { y_format?: string };
    expect(compact.y_format).toBe("compact");
  });
});
