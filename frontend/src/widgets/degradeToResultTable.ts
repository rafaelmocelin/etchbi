import {
  WidgetSpecSchema,
  type TabularColumn,
  type WidgetSpec,
} from "@/lib/widgetSpecs";
import { extractResultRows } from "@/widgets/extractResultRows";
import { fillMissingTabularFormats } from "@/widgets/fillMissingFormats";

export interface ColumnOverlay {
  key: string;
  label?: string | null;
  type?: string | null;
  format?: string | null;
  hidden?: boolean;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function titleCaseLabel(key: string): string {
  return key.replace(/_/g, " ").replace(/\b\w/g, (char) => char.toUpperCase());
}

function strField(spec: Record<string, unknown>, key: string): string | undefined {
  const value = spec[key];
  return typeof value === "string" && value.trim() ? value.trim() : undefined;
}

/** Carry labels/formats/hidden flags from a broken spec onto a derived table. */
export function extractColumnOverlay(spec: unknown): ColumnOverlay[] {
  if (!isRecord(spec)) {
    return [];
  }
  const columns = spec.columns;
  if (!Array.isArray(columns)) {
    return [];
  }
  const overlay: ColumnOverlay[] = [];
  for (const column of columns) {
    if (!isRecord(column)) continue;
    const key = column.key;
    if (typeof key !== "string" || !key) continue;
    let type = typeof column.type === "string" ? column.type : null;
    let format = typeof column.format === "string" ? column.format : null;
    if (type?.toLowerCase() === "percent") {
      type = "number";
      format = format ?? "percent";
    }
    overlay.push({
      key,
      label: typeof column.label === "string" ? column.label : null,
      type,
      format,
      hidden: Boolean(column.hidden),
    });
  }
  return overlay;
}

function tabularTypeFromOverlay(overlay: ColumnOverlay | undefined): "string" | "number" {
  const declared = overlay?.type?.toLowerCase();
  if (declared === "string") {
    return "string";
  }
  return "number";
}

function resolveTitle(
  spec: Record<string, unknown> | null,
  question: string | undefined,
): string {
  if (spec) {
    const fromSpec =
      strField(spec, "title") ??
      strField(spec, "label") ??
      strField(spec, "markdown");
    if (fromSpec) {
      return fromSpec;
    }
  }
  if (question?.trim()) {
    return question.trim().replace(/\?$/, "");
  }
  return "Result";
}

/** Last-resort never-blank fallback mirroring backend `_degrade_to_result_table`. */
export function degradeToResultTable(input: {
  rows: Record<string, unknown>[];
  overlay?: ColumnOverlay[];
  spec?: unknown;
  question?: string;
}): WidgetSpec | null {
  const { rows, overlay = [], spec, question } = input;
  if (rows.length === 0) {
    return null;
  }

  const specRecord = isRecord(spec) ? spec : null;
  const sourceValues = specRecord?.source_values === true;
  const overlayByKey = new Map(overlay.map((entry) => [entry.key, entry]));
  const firstRow = rows[0] ?? {};
  const orderedKeys = Object.keys(firstRow).filter(
    (key) => (sourceValues || key !== "row_role") && !overlayByKey.get(key)?.hidden,
  );
  if (orderedKeys.length === 0) {
    return null;
  }

  const columns: TabularColumn[] = orderedKeys.map((key) => {
    const entry = overlayByKey.get(key);
    return {
      key,
      label: entry?.label?.trim() || titleCaseLabel(key),
      type: tabularTypeFromOverlay(entry),
      ...(entry?.format ? { format: entry.format as TabularColumn["format"] } : {}),
    };
  });

  const filledColumns = sourceValues ? columns : fillMissingTabularFormats(columns, rows);
  const candidate = {
    widget: "tabular" as const,
    version: 1 as const,
    eyebrow: (specRecord && strField(specRecord, "eyebrow")) || "Table",
    title: resolveTitle(specRecord, question),
    ...(specRecord && strField(specRecord, "subtitle")
      ? { subtitle: strField(specRecord, "subtitle") }
      : {}),
    ...(sourceValues ? { source_values: true } : {}),
    columns: filledColumns,
    rows: rows.map((row) => {
      const out: Record<string, unknown> = {};
      for (const key of orderedKeys) {
        out[key] = row[key] ?? null;
      }
      return out;
    }),
  };

  const parsed = WidgetSpecSchema.safeParse(candidate);
  return parsed.success ? parsed.data : null;
}

export function degradeWidgetSpec(input: {
  spec: unknown;
  rows?: Record<string, unknown>[] | null;
  question?: string;
}): WidgetSpec | null {
  const extractedRows = extractResultRows(input.spec, input.rows);
  if (!extractedRows) {
    return null;
  }
  return degradeToResultTable({
    rows: extractedRows,
    overlay: extractColumnOverlay(input.spec),
    spec: input.spec,
    question: input.question,
  });
}
