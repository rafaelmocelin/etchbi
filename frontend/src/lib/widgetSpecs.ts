import { z, type ZodType } from "zod";

const NumberFormatSchema = z.enum(["number", "currency", "percent", "compact"]);

// A chart's number format also has `points`: a difference between two rates,
// written in percentage points (0.078 reads "+7.8 pts"). Tables do not carry it.
const ChartNumberFormatSchema = z.enum([
  "number",
  "currency",
  "percent",
  "compact",
  "points",
]);

// The name of a column in the SQL result the widget was built from — mirrors
// `ResultColumnKey` in backend/widgets/specs.py. A key is a column address, so an
// empty one is never valid, and `null` has to parse because a spec serialised
// without `exclude_unset` carries explicit nulls.
const ResultColumnKeySchema = z.string().min(1);
const OptionalResultColumnKeySchema = ResultColumnKeySchema.nullable().optional();

// What the number *is*, declared by the agent instead of sniffed back out of the
// rendered string. "compact" is deliberately absent: a KPI reading "$30.56K"
// instead of "$30,560" is the defect this field exists to prevent.
const SingleNumberFormatSchema = z.enum(["number", "currency", "percent", "points"]);

type BindingEntry = readonly [name: string, key: string | null | undefined];

/** A spec's result bindings are all present or all absent, never partial.
 *
 * Absent is how every pin written before bindings existed stays valid. Partial is
 * worse than absent: it reads as addressed and then leaves the rebuild path to
 * guess the rest, which is the behaviour the keys exist to remove. Mirrors
 * `require_complete_bindings` in backend/widgets/specs.py.
 */
function checkCompleteBindings(
  widget: string,
  bindings: readonly BindingEntry[],
  ctx: z.RefinementCtx,
): void {
  if (bindings.every(([, key]) => key == null)) {
    return;
  }
  const missing = bindings
    .filter(([, key]) => key == null)
    .map(([name]) => name)
    .sort();
  if (missing.length === 0) {
    return;
  }
  ctx.addIssue({
    code: z.ZodIssueCode.custom,
    message: `${widget} result bindings must be complete or absent; missing: ${missing.join(", ")}`,
  });
}

// ─── prose ──────────────────────────────────────────────────────────────────

export const ProseSourceSchema = z
  .object({
    table: z.string().optional(),
    rows_scanned: z.number().optional(),
  })
  .strict();

export const ProseWidgetSpecSchema = z
  .object({
    widget: z.literal("prose"),
    version: z.literal(1),
    // The model's own short sentence under the visual; drawn as written.
    note: z.string().nullable().optional(),
    markdown: z.string(),
    kind: z.enum(["answer", "insight", "anomaly", "summary"]).optional(),
    source: ProseSourceSchema.optional(),
  })
  .strict();

// ─── section_heading ────────────────────────────────────────────────────────

export const SectionHeadingWidgetSpecSchema = z
  .object({
    widget: z.literal("section_heading"),
    version: z.literal(1),
    // The model's own short sentence under the visual; drawn as written.
    note: z.string().nullable().optional(),
    text: z.string().min(1),
    eyebrow: z.string().optional(),
  })
  .strict();

// ─── single_number ──────────────────────────────────────────────────────────

export const SingleNumberComparisonSchema = z
  .object({
    direction: z.enum(["up", "down"]),
    delta: z.string(),
    label: z.string(),
    baseline_value: z.string().optional(),
    baseline_key: OptionalResultColumnKeySchema,
    baseline_row_value: z.string().nullable().optional(),
    // The compared value itself, written by the backend's projection. Absent
    // on older specs, which draw the pill alone.
    baseline: z.number().nullable().optional(),
  })
  .strict();

// A strip card's comparison: its baseline sits beside it in the same row.
export const SingleNumberCardComparisonSchema = z
  .object({
    direction: z.enum(["up", "down"]),
    delta: z.string(),
    label: z.string(),
    baseline_key: ResultColumnKeySchema,
    baseline: z.number().nullable().optional(),
  })
  .strict();

