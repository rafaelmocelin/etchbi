import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";

import { Tabular } from "@/widgets/Tabular";
import type { TabularWidgetSpec } from "@/lib/widgetSpecs";

const spec: TabularWidgetSpec = {
  widget: "tabular",
  version: 1,
  eyebrow: "Table",
  title: "Operators",
  columns: [
    { key: "operator", label: "Operator", type: "string" },
    { key: "ftds", label: "FTDs", type: "number" },
    { key: "rate", label: "Rate", type: "number" },
  ],
  rows: [
    { operator: "West", ftds: 10, rate: 0.1 },
    { operator: "East", ftds: 2, rate: 0.2 },
  ],
};

function mockHeaderRects() {
  screen.getAllByRole("columnheader").forEach((header, index) => {
    vi.spyOn(header, "getBoundingClientRect").mockReturnValue({
      x: index * 80,
      y: 0,
      left: index * 80,
      right: (index + 1) * 80,
      top: 0,
      bottom: 24,
      width: 80,
      height: 24,
      toJSON() {
        return {};
      },
    } as DOMRect);
  });
}

function dragColumn(fromLabel: string, toLabel: string) {
  mockHeaderRects();
  const from = screen.getByRole("button", { name: fromLabel });
  const toIndex = screen
    .getAllByRole("columnheader")
    .findIndex((header) => header.textContent?.includes(toLabel));
  fireEvent.pointerDown(from, {
    pointerId: 1,
    button: 0,
    clientX: 10,
    clientY: 10,
  });
  fireEvent.pointerMove(from, { pointerId: 1, clientX: 30, clientY: 10 });
  fireEvent.pointerMove(from, {
    pointerId: 1,
    clientX: toIndex * 80 + 40,
    clientY: 12,
  });
  fireEvent.pointerUp(from, {
    pointerId: 1,
    clientX: toIndex * 80 + 40,
    clientY: 12,
  });
}

describe("Tabular column reorder", () => {
  it("keeps click-to-sort when reorder is enabled", async () => {
    const onReorderColumns = vi.fn();
    render(<Tabular spec={spec} onReorderColumns={onReorderColumns} />);

    const rowLabels = () =>
      screen
        .getAllByRole("row")
        .slice(1)
        .map((row) => row.querySelector("td")?.textContent);

    expect(rowLabels()).toEqual(["West", "East"]);
    await userEvent.click(screen.getByRole("button", { name: "FTDs" }));
    expect(rowLabels()).toEqual(["East", "West"]);
    expect(onReorderColumns).not.toHaveBeenCalled();
  });

  it("emits a new key order after dragging past the threshold and does not sort", () => {
    const onReorderColumns = vi.fn();
    render(<Tabular spec={spec} onReorderColumns={onReorderColumns} />);

    dragColumn("Operator", "Rate");

    expect(onReorderColumns).toHaveBeenCalledWith(["ftds", "rate", "operator"]);
    expect(screen.getByRole("columnheader", { name: "Operator" })).toHaveAttribute(
      "aria-sort",
      "none",
    );
  });

  it("does not reorder from a click that stays under the drag threshold", () => {
    const onReorderColumns = vi.fn();
    render(<Tabular spec={spec} onReorderColumns={onReorderColumns} />);

    mockHeaderRects();
    const from = screen.getByRole("button", { name: "Operator" });
    fireEvent.pointerDown(from, {
      pointerId: 1,
      button: 0,
      clientX: 10,
      clientY: 10,
    });
    fireEvent.pointerMove(from, { pointerId: 1, clientX: 14, clientY: 10 });
    fireEvent.pointerUp(from, { pointerId: 1, clientX: 14, clientY: 10 });

    expect(onReorderColumns).not.toHaveBeenCalled();
  });
});
