import type { ReactNode } from 'react'

import { Markdown } from '@/components/Markdown'
import { orderedPlacedVisuals, splitPlacements, type AnswerVisual } from '@/lib/answerParts'
import { WidgetRenderer } from '@/widgets/WidgetRenderer'
import { formatLocalTime } from '../chatIndex'
import { SqlPane } from './SqlPane'
import { Sources } from './Sources'

interface QueryRecord {
  query_id: string
  sql: string
  purpose: string
  rowCount: number
  durationMs: number
  rows: Record<string, unknown>[]
  errorCode?: string
  errorMessage?: string
}

interface AnswerCardProps {
  prose?: string
  /** The one widget of a turn written before visual blocks. */
  widgets?: Record<string, unknown>[]
  /** The visuals the prose places with `[[visual:<id>]]`; drawn where placed. */
  visuals?: AnswerVisual[]
  /** Extra controls drawn on each placed visual (its Keep and Add to report menu). */
  renderVisualActions?: (visual: AnswerVisual) => ReactNode
  queries?: QueryRecord[]
  showQueryDetails?: boolean
  /** Client-side timestamp captured when this turn's `done` SSE
   * event arrived, shown as "Read at h:mm a". Never fabricated when absent. */
  completedAt?: number
  /** The operation represented by this receipt has since been reverted. */
  undone?: boolean
  children?: ReactNode
}

export function AnswerCard({
  prose,
  widgets = [],
  visuals = [],
  renderVisualActions,
  queries = [],
  showQueryDetails = true,
  completedAt,
  undone = false,
  children,
}: AnswerCardProps) {
  const { headline, body } = splitExplicitHeading(prose)
  const resultRows = latestSuccessfulQueryRows(queries)

  const body_ = (
    <>
      {visuals.length > 0 ? (
        <PlacedAnswer
          body={body}
          visuals={visuals}
          queries={queries}
          renderVisualActions={renderVisualActions}
        />
      ) : (
        <>
          {body && <Markdown content={body} variant="chat" />}

          {widgets.length > 0 && (
            <div style={{ display: 'grid', gap: 'var(--space-12)', minWidth: 0 }}>
              {widgets.map((widget, index) => (
                <WidgetRenderer key={index} spec={widget} rows={resultRows} />
              ))}
            </div>
          )}
        </>
      )}

      <Sources queries={queries} />

      {showQueryDetails
        ? queries.map((query) => (
            <SqlPane
              key={query.query_id}
              sql={query.sql}
              purpose={query.purpose}
              rowCount={query.rowCount}
              durationMs={query.durationMs}
              rows={query.rows}
              errorCode={query.errorCode}
              errorMessage={query.errorMessage}
            />
          ))
        : null}

      {children}
    </>
  )

  return (
    <div className="cx-result" data-testid="answer-card">
      {headline || completedAt || undone ? (
        <div className="cx-result__head">
          <div style={{ minWidth: 0 }}>
            {headline && <h2 className="cx-result__title">{headline}</h2>}
            {completedAt ? (
              <div className="cx-result__meta">Read at {formatLocalTime(completedAt)}</div>
            ) : null}
          </div>
          {undone ? (
            <span className="cx-result__status" role="status">
              Undone
            </span>
          ) : null}
        </div>
      ) : null}
      <div className="cx-result__body">{body_}</div>
    </div>
  )
}

/** The text and visuals in the order the model placed them. A visual the text never
 * placed follows the text; a placement with no visual (a stream cut short) draws nothing. */
function PlacedAnswer({
  body,
  visuals,
  queries,
  renderVisualActions,
}: {
  body?: string
  visuals: AnswerVisual[]
  queries: QueryRecord[]
  renderVisualActions?: (visual: AnswerVisual) => ReactNode
}) {
  const byId = new Map(visuals.map((visual) => [visual.id, visual]))
  const parts = splitPlacements(body ?? '')
  const drawn = new Set<string>()
  const placed = new Set(orderedPlacedVisuals(body ?? '', visuals).map((visual) => visual.id))

  const draw = (visual: AnswerVisual) => (
    <div
      key={`visual-${visual.id}`}
      data-testid="answer-visual"
      data-visual-id={visual.id}
      style={{ minWidth: 0, position: 'relative' }}
    >
      <WidgetRenderer
        spec={visual.spec}
        rows={rowsOfQuery(queries, visual.queryId)}
        question={visual.title ?? undefined}
      />
      {renderVisualActions?.(visual)}
    </div>
  )

  return (
    <>
      {parts.map((part, index) => {
        if (part.kind === 'md') {
          return <Markdown key={`md-${index}`} content={part.value} variant="chat" />
        }
        const visual = byId.get(part.value)
        if (!visual || drawn.has(part.value)) return null
        drawn.add(part.value)
        return draw(visual)
      })}
      {visuals.filter((visual) => !placed.has(visual.id)).map(draw)}
    </>
  )
}

function rowsOfQuery(
  queries: QueryRecord[],
  queryId?: string | null,
): Record<string, unknown>[] | undefined {
  if (!queryId) return undefined
  const rows = queries.find((query) => query.query_id === queryId)?.rows
  return Array.isArray(rows) && rows.length > 0 ? rows : undefined
}

/** ATX-only (`# …`). Sentence-first emit_prose stays in the body under the widget. */
function splitExplicitHeading(prose?: string): { headline?: string; body?: string } {
  const trimmed = prose?.trim()
  if (!trimmed) {
    return {}
  }

  const headingMatch = trimmed.match(/^#{1,6}\s+(.+?)(?:\n|$)/)
  if (headingMatch) {
    const headline = stripInlineMarkdown(headingMatch[1].trim())
    const body = trimmed.slice(headingMatch[0].length).trim()
    return { headline, body: body || undefined }
  }

  return { body: trimmed }
}

function latestSuccessfulQueryRows(queries: QueryRecord[]): Record<string, unknown>[] | null {
  for (let index = queries.length - 1; index >= 0; index -= 1) {
    const rows = queries[index]?.rows
    if (Array.isArray(rows) && rows.length > 0) {
      return rows
    }
  }
  return null
}

function stripInlineMarkdown(value: string): string {
  return value
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .replace(/__([^_]+)__/g, '$1')
    .replace(/\*([^*]+)\*/g, '$1')
    .replace(/_([^_]+)_/g, '$1')
    .replace(/~~([^~]+)~~/g, '$1')
    .trim()
}
