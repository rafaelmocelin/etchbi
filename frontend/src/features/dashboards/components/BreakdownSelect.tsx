import type { BreakdownDeclaration } from '../api'
import { breakdownOptionLabel } from '../lib/breakdown'
import { Select } from '@/components/ui/select'

interface BreakdownSelectProps {
  declaration: BreakdownDeclaration
  /** The resolved selection (always one of the declaration's options). */
  value: string
  onChange: (column: string) => void
}

/**
 * The tile header's "group by" dropdown. Session state only: the parent owns
 * the selection and re-fetches the tile when it changes. Readers can use it too.
 */
export function BreakdownSelect({ declaration, value, onChange }: BreakdownSelectProps) {
  return (
    <div className="dashboard-tile-breakdown">
      <span className="dashboard-tile-breakdown__label" aria-hidden="true">
        By
      </span>
      <Select
        className="dashboard-tile-breakdown__select"
        aria-label="Group by"
        data-testid="tile-breakdown-select"
        size="compact"
        options={declaration.options.map((option) => ({
          value: option.column,
          label: breakdownOptionLabel(option),
        }))}
        value={value}
        onValueChange={onChange}
        onPointerDown={(event) => event.stopPropagation()}
        onMouseDown={(event) => event.stopPropagation()}
        onClick={(event) => event.stopPropagation()}
      />
    </div>
  )
}
