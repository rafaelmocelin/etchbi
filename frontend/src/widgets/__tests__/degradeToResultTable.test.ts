import { describe, expect, it } from "vitest";

import { degradeToResultTable, degradeWidgetSpec } from "@/widgets/degradeToResultTable";
import { extractResultRows } from "@/widgets/extractResultRows";

describe("extractResultRows", () => {
  it("keeps every file row and its declared literal columns during fallback", () => {
    const rows = [
      { order_id: "001", row_role: "detail", avg_minutes: 0.35 },
      { order_id: "1", row_role: "total", avg_minutes: 0.4 },
    ];
    const spec = {
      widget: "tabular", source_values: true, rows,
      columns: [
        { key: "order_id", type: "string" },
        { key: "row_role", type: "string" },
        { key: "avg_minutes", type: "number" },
      ],
    };

    expect(extractResultRows(spec)).toEqual(rows);
    expect(extractResultRows(spec, rows)).toEqual(rows);
    const degraded = degradeWidgetSpec({ spec });
    expect(degraded).toMatchObject({ source_values: true, rows });
    if (degraded?.widget !== "tabular") throw new Error("Expected the detail table");
    expect(degraded.columns.map((col) => col.key)).toEqual(Object.keys(rows[0]));
    expect(degraded.columns[2].format).toBeUndefined();
  });

  it("prefers explicit rows over an embedded spec", () => {
    const rows = extractResultRows(
      { widget: "tabular", version: 1, rows: [{ a: 1 }] },
      [{ b: 2 }],
    );
    expect(rows).toEqual([{ b: 2 }]);
  });

  it("reads tabular rows from an invalid spec", () => {
    const rows = extractResultRows({
      widget: "tabular",
      version: 1,
      columns: [{ key: "revenue", label: "Revenue", type: "currency" }],
      rows: [{ revenue: 184210 }],
    });
    expect(rows).toEqual([{ revenue: 184210 }]);
  });

  it("flattens pivot cells", () => {
    const rows = extractResultRows({
      widget: "pivot_table",
      version: 1,
      rows: [{ cells: { site: "A", clicks: 10 }, row_role: "detail" }],
    });
    expect(rows).toEqual([{ site: "A", clicks: 10 }]);
  });
});

describe("degradeWidgetSpec", () => {
  it("builds a valid tabular spec from invalid column types", () => {
    const degraded = degradeWidgetSpec({
      spec: {
        widget: "tabular",
        version: 1,
        eyebrow: "Table",
        title: "Top customers by revenue",
        columns: [{ key: "revenue", label: "Revenue", type: "currency" }],
        rows: [{ revenue: 184210 }],
      },
    });

    expect(degraded?.widget).toBe("tabular");
    expect(degraded && "rows" in degraded ? degraded.rows : []).toEqual([
      { revenue: 184210 },
    ]);
  });

  it("uses explicit rows when the widget family cannot be parsed", () => {
    const degraded = degradeWidgetSpec({
      spec: { widget: "single_number", version: 1, label: "Net revenue" },
      rows: [{ revenue: 2410000 }],
      question: "What is net revenue?",
    });

    expect(degraded?.widget).toBe("tabular");
    expect(degraded && "title" in degraded ? degraded.title : "").toBe("Net revenue");
    expect(degraded && "rows" in degraded ? degraded.rows : []).toEqual([
      { revenue: 2410000 },
    ]);
  });
});

describe("degradeToResultTable", () => {
  it("returns null when there are no rows", () => {
    expect(degradeToResultTable({ rows: [] })).toBeNull();
  });
});
