/** "site_tag" → "Site Tag" for chips, popovers, and tile pills. */
export function formatColumnLabel(column: string): string {
  return column
    .split('_')
    .filter((part) => part.length > 0)
    .map((part) => part[0].toUpperCase() + part.slice(1))
    .join(' ')
}
