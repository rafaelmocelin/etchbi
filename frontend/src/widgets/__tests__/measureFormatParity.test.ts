import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

import {
  formatNumber,
  parseMeasureNumber,
  type MeasureFormat,
} from "../formatNumber";

/**
 * The browser half of the shared measure-format rules.
 *
 * `backend/widgets/tests/test_measure_format_parity.py` asserts the same file. A
 * KPI is rendered on the server and a table cell is rendered here, so a rule that
 * lives in only one of them shows the reader two different numbers for one
 * measure.
 */
type RenderCase = { format: MeasureFormat; value: string; expected: string };
type ParseCase = { format: MeasureFormat; display: string; expected: string | null };

const fixtures = JSON.parse(
  fs.readFileSync(
    path.resolve(__dirname, "../../../../shared/measure-format-fixtures.json"),
    "utf8",
  ),
) as { render: RenderCase[]; parse: ParseCase[] };

describe("measure format parity", () => {
  it.each(fixtures.render.map((c) => [`${c.format} ${c.value}`, c] as const))(
    "renders %s by the shared rules",
    (_name, testCase) => {
      expect(formatNumber(Number(testCase.value), testCase.format)).toBe(
        testCase.expected,
      );
    },
  );

  it.each(fixtures.parse.map((c) => [`${c.format} ${c.display}`, c] as const))(
    "parses %s by the shared rules",
    (_name, testCase) => {
      const parsed = parseMeasureNumber(testCase.display, testCase.format);
      if (testCase.expected === null) {
        expect(parsed).toBeNull();
        return;
      }
      expect(parsed).toBeCloseTo(Number(testCase.expected), 10);
    },
  );

  it.each(fixtures.render.map((c) => [`${c.format} ${c.value}`, c] as const))(
    "re-renders its own output unchanged for %s",
    (_name, testCase) => {
      // The property that makes build == refresh == reload structural: a refresh
      // recomputes the number and re-renders it, a reload re-renders what is
      // stored, and neither may change the text.
      const once = formatNumber(Number(testCase.value), testCase.format);
      const reparsed = parseMeasureNumber(once, testCase.format);
      expect(reparsed, `${once} did not read back as a number`).not.toBeNull();
      expect(formatNumber(reparsed as number, testCase.format)).toBe(once);
    },
  );

  it("never renders a display slot in exponent notation", () => {
    for (const value of [1e-7, 1.234e-9, 1e-12]) {
      for (const format of ["number", "integer", "ratio", "percent"] as const) {
        expect(formatNumber(value, format)).not.toMatch(/e/i);
      }
    }
  });
});
