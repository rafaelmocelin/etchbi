import {
  barExtent,
  barGeometry,
  barLabels,
  barMode,
  comparisonBar,
  barRowHeight,
  comparisonLegend,
  comparisonStyle,
  detailText,
  detailTone,
  detailsAreSigned,
  markerPosition,
  markerTitle,
  rowParts,
  rowText,
  valueText,
  zeroPosition,
} from "@/widgets/barLayout";

const items = (...values: number[]) =>
  values.map((value, index) => ({ label: `L${index}`, value }));

describe("barMode", () => {
  it("is magnitude for positive values", () => {
    expect(barMode({ items: items(120, 80), value_format: "currency" })).toBe(
      "magnitude",
    );
  });

  it("is diverging as soon as one value is negative", () => {
    expect(barMode({ items: items(120, -1), value_format: "currency" })).toBe(
      "diverging",
    );
  });

  it("is share for a rate within 0-1", () => {
    expect(barMode({ items: items(0.72, 0.25, 0.03), value_format: "percent" })).toBe(
      "share",
    );
  });

  it("is magnitude for a percent that goes past 1, and for plain counts", () => {
    expect(barMode({ items: items(0.5, 1.4), value_format: "percent" })).toBe(
      "magnitude",
    );
    expect(barMode({ items: items(0.5, 0.3), value_format: "number" })).toBe(
      "magnitude",
    );
  });

  it("reads multi-series values too", () => {
    const multi = [{ label: "a", series: [{ value: 1 }, { value: -2 }] }];
    expect(barMode({ items: multi, value_format: "number" })).toBe("diverging");
  });
});

describe("barExtent", () => {
  it("runs a magnitude from zero to the largest value", () => {
    expect(barExtent(items(120, 80), "magnitude")).toEqual({ min: 0, max: 120 });
  });

  it("widens to a baseline larger than every value", () => {
    const withBaseline = [{ label: "a", value: 50, baseline: 90 }];
    expect(barExtent(withBaseline, "magnitude")).toEqual({ min: 0, max: 90 });
  });

  it("is always 0-1 for a share, whatever it sums to", () => {
    expect(barExtent(items(0.9, 0.8), "share")).toEqual({ min: 0, max: 1 });
  });

  it("spans the negatives and positives of a diverging chart, with zero in it", () => {
    expect(barExtent(items(-0.08, 0.03), "diverging")).toEqual({
      min: -0.08,
      max: 0.03,
    });
    expect(barExtent(items(-5, -2), "diverging")).toEqual({ min: -5, max: 0 });
  });

  it("keeps a span when everything is zero", () => {
    const extent = barExtent(items(0, 0), "magnitude");
    expect(extent.max - extent.min).toBeGreaterThan(0);
  });
});

describe("barGeometry", () => {
  it("grows a magnitude bar from the left edge", () => {
    expect(barGeometry(60, { min: 0, max: 120 })).toEqual({ left: 0, width: 50 });
  });

  it("draws a share against 100%, not against the largest share", () => {
    const geometry = barGeometry(0.392, { min: 0, max: 1 });
    expect(geometry.left).toBe(0);
    expect(geometry.width).toBeCloseTo(39.2);
  });

  it("grows a negative bar left of the zero line and a positive one right of it", () => {
    const extent = { min: -0.08, max: 0.03 };
    const negative = barGeometry(-0.08, extent);
    const positive = barGeometry(0.03, extent);
    expect(negative.left).toBe(0);
    expect(negative.width).toBeCloseTo((0.08 / 0.11) * 100);
    expect(positive.left).toBeCloseTo((0.08 / 0.11) * 100);
    expect(positive.width).toBeCloseTo((0.03 / 0.11) * 100);
    expect(zeroPosition(extent)).toBeCloseTo((0.08 / 0.11) * 100);
  });

  it("gives a zero value no width", () => {
    expect(barGeometry(0, { min: 0, max: 10 }).width).toBe(0);
  });
});

describe("markerPosition", () => {
  it("places a comparison on the same scale as the bars", () => {
    expect(markerPosition(60, { min: 0, max: 120 })).toBe(50);
    expect(markerPosition(0.662, { min: 0, max: 1 })).toBeCloseTo(66.2);
  });

  it("keeps a marker on the track", () => {
    expect(markerPosition(500, { min: 0, max: 120 })).toBe(100);
    expect(markerPosition(-5, { min: 0, max: 120 })).toBe(0);
  });
});

