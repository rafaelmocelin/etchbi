import { Panel } from '@/components/ui/panel'
import { Button } from '@/components/ui/button'
import { useState } from 'react'

import {
  ArrowDownIcon,
  ChevronDownIcon,
  ChevronRightIcon,
  SparkleIcon,
} from '@/features/configurator/components/icons'
import type { ProfileStep, TraceItem } from '@/features/configurator/types'

interface ProfileTraceProps {
  stopped?: boolean
  items: TraceItem[]
  /** First `ask_clarification_started` received, or the summary loaded — switches live → receipt. */
  profileComplete: boolean
  profileDurationMs?: number
  /** Profiling finished with zero questions asked and the run hasn't finalized yet. */
  showFinalize: boolean
  isFinalizing: boolean
  onFinalize: () => void
}

function formatSeconds(ms: number, decimals = 2): string {
  return (ms / 1000).toFixed(decimals)
}

function formatPreviewValue(value: unknown): string {
  if (value === null) return 'null'
  if (value === undefined) return ''
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function ResultSampleTable({
  rows,
  queryId,
}: {
  rows: Record<string, unknown>[]
  queryId?: string
}) {
  const columns = Array.from(
    rows.reduce<Set<string>>((acc, row) => {
      Object.keys(row).forEach((key) => acc.add(key))
      return acc
    }, new Set<string>()),
  )

  return (
    <div className="cf-extracted-61">
      <p className="cf-extracted-62">Sample rows</p>
      <div className="cf-extracted-63">
        <table data-testid={`result-sample-${queryId ?? 'unknown'}`} className="cf-extracted-64">
          <thead>
            <tr>
              {columns.map((column) => (
                <th key={column} className="cf-extracted-65">
                  {column}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, rowIndex) => (
              <tr key={rowIndex}>
                {columns.map((column) => (
                  <td key={`${rowIndex}-${column}`} className={typeof row[column] === 'number' ? 'cf-extracted-66 figures' : 'cf-extracted-66'}>
                    {formatPreviewValue(row[column])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function StepRow({ step }: { step: ProfileStep }) {
  const [sqlOpen, setSqlOpen] = useState(false)

  return (
    <div className="cf-extracted-67">
      <span className="cf-extracted-68">
        {step.state === 'running' ? (
          <span className="cf-extracted-69" />
        ) : (
          <span
            className="cf-extracted-70"
            data-state={step.state}
          />
        )}
      </span>

      <div className="cf-extracted-71">
        <span className="cf-extracted-72">{step.label}</span>
        {step.state !== 'running' && step.sql ? (
          <button
            className="cf-sql cf-extracted-73"
            onClick={() => setSqlOpen((open) => !open)}
            type="button"
          >
            <span className="cf-sql__chevron" data-open={sqlOpen ? '1' : '0'}>
              <ChevronRightIcon />
            </span>
            SQL
          </button>
        ) : null}

        {sqlOpen && step.sql ? (
          <pre data-testid={`sql-block-${step.queryId ?? step.stepId}`} className="cf-extracted-74">
            <code>{step.sql}</code>
          </pre>
        ) : null}

        {step.state === 'done' &&
        step.purpose === 'sample_rows' &&
        step.resultSample !== undefined &&
        step.resultSample.length > 0 ? (
          <ResultSampleTable queryId={step.queryId ?? step.stepId} rows={step.resultSample} />
        ) : null}

        {step.state === 'failed' && step.errorMessage ? (
          <p className="cf-extracted-75">{step.errorMessage}</p>
        ) : null}
      </div>

      <div className="cf-meta">
        {step.state === 'running' ? 'running' : null}
        {step.state === 'done' && step.rowCount !== undefined ? (
          <>
            <b>{step.rowCount.toLocaleString()} rows</b>
            {step.durationMs !== undefined ? ` · ${formatSeconds(step.durationMs)}s` : null}
          </>
        ) : null}
        {step.state === 'failed' ? <span className="cf-extracted-76">Failed</span> : null}
      </div>
    </div>
  )
}

function CommentaryRow({ text }: { text: string }) {
  return (
    <div className="cf-extracted-77">
      <span />
      <p className="cf-extracted-78">{text}</p>
    </div>
  )
}

function TraceRows({ items }: { items: TraceItem[] }) {
  return (
    <>
      {items.map((item) =>
        item.kind === 'step' ? (
          <StepRow key={item.stepId} step={item} />
        ) : (
          <CommentaryRow key={item.id} text={item.text} />
        ),
      )}
    </>
  )
}

export function ProfileTrace({
  stopped,
  items,
  profileComplete,
  profileDurationMs,
  showFinalize,
  isFinalizing,
  onFinalize,
}: ProfileTraceProps) {
  const [expanded, setExpanded] = useState(false)
  const queryCount = items.filter((item) => item.kind === 'step').length

  if (stopped) {
    return items.length > 0 ? <TraceRows items={items} /> : null
  }

  if (profileComplete) {
    const seconds =
      profileDurationMs !== undefined ? formatSeconds(profileDurationMs, 1) : undefined

    return (
      <Panel className="cf-card">
        <div className="cf-extracted-79">
          <span className="cf-extracted-80">
            <SparkleIcon />
          </span>
          <span className="cf-extracted-81">Profile complete</span>
          <span className="cf-meta cf-extracted-82">
            {queryCount} {queryCount === 1 ? 'query' : 'queries'}
            {seconds !== undefined ? ` · ${seconds}s` : ''}
          </span>
          <div className="cf-extracted-83" />
          {showFinalize ? (
            <Button className="cf-btn" disabled={isFinalizing} onClick={onFinalize} type="button">
              {isFinalizing ? 'Finishing…' : 'Finish now'}
            </Button>
          ) : null}
          <button
            onClick={() => setExpanded((value) => !value)}
            className="cf-extracted-84"
            type="button"
          >
            View trace
            <span
              className="cf-extracted-85"
              style={{ transform: expanded ? 'rotate(180deg)' : 'none' }}
            >
              <ChevronDownIcon />
            </span>
          </button>
        </div>

        {expanded ? (
          <div className="cf-extracted-86">
            <TraceRows items={items} />
          </div>
        ) : null}
      </Panel>
    )
  }

  return (
    <>
      <Panel className="cf-card">
        <div className="cf-extracted-87">
          <span className="cf-extracted-88">
            <SparkleIcon />
          </span>
          <div>
            <p className="cf-extracted-89">Configurator agent</p>
            <p className="cf-extracted-90">
              Reading the table so it only asks what it can&apos;t infer
            </p>
          </div>
          <div className="cf-extracted-91" />
          <span className="cf-pill">
            <span className="cf-pill__dot" />
            Profiling
          </span>
        </div>

        <div className="cf-extracted-92">
          <TraceRows items={items} />
        </div>
      </Panel>

      <div className="cf-extracted-93">
        <ArrowDownIcon />
        <span className="cf-extracted-94">
          Next: the configurator asks only what the profile couldn&apos;t answer — usually 1–3
          questions.
        </span>
      </div>
    </>
  )
}
