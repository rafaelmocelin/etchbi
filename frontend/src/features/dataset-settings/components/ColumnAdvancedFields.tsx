type DraftColumn = Record<string, unknown>

type Props = {
  column: DraftColumn
  canEdit: boolean
  onChange: (patch: Partial<DraftColumn>) => void
}

const SCALAR_FIELDS: Array<{ key: string; label: string }> = [
  { key: 'role', label: 'Role' },
  { key: 'unit', label: 'Unit' },
  { key: 'currency', label: 'Currency' },
  { key: 'nullable_meaning', label: 'Nullable meaning' },
  { key: 'confidence', label: 'Confidence' },
  { key: 'stats_source', label: 'Stats source' },
]

function readStr(v: unknown): string {
  return typeof v === 'string' ? v : ''
}

function readStrArr(v: unknown): string[] {
  if (Array.isArray(v)) return v.filter((x): x is string => typeof x === 'string')
  return []
}

function readStrRecord(v: unknown): Record<string, string> {
  if (typeof v === 'object' && v !== null && !Array.isArray(v)) {
    return Object.fromEntries(
      Object.entries(v).filter(([, val]) => typeof val === 'string'),
    ) as Record<string, string>
  }
  return {}
}

export function ColumnAdvancedFields({ column, canEdit, onChange }: Props) {
  const scalarsEmpty = SCALAR_FIELDS.every((f) => !readStr(column[f.key]))
  const synonymsEmpty = readStrArr(column.synonyms).length === 0
  const enumEmpty = Object.keys(readStrRecord(column.enum_values)).length === 0

  if (!canEdit && scalarsEmpty && synonymsEmpty && enumEmpty) return null

  const enumEntries = Object.entries(readStrRecord(column.enum_values))

  return (
    <details
      className="group ds-inline-1"
      style={{
        padding: '12px 14px',
      }}
    >
      <summary className="cursor-pointer ds-inline-2">Show advanced fields</summary>
      <div className="grid gap-3" style={{ paddingTop: 14 }}>
        {SCALAR_FIELDS.map(({ key, label }) => (
          <label key={key} className="grid gap-1">
            <span className="ds-fld ds-inline-3" style={{ marginBottom: 0 }}>
              {label}
            </span>
            <input
              className="ds-in ds-inline-4"
              disabled={!canEdit}
              onChange={(e) => onChange({ [key]: e.target.value || null })}
              style={{ height: 34}}
              value={readStr(column[key])}
            />
          </label>
        ))}

        <label className="grid gap-1">
          <span className="ds-fld ds-inline-5" style={{ marginBottom: 0 }}>
            Synonyms (comma-separated)
          </span>
          <input
            className="ds-in ds-inline-6"
            disabled={!canEdit}
            onChange={(e) => {
              const arr = e.target.value
                .split(',')
                .map((s) => s.trim())
                .filter(Boolean)
              onChange({ synonyms: arr.length > 0 ? arr : null })
            }}
            style={{ height: 34}}
            value={readStrArr(column.synonyms).join(', ')}
          />
        </label>

        {enumEntries.length > 0 ? (
          <div className="grid gap-1">
            <span className="ds-fld ds-inline-7" style={{ marginBottom: 0 }}>
              Enum values
            </span>
            <dl
              className="grid gap-1 ds-inline-8"
              style={{
                padding: '8px 12px',
              }}
            >
              {enumEntries.map(([k, v]) => (
                <div key={k} className="flex gap-2 ds-inline-9" >
                  <dt className="ds-mono ds-inline-10" >{k}</dt>
                  <dd  className="ds-inline-11">{v}</dd>
                </div>
              ))}
            </dl>
          </div>
        ) : null}
      </div>
    </details>
  )
}
