import type { CSSProperties } from "react";

import type { ConditionalFormattingRule, PivotTableRow } from "@/lib/widgetSpecs";

type CellValue = string | number | null | undefined;
type Scope = "cell" | "row";

const TONE_COLORS: Record<ConditionalFormattingRule["tone"], string> = {
  ochre: "var(--warning)",
  crimson: "var(--negative)",
  sage: "var(--positive)",
};

const TONE_STYLES: Record<ConditionalFormattingRule["tone"], CSSProperties> = {
  ochre: {
    background: toneBackground("ochre"),
  },
  crimson: {
    background: toneBackground("crimson"),
  },
  sage: {
    background: toneBackground("sage"),
  },
};

function toneBackground(
  tone: ConditionalFormattingRule["tone"],
  base: string = "transparent",
): string {
  const strength = tone === "crimson" ? "14%" : "16%";
  return `color-mix(in srgb, ${TONE_COLORS[tone]} ${strength}, ${base})`;
}

function matchesOperator(
  value: number,
  operator: ConditionalFormattingRule["operator"],
  threshold: number,
): boolean {
  switch (operator) {
    case "lt":
      return value < threshold;
    case "lte":
      return value <= threshold;
    case "gt":
      return value > threshold;
    case "gte":
      return value >= threshold;
    case "eq":
      return value === threshold;
  }
}

export function matchingConditionalFormattingTone(
  rules: ConditionalFormattingRule[] | null | undefined,
  row: Record<string, CellValue>,
  scope: Scope,
  columnKey?: string,
  rowRole?: PivotTableRow["row_role"],
): ConditionalFormattingRule["tone"] | null {
  let matchedTone: ConditionalFormattingRule["tone"] | null = null;
  for (const rule of rules ?? []) {
    const ruleScope = rule.scope ?? "cell";
    if (ruleScope !== scope) continue;
    if (scope === "cell" && rule.column_key !== columnKey) continue;
    if (rule.row_role != null && rule.row_role !== rowRole) continue;

    const value = row[rule.column_key];
    if (
      typeof value === "number" &&
      Number.isFinite(value) &&
      matchesOperator(value, rule.operator, rule.value)
    ) {
      matchedTone = rule.tone;
    }
  }
  return matchedTone;
}

export function conditionalFormattingStyle(
  tone: ConditionalFormattingRule["tone"] | null,
  baseBackground?: string,
): CSSProperties | undefined {
  if (tone == null) return undefined;
  if (baseBackground == null) return TONE_STYLES[tone];
  return { background: toneBackground(tone, baseBackground) };
}
