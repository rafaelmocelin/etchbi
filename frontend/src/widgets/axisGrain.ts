import { formatTimestampLikeValue } from "@/widgets/formatTimestampLikeValue";

/**
 * The grain of a time axis, and how to write one tick at that grain.
 *
 * A monthly series drawn with day labels ("Jun 1", "Jul 1") reads as daily
 * data. The grain is read from the spacing of the x values, so the axis says
 * "June" or "Jun 2026" for months, "Q3 2026" for quarters and "2026" for
 * years. Pure: no I/O, no clock.
 */
export type Grain = "day" | "week" | "month" | "quarter" | "year" | "category";

const DAY_MS = 86_400_000;
const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})(?:$|[T\s])/;
const MONTH_TEXT = /^(\d{4})-(\d{2})$/;
const WEEK_TEXT = /^(\d{4})-W(\d{2})$/i;
const QUARTER_TEXT = /^(\d{4})-Q([1-4])$/i;
const YEAR_TEXT = /^(1[89]|2\d)\d{2}$/;

const shortMonth = new Intl.DateTimeFormat("en-US", { month: "short", timeZone: "UTC" });
const longMonth = new Intl.DateTimeFormat("en-US", { month: "long", timeZone: "UTC" });
const shortDay = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  timeZone: "UTC",
});
const longDay = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
  timeZone: "UTC",
});

/** Midnight UTC of an ISO date (or timestamp) string, or null if it is not one. */
function parseDay(value: string): number | null {
  const match = ISO_DATE.exec(value.trim());
  if (!match) return null;
  const [year, month, day] = [Number(match[1]), Number(match[2]), Number(match[3])];
  const time = Date.UTC(year, month - 1, day);
  const date = new Date(time);
  return date.getUTCFullYear() === year &&
    date.getUTCMonth() === month - 1 &&
    date.getUTCDate() === day
    ? time
    : null;
}

/** Monday (UTC midnight) of an ISO week. */
function isoWeekStart(year: number, week: number): number {
  const jan4 = Date.UTC(year, 0, 4);
  const dayOfWeek = (new Date(jan4).getUTCDay() + 6) % 7; // Monday = 0
  return jan4 - dayOfWeek * DAY_MS + (week - 1) * 7 * DAY_MS;
}

function median(sorted: number[]): number {
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}

/**
 * The grain the x values are spaced at. Anything that is not a date or a
 * period written as text is a `category` and is drawn as given.
 */
export function detectGrain(values: readonly string[]): Grain {
  const texts = values.map((value) => String(value).trim()).filter(Boolean);
  if (texts.length === 0) return "category";
  if (texts.every((text) => MONTH_TEXT.test(text))) return "month";
  if (texts.every((text) => WEEK_TEXT.test(text))) return "week";
  if (texts.every((text) => QUARTER_TEXT.test(text))) return "quarter";
  if (texts.every((text) => YEAR_TEXT.test(text))) return "year";

  const days = texts.map(parseDay);
  if (days.some((day) => day === null)) return "category";
  const unique = [...new Set(days as number[])].sort((a, b) => a - b);
  if (unique.length < 2) return "day";

  const gaps: number[] = [];
  for (let i = 1; i < unique.length; i += 1) {
    gaps.push(Math.round((unique[i] - unique[i - 1]) / DAY_MS));
  }
  const typical = median([...gaps].sort((a, b) => a - b));
  if (typical >= 360) return "year";
  if (typical >= 88 && typical <= 93) return "quarter";
  if (typical >= 27 && typical <= 32) return "month";
  if (typical === 7) return "week";
  return "day";
}

/** How many distinct calendar years the x values touch. */
export function spanYears(values: readonly string[]): number {
  const years = new Set<number>();
  for (const raw of values) {
    const text = String(raw).trim();
    const day = parseDay(text);
    if (day !== null) {
      years.add(new Date(day).getUTCFullYear());
      continue;
    }
    const period = /^(\d{4})(?:$|-)/.exec(text);
    if (period) years.add(Number(period[1]));
  }
  return years.size;
}

function monthLabel(year: number, month: number, spanning: number): string {
  const date = new Date(Date.UTC(year, month - 1, 1));
  return spanning > 1
    ? `${shortMonth.format(date)} ${year}`
    : longMonth.format(date);
}

/**
 * One axis tick at `grain`. `years` is how many calendar years the series
 * spans: a month reads "June" inside one year (the title carries it) and
 * "Jun 2026" across several.
 */
export function formatAtGrain(value: string, grain: Grain, years = 1): string {
  const text = String(value).trim();
  switch (grain) {
    case "category":
      return value;
    case "day":
    case "week": {
      const week = WEEK_TEXT.exec(text);
      if (week) {
        return shortDay.format(new Date(isoWeekStart(Number(week[1]), Number(week[2]))));
      }
      return formatTimestampLikeValue(text);
    }
    case "month": {
      const monthText = MONTH_TEXT.exec(text);
      if (monthText) return monthLabel(Number(monthText[1]), Number(monthText[2]), years);
      const day = parseDay(text);
      if (day === null) return value;
      const date = new Date(day);
      return monthLabel(date.getUTCFullYear(), date.getUTCMonth() + 1, years);
    }
    case "quarter": {
      const quarterText = QUARTER_TEXT.exec(text);
      if (quarterText) return `Q${quarterText[2]} ${quarterText[1]}`;
      const day = parseDay(text);
      if (day === null) return value;
      const date = new Date(day);
      return `Q${Math.floor(date.getUTCMonth() / 3) + 1} ${date.getUTCFullYear()}`;
    }
    case "year": {
      const day = parseDay(text);
      return day === null ? text : String(new Date(day).getUTCFullYear());
    }
  }
}

/** The tooltip's heading: the full period, with its year, never abbreviated away. */
export function formatPeriodLabel(value: string, grain: Grain): string {
  const text = String(value).trim();
  switch (grain) {
    case "category":
      return value;
    case "day": {
      const day = parseDay(text);
      return day === null ? value : longDay.format(new Date(day));
    }
    case "week": {
      const week = WEEK_TEXT.exec(text);
      const start = week
        ? isoWeekStart(Number(week[1]), Number(week[2]))
        : parseDay(text);
      return start === null ? value : `Week of ${longDay.format(new Date(start))}`;
    }
    case "month": {
      const monthText = MONTH_TEXT.exec(text);
      if (monthText) {
        return `${longMonth.format(new Date(Date.UTC(Number(monthText[1]), Number(monthText[2]) - 1, 1)))} ${monthText[1]}`;
      }
      const day = parseDay(text);
      if (day === null) return value;
      const date = new Date(day);
      return `${longMonth.format(date)} ${date.getUTCFullYear()}`;
    }
    case "quarter":
    case "year":
      return formatAtGrain(value, grain, 2);
  }
}
