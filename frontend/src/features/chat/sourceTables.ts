/** The tables an answer's queries read, for its Sources line. */
export function extractSourceTables(queries: Array<{ sql: string }>): string[] {
  const tables = new Set<string>()
  const tablePattern =
    /\b(?:from|join)\s+(?:lateral\s+)?((?:"[^"]+"|\w+)(?:\.(?:"[^"]+"|\w+))?|\()/gi
  // A name the query defines itself (`WITH rev AS (…)`) is not a source table.
  const ctePattern = /(?:\bwith(?:\s+recursive)?|,)\s*("[^"]+"|\w+)\s+as\s*\(/gi

  for (const query of queries) {
    const defined = new Set(
      [...query.sql.matchAll(ctePattern)].map((match) =>
        match[1].replaceAll('"', '').toLowerCase(),
      ),
    )
    for (const match of query.sql.matchAll(tablePattern)) {
      const rawTable = match[1]?.replaceAll('"', '').trim()
      if (!rawTable || rawTable === '(') continue
      const remainder = query.sql.slice((match.index ?? 0) + match[0].length)
      if (/\blateral\s+/i.test(match[0]) && /^\s*\(/.test(remainder)) {
        continue
      }
      if (!defined.has(rawTable.toLowerCase())) {
        tables.add(rawTable)
      }
    }
  }

  return [...tables]
}
