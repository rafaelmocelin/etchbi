import { SectionLabel } from '@/components/ui/section-label'
import { Button } from '@/components/ui/button'
import { ArrowRight } from 'lucide-react'

interface FollowUp {
  label: string
  prefill: string
}

interface FollowUpRailProps {
  items: FollowUp[]
  onPick: (item: FollowUp) => void
}

export function FollowUpRail({ items, onPick }: FollowUpRailProps) {
  if (items.length === 0) {
    return null
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
      <SectionLabel className="cx-eyebrow">Follow up</SectionLabel>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
        {items.map((item) => (
          <Button variant="ghost"
            key={`${item.label}:${item.prefill}`}
            type="button"
            className="cx-chip"
            onClick={() => onPick(item)}
          >
            {item.label}
            <ArrowRight size={14} aria-hidden="true" />
          </Button>
        ))}
      </div>
    </div>
  )
}
