import { Button } from '@/components/ui/button'

import { ChevronRight } from 'lucide-react'
import { useState } from 'react'

import { SqlPane } from '@/features/chat/components/SqlPane'

import type { AgentTimelineStep } from './agentTimeline'

interface AgentTimelineProps {
  steps: AgentTimelineStep[]
  streaming: boolean
}

export function PublicWorkTimeline({ steps, streaming }: AgentTimelineProps) {
  const [expanded, setExpanded] = useState(false)
  const visible = streaming || expanded

  if (streaming && steps.length === 0) {
    return <WorkPulse />
  }

  if (steps.length === 0) return null

  const queryCount = steps.filter((step) => step.query).length
  const totalDurationMs = steps.reduce((sum, step) => sum + (step.query?.durationMs ?? 0), 0)
  const meta = queryCount > 0 ? `${queryCount} ${queryCount === 1 ? 'query' : 'queries'} · ${totalDurationMs} ms` : null

  return (
    <div data-testid="agent-timeline" className="cx-steps">
      {!streaming ? (
        <Button variant="ghost"
          type="button"
          data-testid="agent-timeline-summary"
          aria-expanded={expanded}
          className="cx-stepshd"
          onClick={() => setExpanded((value) => !value)}
        >
          <ChevronRight
            size={14}
            style={{ transform: `rotate(${expanded ? 90 : 0}deg)`, transition: 'transform 140ms' }}
          />
          <span className="chat-work-summary">
            {`${steps.length} work ${steps.length === 1 ? 'step' : 'steps'}`}
          </span>
          {meta ? <span className="cx-meta chat-work-meta">{meta}</span> : null}
          <div style={{ flex: 1 }} />
          <span className="chat-work-meta">{expanded ? 'Hide' : 'Show'}</span>
        </Button>
      ) : null}

      {visible
        ? steps.map((step, index) => (
            <ChatWorkStep
              key={step.id}
              step={step}
              emphasized={streaming && index === steps.length - 1}
              first={index === 0}
            />
          ))
        : null}
    </div>
  )
}

function ChatWorkStep({
  step,
  emphasized,
  first,
}: {
  step: AgentTimelineStep
  emphasized: boolean
  first: boolean
}) {
  return (
    <div
      data-testid={`agent-timeline-step-${step.id}`}
      className={`cx-step${first ? ' chat-work-step--first' : ''}`}
    >
      <span
        className="cx-dot"
        aria-label={step.state === 'running' ? 'Running' : step.state === 'failed' ? 'Failed' : 'Completed'}
        data-live={step.state === 'running' ? '1' : '0'}
        data-done={step.state === 'done' ? '1' : '0'}
        data-failed={step.state === 'failed' ? '1' : '0'}
      />
      <span style={{ minWidth: 0 }}>
        <span
          className={`chat-work-label${emphasized ? ' chat-work-label--emphasized' : ''}`}
        >
          {step.label}
        </span>
        {step.query ? (
          <SqlPane
            inline
            state={step.query.state}
            sql={step.query.sql}
            purpose={step.query.purpose}
            rowCount={step.query.rowCount}
            durationMs={step.query.durationMs}
            rows={step.query.rows ?? []}
            errorCode={step.query.errorCode}
            errorMessage={step.query.errorMessage}
          />
        ) : null}
      </span>
      <span className="cx-meta chat-work-meta">
        {step.query?.durationMs !== undefined ? `${step.query.durationMs} ms` : ''}
      </span>
    </div>
  )
}

function WorkPulse() {
  return (
    <div
      data-testid="agent-timeline-pulse"
      style={{ display: 'flex', gap: 5, alignItems: 'center', padding: '4px 0', marginBottom: 12 }}
    >
      {[0, 1, 2].map((index) => (
        <span
          key={index}
          className="chat-work-pulse-dot"
          style={{
            animation: `pulse 600ms ease-in-out ${index * 150}ms infinite`,
          }}
        />
      ))}
      <style>{`@keyframes pulse { 0%,100%{opacity:1;transform:scale(1)} 50%{opacity:0.4;transform:scale(1.3)} }`}</style>
    </div>
  )
}
