/** A literal label must never look like a missing value or an empty cell. */
export function categoryLabel(value: string | null): string {
  if (value === null) return 'Missing'
  if (value === '') return 'Empty text'
  if (value === 'Missing' || value === 'Empty text' || value === '(All)' ||
      value.startsWith('"') || value.trim() !== value) return JSON.stringify(value)
  return value
}