// The second and later cards of a strip, each read from the one result row.
export const SingleNumberCardSchema = z
  .object({
    label: z.string(),
    value: z.string(),
    value_key: ResultColumnKeySchema,
    format: SingleNumberFormatSchema.nullable().optional(),
    comparison: SingleNumberCardComparisonSchema.nullable().optional(),
  })
  .strict();

// A strip is the headline card plus at most this many more.
const MAX_STRIP_CARDS = 7;

export const SingleNumberSparklineSchema = z
  .object({
    points: z.array(z.number()).min(2),
  })
  .strict();

export const SingleNumberMetaSchema = z
  .object({
    source: z.string().optional(),
    freshness: z.string().optional(),
  })
  .strict();

export const SingleNumberWidgetSpecSchema = z
  .object({
    widget: z.literal("single_number"),
    version: z.literal(1),
    // The model's own short sentence under the visual; drawn as written.
    note: z.string().nullable().optional(),
    source_values: z.boolean().nullable().optional(),
    eyebrow: z.string(),
    label: z.string(),
    value: z.string(),
    value_key: OptionalResultColumnKeySchema,
    row_key: OptionalResultColumnKeySchema,
    row_value: z.string().nullable().optional(),
    format: SingleNumberFormatSchema.nullable().optional(),
    good_direction: z.enum(["up", "down"]).optional(),
    comparison: SingleNumberComparisonSchema.nullable().optional(),
    cards: z.array(SingleNumberCardSchema).min(1).max(MAX_STRIP_CARDS).nullable().optional(),
    // What EtchBI could not draw of the request, stated where the reader sees it.
    caption: z.string().nullable().optional(),
    sparkline: SingleNumberSparklineSchema.optional(),
    meta: SingleNumberMetaSchema.optional(),
  })
  .strict()
  .superRefine((spec, ctx) => {
    const bindings: BindingEntry[] = [["value_key", spec.value_key]];
    if (spec.comparison != null) {
      bindings.push([
        "comparison.baseline_key",
        spec.comparison.baseline_key,
      ]);
    }
    (spec.cards ?? []).forEach((card, index) => {
      bindings.push([`cards[${index}].value_key`, card.value_key]);
      if (card.comparison != null) {
        bindings.push([
          `cards[${index}].comparison.baseline_key`,
          card.comparison.baseline_key,
        ]);
      }
    });
    checkCompleteBindings("single_number", bindings, ctx);

    // A row address is optional — a single-row result identifies itself — but
    // half of one leaves exactly the guess the keys exist to remove.
    if ((spec.row_key == null) !== (spec.row_value == null)) {
      ctx.addIssue({
        code: "custom",
        message:
          "single_number row addressing needs both row_key and row_value, or neither.",
      });
    }
    if (spec.comparison?.baseline_row_value != null) {
      if (spec.row_key == null) {
        ctx.addIssue({
          code: "custom",
          message:
            "single_number comparison.baseline_row_value names a row without a row_key saying which column identifies it.",
        });
      } else if (spec.comparison.baseline_row_value === spec.row_value) {
        ctx.addIssue({
          code: "custom",
          message:
            "single_number comparison reads the same row as its value, so the delta would always be zero.",
        });
      }
    }
  });

// ─── time_trend ─────────────────────────────────────────────────────────────

export const TimeTrendPointSchema = z
  .object({
    x: z.string(),
    // Null only in a multi-series trend, where a series with no value at this x
    // (the previous period's weeks) is drawn from its own points.
    y: z.number().nullable(),
    y_low: z.number().nullable().optional(),
    y_high: z.number().nullable().optional(),
  })
  .strict();

export const TimeTrendSeriesSchema = z
  .object({
    name: z.string(),
    points: z.array(TimeTrendPointSchema).min(1),
    value_key: OptionalResultColumnKeySchema,
  })
  .strict();

const TimeTrendSeriesFieldSchema = z.union([
  TimeTrendSeriesSchema,
  z.array(TimeTrendSeriesSchema).min(1).max(5),
]);