describe("valueText", () => {
  it("writes money, counts and shares compactly", () => {
    expect(valueText(658660, "currency", "magnitude")).toBe("$659K");
    expect(valueText(12717, "number", "magnitude")).toBe("12.7K");
    expect(valueText(0.392, "percent", "share")).toBe("39.2%");
  });

  it("always writes a percent as a percent, signed in a diverging chart", () => {
    expect(valueText(-0.415, "percent", "diverging")).toBe("-41.5%");
    expect(valueText(0.214, "percent", "diverging")).toBe("+21.4%");
    expect(valueText(0.229, "percent", "magnitude")).toBe("22.9%");
    expect(valueText(0.392, "percent", "share")).toBe("39.2%");
  });

  it("writes points as points, always signed, whatever the chart", () => {
    expect(valueText(-0.0784, "points", "diverging")).toBe("-7.8 pts");
    expect(valueText(0.017, "points", "diverging")).toBe("+1.7 pts");
    expect(valueText(0.029, "points", "magnitude")).toBe("+2.9 pts");
    expect(valueText(0, "points", "diverging")).toBe("0.0 pts");
  });

  it("signs the positives of a diverging money or count chart", () => {
    expect(valueText(345000, "currency", "diverging")).toBe("+$345K");
    expect(valueText(-75000, "currency", "diverging")).toBe("-$75K");
    expect(valueText(-3, "number", "diverging")).toBe("-3");
  });
});

describe("detailText", () => {
  it("writes a change and a count", () => {
    expect(detailText(0.229, "percent", false)).toBe("22.9%");
    expect(detailText(4989, "number", false)).toBe("4,989");
    expect(detailText(333, "number", true)).toBe("+333");
    expect(detailText(0.347, "percent", true)).toBe("+34.7%");
  });

  it("writes a detail in points once, signed", () => {
    expect(detailText(-0.078, "points", false)).toBe("-7.8 pts");
    expect(detailText(0.029, "points", true)).toBe("+2.9 pts");
  });

  it("goes compact at ten thousand", () => {
    expect(detailText(12717, "number", false)).toBe("12.7K");
  });

  it("signs positives only where the column has a negative", () => {
    expect(detailsAreSigned([{ label: "a", detail: 3 }, { label: "b", detail: -1 }])).toBe(
      true,
    );
    expect(detailsAreSigned([{ label: "a", detail: 3 }, { label: "b" }])).toBe(false);
  });
});

describe("rowText", () => {
  const spec = { items: [], value_format: "currency" as const, detail_format: "percent" as const };

  it("puts the detail after the value", () => {
    expect(rowText({ label: "a", value: 658660, detail: 0.229 }, spec, "magnitude", false)).toBe(
      "$659K · 22.9%",
    );
    expect(rowText({ label: "a", value: 658660, detail: 0.229 }, spec, "magnitude", true)).toBe(
      "$659K · +22.9%",
    );
  });

  it("writes a share beside its count", () => {
    expect(
      rowText(
        { label: "Tracker", value: 0.392, detail: 4989 },
        { items: [], value_format: "percent", detail_format: "number" },
        "share",
        false,
      ),
    ).toBe("39.2% · 4,989");
  });

  it("writes a count change beside its percent change", () => {
    expect(
      rowText(
        { label: "Oakstake", value: 333, detail: 0.347 },
        { items: [], value_format: "number", detail_format: "percent" },
        "magnitude",
        true,
      ),
    ).toBe("333 · +34.7%");
  });

  it("is just the value when the row has no detail", () => {
    expect(rowText({ label: "a", value: 120 }, spec, "magnitude", false)).toBe("$120");
  });
});

describe("markerTitle", () => {
  it("names the comparison and its value", () => {
    expect(markerTitle("July", 535950, "currency", "magnitude")).toBe("July: $536K");
  });
});

describe("barLabels", () => {
  it("shows dates at their grain", () => {
    expect(barLabels(["2026-08-03", "2026-08-10", "2026-08-17"])).toEqual([
      "Aug 3",
      "Aug 10",
      "Aug 17",
    ]);
    expect(barLabels(["2026-06-01", "2026-07-01"])).toEqual(["June", "July"]);
  });

  it("leaves categories as they came", () => {
    expect(barLabels(["Nordics", "DACH"])).toEqual(["Nordics", "DACH"]);
  });
});

describe("percent precision in a column", () => {
  it("keeps the decimal so 68.0% lines up with 69.2%", () => {
    expect(valueText(0.68, "percent", "magnitude")).toBe("68.0%");
    expect(valueText(0.692, "percent", "share")).toBe("69.2%");
    expect(detailText(0.2, "percent", false)).toBe("20.0%");
    expect(detailText(0.2, "percent", true)).toBe("+20.0%");
  });
});

