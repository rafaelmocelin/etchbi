import {
  detectGrain,
  formatAtGrain,
  formatPeriodLabel,
  spanYears,
} from "@/widgets/axisGrain";

const days = (start: string, count: number, step = 1): string[] => {
  const base = Date.parse(`${start}T00:00:00Z`);
  return Array.from({ length: count }, (_, i) =>
    new Date(base + i * step * 86_400_000).toISOString().slice(0, 10),
  );
};

describe("detectGrain", () => {
  it("reads daily data", () => {
    expect(detectGrain(days("2026-08-01", 10))).toBe("day");
  });

  it("reads weekly data, even with a missing week", () => {
    expect(detectGrain(days("2026-07-06", 8, 7))).toBe("week");
    const gappy = days("2026-07-06", 8, 7).filter((_, i) => i !== 3);
    expect(detectGrain(gappy)).toBe("week");
  });

  it("reads monthly data by the first of the month", () => {
    expect(
      detectGrain(["2026-04-01", "2026-05-01", "2026-06-01", "2026-07-01"]),
    ).toBe("month");
  });

  it("reads monthly data on month ends", () => {
    expect(detectGrain(["2026-04-30", "2026-05-31", "2026-06-30"])).toBe("month");
  });

  it("reads quarterly and yearly data", () => {
    expect(detectGrain(["2025-10-01", "2026-01-01", "2026-04-01", "2026-07-01"])).toBe(
      "quarter",
    );
    expect(detectGrain(["2023-01-01", "2024-01-01", "2025-01-01"])).toBe("year");
  });

  it("reads periods written as text", () => {
    expect(detectGrain(["2026-03", "2026-04", "2026-05"])).toBe("month");
    expect(detectGrain(["2026-W12", "2026-W13"])).toBe("week");
    expect(detectGrain(["2026-Q1", "2026-Q2"])).toBe("quarter");
    expect(detectGrain(["2024", "2025", "2026"])).toBe("year");
  });

  it("treats timestamps as the day they fall on", () => {
    expect(
      detectGrain(["2026-08-01T00:00:00Z", "2026-08-02T00:00:00Z", "2026-08-03T00:00:00Z"]),
    ).toBe("day");
  });

  it("calls one point a day and anything unparseable a category", () => {
    expect(detectGrain(["2026-08-04"])).toBe("day");
    expect(detectGrain(["Nordics", "DACH"])).toBe("category");
    expect(detectGrain(["2026-08-01", "later"])).toBe("category");
    expect(detectGrain([])).toBe("category");
  });

  it("does not read an impossible date as a date", () => {
    expect(detectGrain(["2026-02-30", "2026-03-01"])).toBe("category");
  });
});

describe("spanYears", () => {
  it("counts the distinct calendar years", () => {
    expect(spanYears(["2025-11-01", "2026-01-01"])).toBe(2);
    expect(spanYears(["2026-01-01", "2026-12-01"])).toBe(1);
    expect(spanYears(["2025-11", "2026-01", "2026-02"])).toBe(2);
    expect(spanYears(["Nordics"])).toBe(0);
  });
});

describe("formatAtGrain", () => {
  it("writes days and weeks as month and day", () => {
    expect(formatAtGrain("2026-08-04", "day")).toBe("Aug 4");
    expect(formatAtGrain("2026-08-04", "week")).toBe("Aug 4");
    expect(formatAtGrain("2026-W32", "week")).toBe("Aug 3");
  });

  it("writes a month without its year inside one year", () => {
    expect(formatAtGrain("2026-06-01", "month", 1)).toBe("June");
    expect(formatAtGrain("2026-06", "month", 1)).toBe("June");
  });

  it("writes a month with its year across years", () => {
    expect(formatAtGrain("2026-06-01", "month", 2)).toBe("Jun 2026");
    expect(formatAtGrain("2026-06", "month", 2)).toBe("Jun 2026");
  });

  it("writes quarters and years", () => {
    expect(formatAtGrain("2026-07-01", "quarter")).toBe("Q3 2026");
    expect(formatAtGrain("2026-Q3", "quarter")).toBe("Q3 2026");
    expect(formatAtGrain("2026-01-01", "year")).toBe("2026");
    expect(formatAtGrain("2026", "year")).toBe("2026");
  });

  it("draws a category as given", () => {
    expect(formatAtGrain("Nordics", "category")).toBe("Nordics");
  });

  it("returns what it cannot parse unchanged", () => {
    expect(formatAtGrain("soon", "month")).toBe("soon");
  });
});

describe("formatPeriodLabel", () => {
  it("names the full period for a tooltip", () => {
    expect(formatPeriodLabel("2026-08-04", "day")).toBe("Aug 4, 2026");
    expect(formatPeriodLabel("2026-08-03", "week")).toBe("Week of Aug 3, 2026");
    expect(formatPeriodLabel("2026-06-01", "month")).toBe("June 2026");
    expect(formatPeriodLabel("2026-06", "month")).toBe("June 2026");
    expect(formatPeriodLabel("2026-07-01", "quarter")).toBe("Q3 2026");
    expect(formatPeriodLabel("Nordics", "category")).toBe("Nordics");
  });
});