// Long-format rows: one line per distinct `group_key` value, its y read from
// `value_key`. Mirrors `TimeTrendPivotSpec` in backend/widgets/specs.py.
export const TimeTrendPivotSchema = z
  .object({
    group_key: ResultColumnKeySchema,
    value_key: ResultColumnKeySchema,
  })
  .strict();

export const TimeTrendComparisonPointSchema = z
  .object({
    x: z.string(),
    y: z.number(),
  })
  .strict();

export const TimeTrendComparisonSchema = z
  .object({
    name: z.string(),
    points: z.array(TimeTrendComparisonPointSchema).min(1),
    baseline_key: OptionalResultColumnKeySchema,
  })
  .strict();

export const TimeTrendWidgetSpecSchema = z
  .object({
    widget: z.literal("time_trend"),
    version: z.literal(1),
    // The model's own short sentence under the visual; drawn as written.
    note: z.string().nullable().optional(),
    source_values: z.boolean().nullable().optional(),
    eyebrow: z.string(),
    title: z.string(),
    x_label: z.string(),
    y_label: z.string(),
    x_key: OptionalResultColumnKeySchema,
    subtitle: z.string().nullable().optional(),
    y_format: ChartNumberFormatSchema.nullable().optional(),
    series: TimeTrendSeriesFieldSchema,
    // How several series share one y axis. Absent and `absolute` both mean the
    // axis as drawn — every pin written before this field existed says nothing
    // and means that. `indexed_to_peak` draws each line against its own maximum,
    // which is the only way a series in single digits stays visible beside one
    // in the thousands. The values below stay real either way: the renderer
    // scales the geometry and the tooltip keeps the true number.
    series_scaling: z.enum(["absolute", "indexed_to_peak"]).optional(),
    comparison: TimeTrendComparisonSchema.nullable().optional(),
    // Long-format rows drawn as one line per group value. The series are
    // re-derived from the rows on every projection; bound by these two columns.
    pivot: TimeTrendPivotSchema.nullable().optional(),
    caption: z.string().nullable().optional(),
  })
  .strict()
  .superRefine((spec, ctx) => {
    if (spec.pivot != null && spec.comparison != null) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["comparison"],
        message: "A pivoted time trend draws no comparison",
      });
    }
    const seriesList = Array.isArray(spec.series) ? spec.series : [spec.series];
    const isList = Array.isArray(spec.series);
    if (!isList && spec.series_scaling && spec.series_scaling !== "absolute") {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["series_scaling"],
        message:
          "Time-trend series_scaling applies to several series sharing an axis",
      });
    }
    if (!spec.source_values && seriesList.length === 1 && seriesList[0].points.some((point) => point.y === null)) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["series", "points"],
        message: "A single-series time trend needs a y at every x",
      });
    }
    const names = new Set<string>();
    seriesList.forEach((series, index) => {
      if (names.has(series.name)) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["series", Array.isArray(spec.series) ? index : "name"],
          message: "Time-trend series names must be unique",
        });
      }
      names.add(series.name);
    });

    const boundKeys = seriesList
      .map((series) => series.value_key)
      .filter((key): key is string => key != null);
    if (new Set(boundKeys).size !== boundKeys.length) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["series"],
        message: "Time-trend series must bind distinct result columns",
      });
    }

    // Mirrors `TimeTrendWidgetSpec.binding_slots` in backend/widgets/specs.py.
    const bindings: BindingEntry[] = [["x_key", spec.x_key]];
    if (spec.pivot != null) {
      bindings.push(
        ["pivot.group_key", spec.pivot.group_key],
        ["pivot.value_key", spec.pivot.value_key],
      );
    } else {
      seriesList.forEach((series, index) => {
        bindings.push([
          isList ? `series[${index}].value_key` : "series.value_key",
          series.value_key,
        ]);
      });
      if (spec.comparison != null) {
        bindings.push([
          "comparison.baseline_key",
          spec.comparison.baseline_key,
        ]);
      }
    }
    checkCompleteBindings("time_trend", bindings, ctx);

    if (seriesList.length <= 1) {
      return;
    }

    const firstXValues = seriesList[0].points.map((point) => point.x);
    seriesList.slice(1).forEach((series, seriesOffset) => {
      const currentXValues = series.points.map((point) => point.x);
      const sameXValues =
        currentXValues.length === firstXValues.length &&
        currentXValues.every((x, index) => x === firstXValues[index]);
      if (!sameXValues) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["series", seriesOffset + 1, "points"],
          message: "Multi-series time trends must share x values",
        });
      }
    });

    if (spec.comparison != null) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["comparison"],
        message: "Time-trend comparison requires a single series",
      });
    }

    if (
      seriesList.some((series) =>
        series.points.some(
          (point) => point.y_low != null || point.y_high != null,
        ),
      )
    ) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["series"],
        message: "Time-trend confidence bands require a single series",
      });
    }
  });

