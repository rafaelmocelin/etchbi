/**
 * Chart colors use the editorial series tokens. Semantic positive/negative
 * tokens are reserved for deltas, so categorical series never imply good or bad.
 * The comparison series (`--series-comparison`, always dashed), the confidence
 * band (`--series-band`) and the gridlines (`--grid`) have their own tokens.
 */

/** The color for the sole series in a single-series chart: ink. */
export const PRIMARY_SERIES_COLOR = "var(--series-1)";

/**
 * Categorical scale: ink, slate blue, ochre, teal and plum.
 */
export const MULTI_SERIES_COLORS = [
  "var(--series-1)",
  "var(--series-2)",
  "var(--series-3)",
  "var(--series-4)",
  "var(--series-5)",
] as const;

/**
 * Pick a series color: the reserved primary color for a lone series, otherwise
 * a categorical color cycling through {@link MULTI_SERIES_COLORS}.
 */
export function seriesColor(index: number, seriesCount: number): string {
  if (seriesCount <= 1) return PRIMARY_SERIES_COLOR;
  return MULTI_SERIES_COLORS[index % MULTI_SERIES_COLORS.length];
}

/**
 * Delta-pill tone. `positive` → `--positive`, otherwise `--negative`, each with its tint.
 * Matches the SingleNumber delta pill so every widget's deltas read alike.
 */
export function deltaTone(positive: boolean): { bg: string; fg: string } {
  return positive
    ? {
        bg: "var(--positive-tint)",
        fg: "var(--positive)",
      }
    : {
        bg: "var(--negative-tint)",
        fg: "var(--negative)",
      };
}