describe("comparisonStyle", () => {
  const comparison = { name: "July" };
  const withBaseline = [{ label: "a", value: 10, baseline: 8 }];

  it("draws bars for magnitude and share charts", () => {
    expect(comparisonStyle({ comparison, items: withBaseline }, "magnitude")).toBe("bars");
    expect(comparisonStyle({ comparison, items: withBaseline }, "share")).toBe("bars");
  });

  it("keeps the tick in a diverging chart", () => {
    expect(comparisonStyle({ comparison, items: withBaseline }, "diverging")).toBe("ticks");
  });

  it("draws nothing without a comparison, without any baseline, or for multi-series", () => {
    expect(comparisonStyle({ items: withBaseline }, "magnitude")).toBeNull();
    expect(comparisonStyle({ comparison, items: [{ label: "a", value: 1 }] }, "magnitude")).toBeNull();
    expect(
      comparisonStyle(
        { comparison, items: [{ label: "a", series: [{ value: 1 }], baseline: 2 }] },
        "magnitude",
      ),
    ).toBeNull();
  });
});

describe("comparisonBar", () => {
  it("sits on the same scale as the current bar, with its value and hover text", () => {
    const bar = comparisonBar("July", 535950, "currency", { min: 0, max: 1071900 }, "magnitude");
    expect(bar.left).toBe(0);
    expect(bar.width).toBeCloseTo(50);
    expect(bar.text).toBe("$536K");
    expect(bar.title).toBe("July: $536K");
  });

  it("draws a share's previous period against 100%", () => {
    const bar = comparisonBar("July", 0.662, "percent", { min: 0, max: 1 }, "share");
    expect(bar.width).toBeCloseTo(66.2);
    expect(bar.text).toBe("66.2%");
  });

  it("draws a zero baseline as no width but still says its value", () => {
    const bar = comparisonBar("July", 0, "number", { min: 0, max: 10 }, "magnitude");
    expect(bar.width).toBe(0);
    expect(bar.text).toBe("0");
  });
});

describe("comparisonLegend", () => {
  const items = [{ label: "a", value: 10, baseline: 8 }];

  it("names the measure and the comparison", () => {
    expect(
      comparisonLegend({ x_label: "Revenue", comparison: { name: "July" }, items }, "magnitude"),
    ).toEqual({ measure: "Revenue", comparison: "July" });
  });

  it("does not repeat a leading vs", () => {
    expect(
      comparisonLegend(
        { x_label: "Revenue", comparison: { name: "vs. previous 30 days" }, items },
        "magnitude",
      ),
    ).toEqual({ measure: "Revenue", comparison: "Previous 30 days" });
  });

  it("writes the comparison with a capital first letter, as the measure is", () => {
    expect(
      comparisonLegend(
        { x_label: "Revenue", comparison: { name: "previous period" }, items },
        "magnitude",
      ),
    ).toEqual({ measure: "Revenue", comparison: "Previous period" });
    expect(
      comparisonLegend(
        { x_label: "Revenue", comparison: { name: "vs. last year" }, items },
        "magnitude",
      )?.comparison,
    ).toBe("Last year");
  });

  it("is absent when no bar is compared or the chart diverges", () => {
    expect(comparisonLegend({ x_label: "Revenue", items }, "magnitude")).toBeNull();
    expect(
      comparisonLegend({ x_label: "Revenue", comparison: { name: "July" }, items }, "diverging"),
    ).toBeNull();
  });
});

describe("detailTone", () => {
  it("is sage up, crimson down and neutral at zero for a signed detail", () => {
    expect(detailTone(0.229, true)).toBe("positive");
    expect(detailTone(-0.05, true)).toBe("negative");
    expect(detailTone(0, true)).toBe("neutral");
  });

  it("has no tone for a detail that is not a change", () => {
    expect(detailTone(4989, false)).toBeNull();
    expect(detailTone(null, true)).toBeNull();
  });
});

describe("rowParts", () => {
  it("separates the value from the detail", () => {
    const spec = { items: [], value_format: "currency" as const, detail_format: "percent" as const };
    expect(rowParts({ label: "a", value: 658660, detail: 0.229 }, spec, "magnitude", true)).toEqual({
      value: "$659K",
      detail: "+22.9%",
    });
    expect(rowParts({ label: "a", value: 120 }, spec, "magnitude", false).detail).toBeNull();
  });
});

describe("barRowHeight", () => {
  it("is a label line, a gap and one track for a plain bar", () => {
    expect(barRowHeight({ tracks: 1, grouped: false, compared: false })).toBe(34);
  });

  it("adds the previous period's bar and its value line to a compared row", () => {
    // 20 label + 4 gap + 10 track, then 4 gap + 5 bar + 2 gap + 14 value line.
    expect(barRowHeight({ tracks: 1, grouped: false, compared: true })).toBe(59);
  });

  it("is taller for a compared row than a plain one, so the value line is never squeezed out", () => {
    const plain = barRowHeight({ tracks: 1, grouped: false, compared: false });
    expect(barRowHeight({ tracks: 1, grouped: false, compared: true })).toBeGreaterThan(plain);
  });

  it("stacks a grouped row's thinner tracks", () => {
    // 20 + 4 + 3 * 6 + 2 * 4
    expect(barRowHeight({ tracks: 3, grouped: true, compared: false })).toBe(50);
  });
});
