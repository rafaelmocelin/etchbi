import {
  STRIP_CARD_MIN_WIDTH,
  cardValueSize,
  stripFitsOneRow,
  stripGridTemplate,
} from "@/widgets/cardStrip";

describe("stripGridTemplate", () => {
  it("makes equal columns that wrap only below the minimum card width", () => {
    expect(stripGridTemplate()).toBe(`repeat(auto-fit, minmax(${STRIP_CARD_MIN_WIDTH}px, 1fr))`);
    expect(STRIP_CARD_MIN_WIDTH).toBe(96);
  });
});

describe("stripFitsOneRow", () => {
  it("keeps five and six cards on one row in a 690px report tile", () => {
    expect(stripFitsOneRow(5, 690)).toBe(true);
    expect(stripFitsOneRow(6, 690)).toBe(true);
  });

  it("wraps when a card would be narrower than the minimum", () => {
    expect(stripFitsOneRow(6, 500)).toBe(false);
    expect(stripFitsOneRow(2, 500)).toBe(true);
  });
});

describe("cardValueSize", () => {
  it("shrinks with the card's width, between a floor and the variant's size", () => {
    expect(cardValueSize("stripMore")).toBe("clamp(18px, 23cqw, 26px)");
    expect(cardValueSize("strip")).toBe("clamp(18px, 27cqw, 32px)");
    expect(cardValueSize("single")).toBe("clamp(24px, 40cqw, 42px)");
  });

  it("keeps the headline card larger than the others when there is room", () => {
    const max = (size: string) => Number(size.match(/(\d+)px\)$/)?.[1]);
    expect(max(cardValueSize("strip"))).toBeGreaterThan(max(cardValueSize("stripMore")));
  });
});
