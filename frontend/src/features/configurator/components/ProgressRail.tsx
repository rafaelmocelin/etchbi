import { CheckIcon } from '@/features/configurator/components/icons'

export type RailSegmentState = 'done' | 'active' | 'pending'

export interface RailSegment {
  key: string
  eyebrow: string
  value: string
  state: RailSegmentState
  /** Shown in the pending/active dot; ignored once state is 'done' (check icon instead). */
  stepNumber: number
  /** Active-only: swap the step-number digit for a spinner (used for the live profiling step). */
  spinner?: boolean
}

interface ProgressRailProps {
  segments: RailSegment[]
}

/**
 * The compact 4-segment "Connection / Table / Profile / Clarify" rail that
 * replaces the old stacked step cards. One instance renders across every
 * configurator state (picking a connection, profiling, clarifying, done).
 */
export function ProgressRail({ segments }: ProgressRailProps) {
  return (
    <div className="cf-rail" role="list" aria-label="Configurator progress">
      {segments.map((segment, index) => (
        <div key={segment.key} className="cf-extracted-95">
          <div
            aria-label={`${segment.eyebrow}${segment.value ? `: ${segment.value}` : ''}`}
            aria-current={segment.state === 'active' ? 'step' : undefined}
            className="cf-rail__seg"
            data-state={segment.state}
            role="listitem"
          >
            <span className="cf-rail__dot" data-state={segment.state}>
              {segment.state === 'done' ? (
                <CheckIcon />
              ) : segment.state === 'active' && segment.spinner ? (
                <span className="cf-rail__spinner" />
              ) : (
                segment.stepNumber
              )}
            </span>
            <span className="cf-rail__labels">
              <span className="cf-rail__eyebrow">{segment.eyebrow}</span>
              {segment.value ? <span className="cf-rail__value">{segment.value}</span> : null}
            </span>
          </div>
          {index < segments.length - 1 ? (
            <div className="cf-rail__connector" aria-hidden="true" />
          ) : null}
        </div>
      ))}
    </div>
  )
}