// ─── ranked_breakdown ───────────────────────────────────────────────────────

export const RankedBreakdownItemDeltaSchema = z
  .object({
    direction: z.enum(["up", "down"]),
    text: z.string(),
  })
  .strict();

export const RankedBreakdownSeriesValueSchema = z
  .object({
    name: z.string(),
    value: z.number(),
    value_key: OptionalResultColumnKeySchema,
  })
  .strict();

export const RankedBreakdownItemSchema = z
  .object({
    label: z.string(),
    value: z.number().nullable().optional(),
    series: z.array(RankedBreakdownSeriesValueSchema).nullable().optional(),
    delta: RankedBreakdownItemDeltaSchema.nullable().optional(),
    // The same measure over the comparison period, read from the widget's
    // `comparison.baseline_key`. Absent when the row had no baseline.
    baseline: z.number().nullable().optional(),
    // What is shown after the bar's value (its change, its count), read from the
    // widget's `detail_key`. Absent when the row had none.
    detail: z.number().nullable().optional(),
    detail_text: z.string().nullable().optional(),
  })
  .strict()
  .superRefine((item, ctx) => {
    const hasSeries = item.series != null;
    const hasValue = item.value != null || (!hasSeries && item.value === null);
    if (hasValue && hasSeries) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["value"],
        message: "Use either 'value' or 'series' per item, not both",
      });
    }
    if (!hasValue && !hasSeries) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["value"],
        message: "Each item requires 'value' or 'series'",
      });
    }
    if (hasSeries && item.delta != null) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["delta"],
        message: "Delta is not supported for multi-series items",
      });
    }
    if (hasSeries && item.baseline != null) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["baseline"],
        message: "Baseline is not supported for multi-series items",
      });
    }
    if (item.detail_text != null && item.detail != null) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["detail_text"],
        message: "A bar has one detail value",
      });
    }
    if (hasSeries && (item.detail != null || item.detail_text != null)) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["detail"],
        message: "Detail is not supported for multi-series items",
      });
    }
  });

// The reference each bar is compared with. The values live on the items
// (`baseline`); this names them and binds the column they are read from.
export const RankedBreakdownComparisonSchema = z
  .object({
    name: z.string(),
    baseline_key: OptionalResultColumnKeySchema,
  })
  .strict();

