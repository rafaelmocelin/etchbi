import { extractSourceTables } from '../sourceTables'
import { Chip } from '@/components/ui/chip'
import { SectionLabel } from '@/components/ui/section-label'

interface SourcesProps {
  queries: Array<{ sql: string }>
}

export function Sources({ queries }: SourcesProps) {
  const tables = extractSourceTables(queries)

  if (tables.length === 0) {
    return null
  }

  return (
    <div className="chat-source-list">
      <SectionLabel>{tables.length === 1 ? 'Source' : 'Sources'}</SectionLabel>
      {tables.map((table) => (
        <Chip key={table} className="chat-source-chip">
          {table}
        </Chip>
      ))}
    </div>
  )
}
