const ROW_ROLE_KEY = "row_role";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function detailRowsOnly(rows: Record<string, unknown>[]): Record<string, unknown>[] {
  return rows.filter((row) => {
    const role = row[ROW_ROLE_KEY];
    return role == null || role === "detail";
  });
}

function flattenPivotRow(row: Record<string, unknown>): Record<string, unknown> | null {
  const cells = row.cells;
  if (isRecord(cells)) {
    return { ...cells };
  }
  return row;
}

function rowsFromTabularSpec(spec: Record<string, unknown>): Record<string, unknown>[] | null {
  const rows = spec.rows;
  if (!Array.isArray(rows) || rows.length === 0) {
    return null;
  }
  const normalized = rows.filter(isRecord).map((row) => {
    const copy = { ...row };
    if (spec.source_values !== true) delete copy[ROW_ROLE_KEY];
    return copy;
  });
  return normalized.length > 0 ? normalized : null;
}

function rowsFromPivotSpec(spec: Record<string, unknown>): Record<string, unknown>[] | null {
  const rows = spec.rows;
  if (!Array.isArray(rows) || rows.length === 0) {
    return null;
  }
  const flattened = detailRowsOnly(rows.filter(isRecord))
    .map(flattenPivotRow)
    .filter((row): row is Record<string, unknown> => row != null);
  return flattened.length > 0 ? flattened : null;
}

function rowsFromRankedBreakdown(spec: Record<string, unknown>): Record<string, unknown>[] | null {
  const items = spec.items;
  if (!Array.isArray(items) || items.length === 0) {
    return null;
  }
  const labelKey = typeof spec.label_key === "string" ? spec.label_key : "label";
  const valueKey = typeof spec.value_key === "string" ? spec.value_key : "value";
  const rows: Record<string, unknown>[] = [];
  for (const item of items) {
    if (!isRecord(item)) continue;
    rows.push({
      [labelKey]: item.label ?? item.name,
      [valueKey]: item.value,
    });
  }
  return rows.length > 0 ? rows : null;
}

function rowsFromSingleNumber(spec: Record<string, unknown>): Record<string, unknown>[] | null {
  const valueKey =
    typeof spec.value_key === "string" && spec.value_key.trim()
      ? spec.value_key
      : "value";
  if (!("value" in spec)) {
    return null;
  }
  return [{ [valueKey]: spec.value }];
}

/** Rows we can still show when the declared widget spec will not parse or render. */
export function extractResultRows(
  spec: unknown,
  explicitRows?: Record<string, unknown>[] | null,
): Record<string, unknown>[] | null {
  if (Array.isArray(explicitRows) && explicitRows.length > 0) {
    const rows = explicitRows.filter(isRecord);
    return isRecord(spec) && spec.source_values === true ? rows : detailRowsOnly(rows);
  }
  if (!isRecord(spec)) {
    return null;
  }

  const widget = String(spec.widget ?? "").split("@")[0];
  switch (widget) {
    case "tabular":
      return rowsFromTabularSpec(spec);
    case "pivot_table":
      return rowsFromPivotSpec(spec);
    case "ranked_breakdown":
      return rowsFromRankedBreakdown(spec);
    case "single_number":
      return rowsFromSingleNumber(spec);
    default:
      return rowsFromTabularSpec(spec) ?? rowsFromPivotSpec(spec);
  }
}
