import { StatusDot } from '@/components/ui/status-dot'
import type { PinFreshness } from './pinLibrary'

const TIER_STATUS = {
  fresh: 'positive',
  stale: 'warning',
  failed: 'negative',
  refreshing: 'muted',
  stalled: 'warning',
  empty: 'muted',
  never: 'muted',
} as const

export interface FreshnessPillProps {
  freshness: PinFreshness
}

/** Compact freshness indicator: a colored dot + label, e.g. "Fresh · 2h". */
export function FreshnessPill({ freshness }: FreshnessPillProps) {
  return (
    <span className="pl-freshness" data-status={TIER_STATUS[freshness.tier]}>
      <StatusDot className="pl-freshness-dot" status={TIER_STATUS[freshness.tier]} />
      {freshness.label}
    </span>
  )
}
