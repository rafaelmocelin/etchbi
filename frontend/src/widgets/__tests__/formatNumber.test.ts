import {
  formatMeasureDisplay,
  formatNumber,
} from "@/widgets/formatNumber";

describe("formatNumber", () => {
  it("groups thousands on a raw integer count", () => {
    expect(formatNumber(30560, "number")).toBe("30,560");
    expect(formatNumber(30560, undefined)).toBe("30,560");
  });

  it("renders currency as full money, never compact at this size", () => {
    expect(formatNumber(30560, "currency")).toBe("$30,560");
    expect(formatNumber(30560, "currency")).not.toBe("$30.56K");
  });

  it("keeps compact as an explicit opt-in", () => {
    expect(formatNumber(30560, "compact")).toBe("30.56K");
  });
});

describe("formatMeasureDisplay", () => {
  it("formats a raw KPI integer the agent wrote without separators", () => {
    expect(formatMeasureDisplay("30560")).toBe("30,560");
    expect(formatMeasureDisplay("30560")).not.toBe("30560");
  });

  it("formats a bare currency string as money, not compact", () => {
    expect(formatMeasureDisplay("$30560")).toBe("$30,560");
    expect(formatMeasureDisplay("$30560")).not.toBe("$30.56K");
  });

  it("leaves an already-formatted or compact authored string alone", () => {
    expect(formatMeasureDisplay("30,560")).toBe("30,560");
    expect(formatMeasureDisplay("$2.41M")).toBe("$2.41M");
    expect(formatMeasureDisplay("0.32%")).toBe("0.32%");
  });

  it("still humanizes a raw long float", () => {
    expect(formatMeasureDisplay("0.00322580645161290323")).toBe("0.00323");
  });
});