export const RankedBreakdownWidgetSpecSchema = z
  .object({
    widget: z.literal("ranked_breakdown"),
    version: z.literal(1),
    // The model's own short sentence under the visual; drawn as written.
    note: z.string().nullable().optional(),
    source_values: z.boolean().nullable().optional(),
    eyebrow: z.string(),
    title: z.string(),
    x_label: z.string(),
    label_key: OptionalResultColumnKeySchema,
    value_key: OptionalResultColumnKeySchema,
    subtitle: z.string().nullable().optional(),
    total: z.string().nullable().optional(),
    total_items: z.number().optional(),
    value_format: ChartNumberFormatSchema.nullable().optional(),
    comparison: RankedBreakdownComparisonSchema.nullable().optional(),
    // The result column shown after each bar's value, and how it is written.
    detail_key: OptionalResultColumnKeySchema,
    detail_format: ChartNumberFormatSchema.nullable().optional(),
    // True when the detail is a change: positives read with a "+" too.
    detail_signed: z.boolean().nullable().optional(),
    caption: z.string().nullable().optional(),
    highlight_label: z.string().optional(),
    items: z.array(RankedBreakdownItemSchema).min(1),
  })
  .strict()
  .superRefine((spec, ctx) => {
    const multiItems = spec.items.filter((item) => item.series != null);
    const singleItems = spec.items.filter((item) => item.series == null);
    if (!spec.source_values && singleItems.some((item) => item.value == null)) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["items"],
        message: "Each item requires 'value' or 'series'",
      });
    }

    if (multiItems.length > 0 && singleItems.length > 0) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["items"],
        message: "Cannot mix single-value and multi-series items",
      });
      return;
    }

    const bindings: BindingEntry[] = [["label_key", spec.label_key]];
    if (multiItems.length === 0) {
      bindings.push(["value_key", spec.value_key]);
    } else {
      multiItems[0].series!.forEach((series, index) => {
        bindings.push([`series[${index}].value_key`, series.value_key]);
      });
    }
    if (spec.comparison != null) {
      bindings.push([
        "comparison.baseline_key",
        spec.comparison.baseline_key,
      ]);
    }
    if (spec.detail_key != null || spec.items.some((item) => item.detail != null || item.detail_text != null)) {
      bindings.push(["detail_key", spec.detail_key]);
    }
    checkCompleteBindings("ranked_breakdown", bindings, ctx);

    if (multiItems.length === 0) {
      return;
    }

    if (spec.comparison != null) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["comparison"],
        message: "Ranked-breakdown comparison requires single-value items",
      });
    }

    if (
      spec.detail_key != null ||
      spec.detail_format != null ||
      spec.detail_signed != null
    ) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["detail_key"],
        message: "Ranked-breakdown detail requires single-value items",
      });
    }

    if (spec.total != null) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["total"],
        message: "Multi-series mode does not support 'total'",
      });
    }

    if (spec.value_key != null) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["value_key"],
        message:
          "Multi-series mode binds each series' own value_key, not the widget-level value_key",
      });
    }

    const firstNames = multiItems[0].series!.map((s) => s.name);
    if (firstNames.length < 2 || firstNames.length > 5) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["items", 0, "series"],
        message: "Multi-series items must have 2-5 series values",
      });
    }

    const firstNameSet = new Set(firstNames);
    if (firstNameSet.size !== firstNames.length) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["items", 0, "series"],
        message: "Series names within an item must be unique",
      });
    }

    const firstKeys = multiItems[0].series!.map((s) => s.value_key ?? null);
    multiItems.slice(1).forEach((item, index) => {
      const names = item.series!.map((s) => s.name);
      const same =
        names.length === firstNames.length &&
        names.every((name, i) => name === firstNames[i]);
      if (!same) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["items", index + 1, "series"],
          message:
          "All items must share the same series names in the same order",
        });
      }

      const keys = item.series!.map((s) => s.value_key ?? null);
      const sameKeys =
        keys.length === firstKeys.length &&
        keys.every((key, i) => key === firstKeys[i]);
      if (!sameKeys) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["items", index + 1, "series"],
          message:
            "All items must bind the same result column per series; a series cannot read one column on one row and another on the next",
        });
      }
    });
  });

// ─── tabular ────────────────────────────────────────────────────────────────

const TabularCellValueSchema = z.union([z.string(), z.number(), z.null()]);

const ConditionalFormattingRuleSchema = z
  .object({
    column_key: z.string(),
    operator: z.enum(["lt", "lte", "gt", "gte", "eq"]),
    value: z.number(),
    tone: z.enum(["ochre", "crimson", "sage"]),
    scope: z.enum(["cell", "row"]).nullable().optional(),
    row_role: z.enum(["detail", "subtotal", "total"]).nullable().optional(),
  })
  .strict();

const TabularColumnKindSchema = z.enum([
  "text",
  "number",
  "currency",
  "percent",
  "compact",
  "category",
  "share",
  "delta",
  "date",
]);

