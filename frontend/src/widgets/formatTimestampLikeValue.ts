const shortMonthDayFormatter = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  timeZone: "UTC",
})

const shortMonthDayYearFormatter = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
  timeZone: "UTC",
})

const TIMESTAMP_LIKE_PATTERN =
  /^(?<year>\d{4})-(?<month>\d{2})-(?<day>\d{2})(?:[T\s](?<hour>\d{2}):(?<minute>\d{2})(?::(?<second>\d{2})(?:\.\d{1,6})?)?(?:Z|[+-](?<offsetHour>\d{2})(?::?(?<offsetMinute>\d{2}))?)?)?$/

function isOutOfRange(value: string | undefined, max: number): boolean {
  return value != null && Number(value) > max
}

interface FormatTimestampLikeValueOptions {
  includeYear?: boolean
}

export function formatTimestampLikeValue(
  value: string,
  options: FormatTimestampLikeValueOptions = {},
): string {
  const match = TIMESTAMP_LIKE_PATTERN.exec(value)
  if (!match?.groups) {
    return value
  }

  if (
    isOutOfRange(match.groups.hour, 23) ||
    isOutOfRange(match.groups.minute, 59) ||
    isOutOfRange(match.groups.second, 59) ||
    isOutOfRange(match.groups.offsetHour, 23) ||
    isOutOfRange(match.groups.offsetMinute, 59)
  ) {
    return value
  }

  const year = Number(match.groups.year)
  const month = Number(match.groups.month)
  const day = Number(match.groups.day)
  const date = new Date(Date.UTC(year, month - 1, day))

  if (
    date.getUTCFullYear() !== year ||
    date.getUTCMonth() !== month - 1 ||
    date.getUTCDate() !== day
  ) {
    return value
  }

  const formatter = options.includeYear
    ? shortMonthDayYearFormatter
    : shortMonthDayFormatter

  return formatter.format(date)
}
