import { useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { ArrowDown, ArrowUp, ChevronsUpDown } from "lucide-react";

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { TabularColumn, TabularWidgetSpec } from "@/lib/widgetSpecs";
import { cn } from "@/lib/utils";
import { deltaTone } from "@/widgets/chartPalette";
import {
  conditionalFormattingStyle,
  matchingConditionalFormattingTone,
} from "@/widgets/conditionalFormatting";
import { formatNumber } from "@/widgets/formatNumber";
import { formatTabularPreviewCell } from "@/widgets/formatPreviewCell";
import { moveKey } from "@/widgets/columnOrder";

export interface TabularProps {
  spec: TabularWidgetSpec;
  suppressTitle?: boolean;
  /** When set, headers can be dragged to a new order. Click still sorts. */
  onReorderColumns?: (orderedKeys: string[]) => void;
}

type CellValue = string | number | null;
type SortDirection = "asc" | "desc";
type SortState = { key: string; direction: SortDirection };

const cellValueCollator = new Intl.Collator("en-US", {
  numeric: true,
  sensitivity: "base",
});

/** Headers stay put while rows scroll; their look is `.widget-th` in widgets.css. */
const stickyHeaderStyle = { position: "sticky", top: 0, zIndex: 2 } as const;

const DRAG_THRESHOLD_PX = 8;

type PointerDrag = {
  key: string;
  pointerId: number;
  startX: number;
  startY: number;
  dragging: boolean;
};

function resolveKind(col: TabularColumn): NonNullable<TabularColumn["kind"]> {
  if (col.kind) return col.kind;
  return col.type === "number" ? "number" : "text";
}

function isRightAlignedKind(kind: TabularColumn["kind"] | undefined): boolean {
  return (
    kind === "number" ||
    kind === "currency" ||
    kind === "percent" ||
    kind === "compact" ||
    kind === "delta"
  );
}

function timestampMillis(value: string): number | null {
  if (!/^\d{4}-\d{2}-\d{2}/.test(value)) return null;

  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function compareCellValues(
  left: CellValue | undefined,
  right: CellValue | undefined,
  direction: SortDirection,
): number {
  const leftMissing = left == null;
  const rightMissing = right == null;
  if (leftMissing && rightMissing) return 0;
  if (leftMissing) return 1;
  if (rightMissing) return -1;

  let result: number;
  if (typeof left === "number" && typeof right === "number") {
    result = left - right;
  } else if (typeof left === "string" && typeof right === "string") {
    const leftDate = timestampMillis(left);
    const rightDate = timestampMillis(right);
    result =
      leftDate != null && rightDate != null
        ? leftDate - rightDate
        : cellValueCollator.compare(left, right);
  } else {
    result = cellValueCollator.compare(String(left), String(right));
  }

  return direction === "asc" ? result : -result;
}

function nextSortState(previous: SortState | null, key: string): SortState {
  if (previous?.key === key) {
    return { key, direction: previous.direction === "asc" ? "desc" : "asc" };
  }
  return { key, direction: "asc" };
}

function SortIndicator({ direction }: { direction: SortDirection | null }) {
  if (direction === "asc") {
    return <ArrowUp aria-hidden size={14} />;
  }
  if (direction === "desc") {
    return <ArrowDown aria-hidden size={14} />;
  }
  return (
    <ChevronsUpDown
      aria-hidden
      className="opacity-45 transition-opacity group-hover:opacity-75"
      size={14}
    />
  );
}

function columnMax(
  column: TabularColumn,
  rows: Array<Record<string, CellValue>>,
): number {
  if (column.share_max != null) return column.share_max;
  let max = 0;
  for (const row of rows) {
    const v = row[column.key];
    if (typeof v === "number" && Number.isFinite(v)) {
      if (Math.abs(v) > max) max = Math.abs(v);
    }
  }
  return max || 1;
}

function CategoryPill({ value }: { value: string }) {
  return (
    <span className="widget-pill">{value}</span>
  );
}

function DeltaCell({ value }: { value: number }) {
  const isPositive = value >= 0;
  const color = deltaTone(isPositive).fg;
  const sign = isPositive ? "+" : "−";
  return (
    <span
      className="figures"
      style={{ color }}
    >
      {sign}
      {/* Already a percentage figure, so it is grouped and bounded rather than
          re-scaled — this cell used to interpolate the raw number, which is how
          a delta could read "−1234.5678%". */}
      {formatNumber(Math.abs(value), "number")}%
    </span>
  );
}

function ShareBar({ value, max }: { value: number; max: number }) {
  const pct = Math.max(2, Math.min(100, (Math.abs(value) / max) * 100));
  return (
    <div className="widget-share">
      <span style={{ width: `${pct}%` }} />
    </div>
  );
}

function renderCell(
  value: CellValue, column: TabularColumn, max: number, sourceValues?: boolean | null,
) {
  if (sourceValues) return formatTabularPreviewCell(value, column, true);
  const kind = resolveKind(column);

  if (value == null) return "—";

  switch (kind) {
    case "share":
      return typeof value === "number" ? <ShareBar value={value} max={max} /> : "—";
    case "delta":
      return typeof value === "number" ? <DeltaCell value={value} /> : formatTabularPreviewCell(value, column);
    case "category":
      return <CategoryPill value={formatTabularPreviewCell(value, column)} />;
    case "currency":
    case "percent":
    case "compact":
    case "number":
    case "date":
    case "text":
    default:
      return formatTabularPreviewCell(value, column);
  }
}

export function Tabular({
  spec,
  suppressTitle = false,
  onReorderColumns,
}: TabularProps) {
  const [sort, setSort] = useState<SortState | null>(null);
  const [dragKey, setDragKey] = useState<string | null>(null);
  const [dropKey, setDropKey] = useState<string | null>(null);
  const dragKeyRef = useRef<string | null>(null);
  const pointerDragRef = useRef<PointerDrag | null>(null);
  const headerElsRef = useRef<Map<string, HTMLElement>>(new Map());
  const suppressSortClickRef = useRef(false);
  const reorderable = Boolean(onReorderColumns);
  const totalRows = spec.total_rows ?? spec.rows.length;
  const showFooter = totalRows > spec.rows.length;
  const columns = spec.columns;
  const activeSort =
    sort && columns.some((column) => column.key === sort.key) ? sort : null;
  const sortedRows = useMemo(() => {
    const indexedRows = spec.rows.map((row, index) => ({ row, index }));
    if (!activeSort) return indexedRows;

    return indexedRows.sort((left, right) => {
      const result = compareCellValues(
        left.row[activeSort.key],
        right.row[activeSort.key],
        activeSort.direction,
      );
      return result || left.index - right.index;
    });
  }, [activeSort, spec.rows]);

  const shareMaxes: Record<string, number> = {};
  for (const col of columns) {
    if (resolveKind(col) === "share") {
      shareMaxes[col.key] = columnMax(col, spec.rows);
    }
  }

  function clearDragState() {
    dragKeyRef.current = null;
    pointerDragRef.current = null;
    setDragKey(null);
    setDropKey(null);
  }

  function hitTestColumn(clientX: number, clientY: number): string | null {
    for (const [key, el] of headerElsRef.current) {
      const rect = el.getBoundingClientRect();
      if (
        clientX >= rect.left &&
        clientX <= rect.right &&
        clientY >= rect.top &&
        clientY <= rect.bottom
      ) {
        return key;
      }
    }
    return null;
  }

  function handleDrop(targetKey: string) {
    const fromKey = dragKeyRef.current;
    if (!fromKey || !onReorderColumns) {
      clearDragState();
      return;
    }
    const keys = columns.map((column) => column.key);
    const next = moveKey(keys, fromKey, targetKey);
    clearDragState();
    if (next.join("\0") === keys.join("\0")) return;
    onReorderColumns(next);
  }

  function onHeaderPointerDown(
    columnKey: string,
    event: ReactPointerEvent<HTMLButtonElement>,
  ) {
    if (!reorderable || event.button !== 0) return;
    pointerDragRef.current = {
      key: columnKey,
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      dragging: false,
    };
  }

  function onHeaderPointerMove(event: ReactPointerEvent<HTMLButtonElement>) {
    const drag = pointerDragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    const distance = Math.hypot(
      event.clientX - drag.startX,
      event.clientY - drag.startY,
    );
      if (!drag.dragging) {
        if (distance < DRAG_THRESHOLD_PX) return;
        drag.dragging = true;
        suppressSortClickRef.current = true;
        dragKeyRef.current = drag.key;
        setDragKey(drag.key);
        event.currentTarget.setPointerCapture?.(event.pointerId);
      }
      setDropKey(hitTestColumn(event.clientX, event.clientY));
    }

    function onHeaderPointerUp(event: ReactPointerEvent<HTMLButtonElement>) {
      const drag = pointerDragRef.current;
      if (!drag || drag.pointerId !== event.pointerId) return;
      const wasDragging = drag.dragging;
      const target = wasDragging
        ? hitTestColumn(event.clientX, event.clientY)
        : null;
      if (event.currentTarget.hasPointerCapture?.(event.pointerId)) {
        event.currentTarget.releasePointerCapture(event.pointerId);
      }
    if (wasDragging && target) {
      handleDrop(target);
      return;
    }
    pointerDragRef.current = null;
    if (wasDragging) clearDragState();
  }

  return (
    <section className={cn("widget-frame", spec.source_values && "widget-frame--source-table")}>
      {suppressTitle ? null : <h3 className="widget-title">{spec.title}</h3>}
      {spec.subtitle && !suppressTitle ? (
        <p className="widget-subtitle mt-1">{spec.subtitle}</p>
      ) : null}
      <div className={suppressTitle ? "mt-0" : "mt-4"}>
        <Table className="widget-table">
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              {columns.map((column) => {
                const kind = resolveKind(column);
                const columnSort =
                  activeSort?.key === column.key ? activeSort.direction : null;
                const isDropTarget =
                  reorderable && dropKey === column.key && dragKey !== column.key;
                return (
                  <TableHead
                    aria-sort={
                      columnSort === "asc"
                        ? "ascending"
                        : columnSort === "desc"
                          ? "descending"
                          : "none"
                    }
                    className={cn(
                      "widget-th px-3 py-2.5 uppercase",
                      isRightAlignedKind(kind) ? "text-right" : "text-left",
                    )}
                    data-column-key={column.key}
                    data-col-drop={isDropTarget ? "true" : undefined}
                    key={column.key}
                    ref={(node) => {
                      if (node) headerElsRef.current.set(column.key, node);
                      else headerElsRef.current.delete(column.key);
                    }}
                    style={{ ...stickyHeaderStyle, ...(kind === "share" ? { width: 110 } : {}) }}
                  >
                    <button
                      className={cn(
                        "group inline-flex w-full items-center gap-1.5 text-inherit transition-colors",
                        isRightAlignedKind(kind) ? "justify-end" : "justify-start",
                        reorderable && "cursor-grab select-none",
                        dragKey === column.key && "cursor-grabbing opacity-50",
                      )}
                      onClick={() => {
                        if (suppressSortClickRef.current) {
                          suppressSortClickRef.current = false;
                          return;
                        }
                        setSort((previous) => nextSortState(previous, column.key));
                      }}
                      onPointerDown={
                        reorderable
                          ? (event) => onHeaderPointerDown(column.key, event)
                          : undefined
                      }
                      onPointerMove={
                        reorderable ? onHeaderPointerMove : undefined
                      }
                      onPointerUp={
                        reorderable ? onHeaderPointerUp : undefined
                      }
                      onPointerCancel={
                        reorderable
                          ? (event) => {
                              if (pointerDragRef.current?.pointerId === event.pointerId) {
                                clearDragState();
                              }
                            }
                          : undefined
                      }
                      type="button"
                    >
                      <span>{column.label}</span>
                      <SortIndicator direction={columnSort} />
                    </button>
                  </TableHead>
                );
              })}
            </TableRow>
          </TableHeader>
          <TableBody>
            {sortedRows.map(({ row, index }) => {
              const rowTone = matchingConditionalFormattingTone(
                spec.conditional_formatting,
                row,
                "row",
              );
              return (
                <TableRow
                  key={`${spec.title}-${index}`}
                  className="transition-colors"
                  data-formatting-tone={rowTone ?? undefined}
                  style={conditionalFormattingStyle(rowTone)}
                >
                  {columns.map((column) => {
                    const kind = resolveKind(column);
                    const value = row[column.key];
                    const max = shareMaxes[column.key] ?? 1;
                    const cellTone = matchingConditionalFormattingTone(
                      spec.conditional_formatting,
                      row,
                      "cell",
                      column.key,
                    );
                    return (
                      <TableCell
                        className={cn(
                          "widget-td px-3 py-2.5",
                          isRightAlignedKind(kind) && "figures text-right",
                        )}
                        data-formatting-tone={cellTone ?? undefined}
                        key={column.key}
                        style={conditionalFormattingStyle(cellTone)}
                      >
                        {renderCell(value, column, max, spec.source_values)}
                      </TableCell>
                    );
                  })}
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </div>
      {showFooter ? (
        <div className="widget-foot">
          <span>
            Showing 1–{spec.rows.length} of {totalRows.toLocaleString()}
          </span>
        </div>
      ) : null}
    </section>
  );
}
