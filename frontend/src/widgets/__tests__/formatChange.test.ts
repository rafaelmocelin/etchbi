import {
  formatChange,
  formatAxisTick,
  formatCompact,
  readMeasure,
} from "@/widgets/formatNumber";

describe("formatCompact", () => {
  it("shows money at three significant digits", () => {
    expect(formatCompact(4942150.43, "currency")).toBe("$4.94M");
    expect(formatCompact(658660, "currency")).toBe("$659K");
    expect(formatCompact(3830000, "currency")).toBe("$3.83M");
    expect(formatCompact(319200, "currency")).toBe("$319K");
    expect(formatCompact(999, "currency")).toBe("$999");
    expect(formatCompact(4000000, "currency")).toBe("$4M");
  });

  it("carries a rounding that reaches the next unit", () => {
    expect(formatCompact(999950, "currency")).toBe("$1M");
    expect(formatCompact(999_950_000, "number")).toBe("1B");
  });

  it("shows counts at three significant digits, exact below a thousand", () => {
    expect(formatCompact(12717, "number")).toBe("12.7K");
    expect(formatCompact(491, "number")).toBe("491");
    expect(formatCompact(106152, undefined)).toBe("106K");
    expect(formatCompact(1_250_000_000, "number")).toBe("1.25B");
  });

  it("shows a rate as a percent with one decimal, so a column lines up", () => {
    expect(formatCompact(0.392, "percent")).toBe("39.2%");
    expect(formatCompact(0.1038, "percent")).toBe("10.4%");
    expect(formatCompact(0.68, "percent")).toBe("68.0%");
    expect(formatCompact(0.692, "percent")).toBe("69.2%");
    expect(formatCompact(0.4, "percent")).toBe("40.0%");
    expect(formatCompact(1.5, "percent")).toBe("150.0%");
  });

  it("keeps an axis tick round: no trailing .0", () => {
    expect(formatAxisTick(0.2, "percent")).toBe("20%");
    expect(formatAxisTick(0.125, "percent")).toBe("12.5%");
    expect(formatAxisTick(0, "percent")).toBe("0%");
    expect(formatAxisTick(658660, "currency")).toBe("$659K");
  });

  it("keeps a tiny rate from rounding to nothing", () => {
    expect(formatCompact(0.0041, "percent")).toBe("0.41%");
    expect(formatCompact(0.00036, "percent")).toBe("0.036%");
  });

  it("handles zero, negatives and values that are not numbers", () => {
    expect(formatCompact(0, "currency")).toBe("$0");
    expect(formatCompact(0, "percent")).toBe("0.0%");
    expect(formatCompact(-323200, "currency")).toBe("-$323K");
    expect(formatCompact(-0.503, "percent")).toBe("-50.3%");
    expect(formatCompact(Number.NaN, "number")).toBe("—");
  });

  it("shows a value under one at its own precision", () => {
    expect(formatCompact(0.5, "number")).toBe("0.5");
    expect(formatCompact(12.345, "number")).toBe("12.3");
  });
});

describe("formatChange", () => {
  it("writes a money change compactly with its relative part", () => {
    expect(formatChange(4942150.43, 3828691.37, "currency")).toEqual({
      absolute: "+$1.11M",
      relative: "+29.1%",
    });
  });

  it("writes a count change exactly under 10,000 and compactly above", () => {
    expect(formatChange(12000, 9754, "number")).toEqual({
      absolute: "+2,246",
      relative: "+23.0%",
    });
    expect(formatChange(106152, 120632, "number")).toEqual({
      absolute: "-14.5K",
      relative: "-12.0%",
    });
  });

  it("writes a rate change in points, with no relative part", () => {
    expect(formatChange(0.104, 0.075, "percent")).toEqual({
      absolute: "+2.9 pts",
    });
    expect(formatChange(0.073, 0.155, "percent")).toEqual({
      absolute: "-8.2 pts",
    });
  });

  it("writes a negative change with a minus on both parts", () => {
    expect(formatChange(319200, 642400, "currency")).toEqual({
      absolute: "-$323K",
      relative: "-50.3%",
    });
  });

  it("leaves the relative part out against a zero baseline", () => {
    expect(formatChange(120, 0, "number")).toEqual({ absolute: "+120" });
  });

  it("measures a relative change from the size of a negative baseline", () => {
    expect(formatChange(-50, -100, "number")).toEqual({
      absolute: "+50",
      relative: "+50.0%",
    });
  });

  it("writes no change as zero without a sign", () => {
    expect(formatChange(100, 100, "number")).toEqual({
      absolute: "0",
      relative: "0.0%",
    });
    expect(formatChange(0.2, 0.2, "percent")).toEqual({ absolute: "0.0 pts" });
  });

  it("does not sign a change that rounds to nothing", () => {
    expect(formatChange(100000.1, 100000, "number").relative).toBe("0.0%");
    expect(formatChange(99999.9, 100000, "number").relative).toBe("0.0%");
  });

  it("returns nothing readable when a value is not a number", () => {
    expect(formatChange(Number.NaN, 1, "number")).toEqual({ absolute: "—" });
  });
});

describe("formatAxisTick", () => {
  it("shortens the ticks a chart's y axis shows", () => {
    expect(formatAxisTick(150000, "currency")).toBe("$150K");
    expect(formatAxisTick(1200000, "currency")).toBe("$1.2M");
    expect(formatAxisTick(0.4, "percent")).toBe("40%");
    expect(formatAxisTick(1500, "number")).toBe("1.5K");
    expect(formatAxisTick(0, "currency")).toBe("$0");
  });
});

describe("points", () => {
  it("writes a points value at a glance, always signed", () => {
    expect(formatCompact(-0.0784, "points")).toBe("-7.8 pts");
    expect(formatCompact(0.029, "points")).toBe("+2.9 pts");
    expect(formatAxisTick(0.01, "points")).toBe("+1.0 pts");
  });

  it("writes the change of a points card in points, with no relative part", () => {
    expect(formatChange(-0.078, -0.035, "points")).toEqual({ absolute: "-4.3 pts" });
  });

  it("reads a points display back to the fraction it was", () => {
    const negative = readMeasure("-7.8 pts", "points");
    expect(negative?.format).toBe("points");
    expect(negative?.number).toBeCloseTo(-0.078, 10);
    const positive = readMeasure("+2.9 pts");
    expect(positive?.format).toBe("points");
    expect(positive?.number).toBeCloseTo(0.029, 10);
  });
});
