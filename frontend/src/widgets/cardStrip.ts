/**
 * How a strip of number cards sits in its tile, decided before anything is
 * drawn. Pure, so the renderer holds no sizes.
 *
 * Cards share one row in equal columns and wrap only when a card would be
 * narrower than `STRIP_CARD_MIN_WIDTH`. Each card's value is sized from the
 * card's own width (a container query unit), so five cards in a 690px tile
 * read at a glance on one row instead of wrapping the last one out of sight.
 */
export type CardVariant = "single" | "strip" | "stripMore";

/** A strip card is never narrower than this; below it the strip wraps. */
export const STRIP_CARD_MIN_WIDTH = 96;
/** The space between strip cards; six cards at the minimum fit in 690px. */
export const STRIP_GAP = 16;

export function stripGridTemplate(): string {
  return `repeat(auto-fit, minmax(${STRIP_CARD_MIN_WIDTH}px, 1fr))`;
}

interface ValueSize {
  /** The most the value is drawn at, when its card has room. */
  max: number;
  /** The least, in the narrowest card. */
  min: number;
  /** The value's size as a share of its card's width. */
  cardWidthPercent: number;
}

const VALUE_SIZE: Record<CardVariant, ValueSize> = {
  single: { max: 42, min: 24, cardWidthPercent: 40 },
  // The headline card keeps its larger value when there is room.
  strip: { max: 32, min: 18, cardWidthPercent: 27 },
  stripMore: { max: 26, min: 18, cardWidthPercent: 23 },
};

/** The CSS font size of a card's value: it shrinks with the card, up to its max. */
export function cardValueSize(variant: CardVariant): string {
  const { min, max, cardWidthPercent } = VALUE_SIZE[variant];
  return `clamp(${min}px, ${cardWidthPercent}cqw, ${max}px)`;
}

/** Whether `count` cards of the strip share one row in a tile `width` px wide. */
export function stripFitsOneRow(count: number, width: number): boolean {
  return count * STRIP_CARD_MIN_WIDTH + (count - 1) * STRIP_GAP <= width;
}
