import type { ReactNode } from "react";

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type {
  PivotTableColumn,
  PivotTableRow,
  PivotTableWidgetSpec,
} from "@/lib/widgetSpecs";
import { cn } from "@/lib/utils";
import {
  conditionalFormattingStyle,
  matchingConditionalFormattingTone,
} from "@/widgets/conditionalFormatting";
import { formatPivotPreviewCell } from "@/widgets/formatPreviewCell";

export interface PivotTableProps {
  spec: PivotTableWidgetSpec;
  suppressTitle?: boolean;
}

type CellValue = string | number | null;

/** Headers stay put while rows scroll; their look is `.widget-th` in widgets.css. */
const stickyHeaderStyle = { position: "sticky", top: 0, zIndex: 2 } as const;

function isNumericFormat(format: PivotTableColumn["format"]): boolean {
  return format !== "string";
}

/**
 * A pivot cell goes through the shared measure rules like every other measure.
 *
 * It used to hold its own `Intl` formatters, so a pivot printed `12.4` where a
 * table printed `12.4` but `1234.5` where the table said `1,234.5`, and a ratio
 * kept a decimal the rest of the product had already rounded away. The pivot's
 * `format` vocabulary is wider than the chart one, and `formatNumber` now covers
 * all of it.
 */
function formatCell(value: CellValue | undefined, column: PivotTableColumn) {
  return formatPivotPreviewCell(value, column);
}

function rowLabelFallback(row: PivotTableRow): string | null {
  if (row.row_role === "subtotal") return "Subtotal";
  if (row.row_role === "total") return "Grand total";
  return null;
}

// Subtotal and grand-total rows arrive as real SQL result rows (ADR 0003):
// this component only styles them — it never computes an aggregate. A subtotal
// has a soft rule above it; the grand total an ink rule and a highlight fill
// (`.widget-pivot-subtotal`, `.widget-pivot-total` in widgets.css).

// Grand-total rows carry a highlight background; a conditional-formatting
// tone must blend *over* it rather than replace it so the total emphasis
// is preserved when a row-scope or cell-scope rule matches.
function toneBase(rowRole: PivotTableRow["row_role"]): string | undefined {
  return rowRole === "total" ? "var(--highlight)" : undefined;
}

export function PivotTable({ spec, suppressTitle = false }: PivotTableProps) {
  const renderedRows: ReactNode[] = [];
  let currentGroup: string | null = null;

  spec.rows.forEach((row, index) => {
    const rowGroup = row.row_role === "total" ? null : (row.group ?? null);

    if (row.row_role !== "total" && rowGroup !== currentGroup) {
      currentGroup = rowGroup;
      renderedRows.push(
        <TableRow
          className="widget-pivot-group hover:bg-transparent"
          data-row-role="group-header"
          key={`${spec.title}-group-${index}`}
        >
          <TableCell
            className="widget-td px-3 py-2 text-[length:var(--text-small)] font-semibold"
            colSpan={spec.columns.length}
          >
            {rowGroup}
          </TableCell>
        </TableRow>,
      );
    }

    const isEmphasized = row.row_role !== "detail";
    const rowTone = matchingConditionalFormattingTone(
      spec.conditional_formatting,
      row.cells,
      "row",
      undefined,
      row.row_role,
    );
    renderedRows.push(
      <TableRow
        className={cn(
          "transition-colors",
          row.row_role === "subtotal" && "widget-pivot-subtotal",
          row.row_role === "total" && "widget-pivot-total",
          row.row_role !== "detail" && "hover:bg-transparent",
        )}
        data-formatting-tone={rowTone ?? undefined}
        data-row-role={row.row_role}
        key={`${spec.title}-row-${index}`}
        style={conditionalFormattingStyle(rowTone, toneBase(row.row_role))}
      >
        {spec.columns.map((column, columnIndex) => {
          const value = row.cells[column.key];
          const isFirstColumn = columnIndex === 0;
          const label =
            isFirstColumn && value == null
              ? rowLabelFallback(row)
              : null;
          const cellTone = matchingConditionalFormattingTone(
            spec.conditional_formatting,
            row.cells,
            "cell",
            column.key,
            row.row_role,
          );
          return (
            <TableCell
              className={cn(
                "widget-td px-3 py-2.5",
                isNumericFormat(column.format) && "figures text-right",
                row.row_role === "subtotal" && "font-semibold",
                row.row_role === "total" && "font-bold",
                isEmphasized && label != null && "text-ink-soft",
              )}
              data-formatting-tone={cellTone ?? undefined}
              key={column.key}
              style={conditionalFormattingStyle(cellTone, toneBase(row.row_role))}
            >
              {label ?? formatCell(value, column)}
            </TableCell>
          );
        })}
      </TableRow>,
    );
  });

  return (
    <section className="widget-frame">
      {suppressTitle ? null : <h3 className="widget-title">{spec.title}</h3>}
      {spec.subtitle && !suppressTitle ? (
        <p className="widget-subtitle mt-1">{spec.subtitle}</p>
      ) : null}
      <p className={`${suppressTitle ? "mt-2" : "mt-1"} widget-card-note`}>
        Grouped by {spec.group_label}
      </p>
      <div className={suppressTitle ? "mt-0" : "mt-4"}>
        <Table className="widget-table">
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              {spec.columns.map((column) => (
                <TableHead
                  className={cn(
                    "widget-th px-3 py-2.5 uppercase",
                    isNumericFormat(column.format) ? "text-right" : "text-left",
                  )}
                  key={column.key}
                  style={stickyHeaderStyle}
                >
                  {column.label}
                </TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>{renderedRows}</TableBody>
        </Table>
      </div>
    </section>
  );
}