export const TabularColumnSchema = z
  .object({
    key: z.string(),
    label: z.string(),
    type: z.enum(["string", "number"]),
    kind: TabularColumnKindSchema.nullable().optional(),
    format: NumberFormatSchema.nullable().optional(),
    share_max: z.number().optional(),
  })
  .strict();

export const TabularWidgetSpecSchema = z
  .object({
    widget: z.literal("tabular"),
    version: z.literal(1),
    // The model's own short sentence under the visual; drawn as written.
    note: z.string().nullable().optional(),
    source_values: z.boolean().nullable().optional(),
    eyebrow: z.string(),
    title: z.string(),
    subtitle: z.string().nullable().optional(),
    caption: z.string().nullable().optional(),
    total_rows: z.number().optional(),
    columns: z.array(TabularColumnSchema).min(1),
    rows: z.array(z.record(z.string(), TabularCellValueSchema)).min(1),
    conditional_formatting: z
      .array(ConditionalFormattingRuleSchema)
      .min(1)
      .max(8)
      .nullable()
      .optional(),
  })
  .strict()
  .superRefine((spec, ctx) => {
    const columnsByKey = new Map(
      spec.columns.map((column) => [column.key, column] as const),
    );
    spec.conditional_formatting?.forEach((rule, index) => {
      const column = columnsByKey.get(rule.column_key);
      if (!column) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["conditional_formatting", index, "column_key"],
          message:
            "Conditional-formatting rules must reference an existing column",
        });
        return;
      }
      if (column.type !== "number") {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["conditional_formatting", index, "column_key"],
          message: "Conditional-formatting rules require numeric columns",
        });
      }
      if (rule.row_role != null) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["conditional_formatting", index, "row_role"],
          message:
            "Tabular conditional-formatting rules must not set row_role",
        });
      }
    });
  });

// ─── pivot_table ────────────────────────────────────────────────────────────

const PivotTableColumnFormatSchema = z.enum([
  "string",
  "integer",
  "number",
  "percent",
  "ratio",
  "currency",
]);

export const PivotTableColumnSchema = z
  .object({
    key: z.string(),
    label: z.string(),
    format: PivotTableColumnFormatSchema,
  })
  .strict();

const PivotTableCellsSchema = z.record(z.string(), TabularCellValueSchema);

// Detail and subtotal rows always carry their group value; the grand-total
// row never does (aggregation happens in SQL — the renderer only displays).
export const PivotTableGroupedRowSchema = z
  .object({
    row_role: z.enum(["detail", "subtotal"]),
    group: z.string(),
    cells: PivotTableCellsSchema,
  })
  .strict();

export const PivotTableTotalRowSchema = z
  .object({
    row_role: z.literal("total"),
    group: z.null().optional(),
    cells: PivotTableCellsSchema,
  })
  .strict();

export const PivotTableRowSchema = z.union([
  PivotTableGroupedRowSchema,
  PivotTableTotalRowSchema,
]);

export const PivotTableWidgetSpecSchema = z
  .object({
    widget: z.literal("pivot_table"),
    version: z.literal(1),
    // The model's own short sentence under the visual; drawn as written.
    note: z.string().nullable().optional(),
    eyebrow: z.string(),
    title: z.string(),
    subtitle: z.string().nullable().optional(),
    group_label: z.string(),
    group_key: z.string(),
    columns: z.array(PivotTableColumnSchema).min(1),
    rows: z.array(PivotTableRowSchema).min(1),
    conditional_formatting: z
      .array(ConditionalFormattingRuleSchema)
      .min(1)
      .max(8)
      .nullable()
      .optional(),
  })
  .strict()
  .superRefine((spec, ctx) => {
    if (spec.group_key === "row_role") {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["group_key"],
        message: "group_key must not use the reserved row_role key",
      });
    }
    if (spec.columns.some((column) => column.key === spec.group_key)) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["group_key"],
        message:
          "group_key must reference the grouping dimension, not a column key",
      });
    }

    const expectedKeys = new Set(spec.columns.map((column) => column.key));
    const columnsByKey = new Map(
      spec.columns.map((column) => [column.key, column] as const),
    );
    spec.rows.forEach((row, index) => {
      const actualKeys = new Set(Object.keys(row.cells));
      const missing = [...expectedKeys].filter((key) => !actualKeys.has(key));
      const extra = [...actualKeys].filter((key) => !expectedKeys.has(key));
      if (missing.length === 0 && extra.length === 0) {
        return;
      }
      const details = [
        missing.length > 0 ? `missing: ${missing.join(", ")}` : null,
        extra.length > 0 ? `unexpected: ${extra.join(", ")}` : null,
      ]
        .filter(Boolean)
        .join("; ");
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["rows", index, "cells"],
        message: `Pivot-table row cells must match the declared columns exactly (${details})`,
      });
    });

    spec.conditional_formatting?.forEach((rule, index) => {
      const column = columnsByKey.get(rule.column_key);
      if (!column) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["conditional_formatting", index, "column_key"],
          message:
            "Conditional-formatting rules must reference an existing column",
        });
        return;
      }
      if (column.format === "string") {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["conditional_formatting", index, "column_key"],
          message: "Conditional-formatting rules require numeric columns",
        });
      }
    });
  });

// ─── union + exports ─────────────────────────────────────────────────────────

export const WidgetSpecSchema = z.discriminatedUnion("widget", [
  ProseWidgetSpecSchema,
  SectionHeadingWidgetSpecSchema,
  SingleNumberWidgetSpecSchema,
  TimeTrendWidgetSpecSchema,
  RankedBreakdownWidgetSpecSchema,
  TabularWidgetSpecSchema,
  PivotTableWidgetSpecSchema,
]);

export type ProseWidgetSpec = z.infer<typeof ProseWidgetSpecSchema>;
export type SectionHeadingWidgetSpec = z.infer<typeof SectionHeadingWidgetSpecSchema>;
export type SingleNumberWidgetSpec = z.infer<typeof SingleNumberWidgetSpecSchema>;
export type TimeTrendWidgetSpec = z.infer<typeof TimeTrendWidgetSpecSchema>;
export type RankedBreakdownItemDelta = z.infer<typeof RankedBreakdownItemDeltaSchema>;
export type RankedBreakdownSeriesValue = z.infer<typeof RankedBreakdownSeriesValueSchema>;
export type RankedBreakdownWidgetSpec = z.infer<typeof RankedBreakdownWidgetSpecSchema>;
export type TabularColumn = z.infer<typeof TabularColumnSchema>;
export type TabularColumnKind = z.infer<typeof TabularColumnKindSchema>;
export type ConditionalFormattingRule = z.infer<
  typeof ConditionalFormattingRuleSchema
>;
export type NumberFormat = z.infer<typeof NumberFormatSchema>;
export type ChartNumberFormat = z.infer<typeof ChartNumberFormatSchema>;
export type SingleNumberFormat = z.infer<typeof SingleNumberFormatSchema>;
export type TabularWidgetSpec = z.infer<typeof TabularWidgetSpecSchema>;
export type PivotTableColumn = z.infer<typeof PivotTableColumnSchema>;
export type PivotTableColumnFormat = z.infer<typeof PivotTableColumnFormatSchema>;
export type PivotTableRow = z.infer<typeof PivotTableRowSchema>;
export type PivotTableWidgetSpec = z.infer<typeof PivotTableWidgetSpecSchema>;
export type WidgetSpec = z.infer<typeof WidgetSpecSchema>;

export const WIDGET_SCHEMAS: Record<string, ZodType> = {
  prose: ProseWidgetSpecSchema,
  section_heading: SectionHeadingWidgetSpecSchema,
  single_number: SingleNumberWidgetSpecSchema,
  time_trend: TimeTrendWidgetSpecSchema,
  ranked_breakdown: RankedBreakdownWidgetSpecSchema,
  tabular: TabularWidgetSpecSchema,
  pivot_table: PivotTableWidgetSpecSchema,
};
