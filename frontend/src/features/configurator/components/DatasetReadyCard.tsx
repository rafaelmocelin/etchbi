import { Link } from 'react-router-dom'

import { routePath } from '@/lib/routePolicy'
import { readSemanticSummary } from '@/features/configurator/semanticSummary'
import type { DatasetRecord } from '@/features/configurator/api'

interface DatasetReadyCardProps {
  datasetId: string
  summary: DatasetRecord
  /** Questions the agent asked but the admin left unanswered when finalizing. */
  openQuestionsAtFinalize: string[]
  /** Supplied only when the parent already has the connection record loaded. */
  connectionName?: string
}

function questionHref(datasetId: string, question: string): string {
  return `${routePath('datasetChat', { datasetId })}?q=${encodeURIComponent(question)}`
}

function QuestionLink({ datasetId, question }: { datasetId: string; question: string }) {
  return (
    <Link className="cf-ready__question" to={questionHref(datasetId, question)}>
      <span>{question}</span>
      <span aria-hidden="true" className="cf-ready__question-arrow">
        →
      </span>
    </Link>
  )
}

export function DatasetReadyCard({
  datasetId,
  summary,
  openQuestionsAtFinalize,
  connectionName,
}: DatasetReadyCardProps) {
  const semantic = readSemanticSummary(summary.semantic_layer)
  const questions = summary.starter_questions ?? []
  const visibleQuestions = questions.slice(0, 3)
  const remainingQuestions = questions.slice(3)
  const notes = [
    ...semantic.assumptions.map((text) => ({ kind: 'Assumption', text })),
    ...openQuestionsAtFinalize.map((text) => ({ kind: 'Left unanswered', text })),
  ]
  const settingsHref = routePath('datasetSettings', { datasetId })
  const purpose =
    semantic.purpose ?? 'Your table is configured. You can now ask questions in plain language.'
  const relation = `${summary.schema_name}.${summary.table_name}`

  return (
    <main className="cf-ready">
      <nav aria-label="Breadcrumb" className="cf-ready__breadcrumb">
        <Link to={routePath('datasets')}>Datasets</Link>
        <span aria-hidden="true">/</span>
        <code>{relation}</code>
      </nav>

      <header className="cf-ready__header">
        <h1>Dataset ready</h1>
        <p className="cf-ready__purpose">{purpose}</p>
        <div className="cf-ready__actions">
          <Link className="cf-ready__primary" to={routePath('datasetChat', { datasetId })}>
            Start asking questions
            <span aria-hidden="true">→</span>
          </Link>
          <Link className="cf-ready__settings" to={settingsHref}>
            Review dataset setup
          </Link>
        </div>
      </header>

      {notes.length > 0 ? (
        <section aria-labelledby="cf-ready-notes-title" className="cf-ready__notes">
          <h2 id="cf-ready-notes-title">
            {notes.length} setup {notes.length === 1 ? 'note' : 'notes'} to review
          </h2>
          <ul>
            {notes.map(({ kind, text }, index) => (
              <li key={`${kind}-${index}`}>
                <span className="cf-ready__note-kind">{kind}: </span>
                {text}
              </li>
            ))}
          </ul>
          <Link to={settingsHref}>Review these notes</Link>
        </section>
      ) : null}

      <section aria-labelledby="cf-ready-reporting-title" className="cf-ready__section">
        <h2 id="cf-ready-reporting-title">Reporting setup</h2>
        <dl className="cf-ready__facts">
          <dt>Reporting date</dt>
          <dd>
            {semantic.canonicalTimestamp ? (
              <code>{semantic.canonicalTimestamp}</code>
            ) : (
              <>
                No reporting date configured. <Link to={settingsHref}>Review dataset setup</Link>
              </>
            )}
          </dd>
          {semantic.defaultFilters.length > 0 ? (
            <>
              <dt>Default scope</dt>
              <dd className="cf-ready__filters">
                {semantic.defaultFilters.map((filter, index) => (
                  <div className="cf-ready__filter" key={`${filter.rationale ?? ''}-${index}`}>
                    {filter.rationale ? (
                      <span>{filter.rationale}</span>
                    ) : (
                      <>
                        <span>Default filter</span>
                        <code>{filter.sql}</code>
                      </>
                    )}
                  </div>
                ))}
              </dd>
            </>
          ) : null}
        </dl>
      </section>

      {questions.length > 0 ? (
        <section aria-labelledby="cf-ready-questions-title" className="cf-ready__section">
          <h2 id="cf-ready-questions-title">Start with a question</h2>
          <p className="cf-ready__hint">Choose a question, then edit it before sending.</p>
          <div className="cf-ready__questions">
            {visibleQuestions.map((question, index) => (
              <QuestionLink
                datasetId={datasetId}
                key={`${index}-${question}`}
                question={question}
              />
            ))}
          </div>
          {remainingQuestions.length > 0 ? (
            <details className="cf-ready__more">
              <summary>Show {remainingQuestions.length} more questions</summary>
              <div className="cf-ready__questions">
                {remainingQuestions.map((question, index) => (
                  <QuestionLink
                    datasetId={datasetId}
                    key={`${index + 3}-${question}`}
                    question={question}
                  />
                ))}
              </div>
            </details>
          ) : null}
        </section>
      ) : null}

      <details className="cf-ready__technical">
        <summary>Dataset details</summary>
        <p className="cf-ready__detail-hint">Connection, row meaning, and available fields</p>
        <dl className="cf-ready__facts cf-ready__detail-facts">
          <dt>Table</dt>
          <dd>
            <code>{relation}</code>
          </dd>
          {connectionName ? (
            <>
              <dt>Connection</dt>
              <dd>
                <code>{connectionName}</code>
              </dd>
            </>
          ) : null}
          {semantic.grain ? (
            <>
              <dt>Each row represents</dt>
              <dd>{semantic.grain}</dd>
            </>
          ) : null}
          {semantic.measures.length > 0 ? (
            <>
              <dt>Numeric fields</dt>
              <dd className="cf-ready__field-list">
                {semantic.measures.map((column) => (
                  <code key={column.name}>{column.name}</code>
                ))}
              </dd>
            </>
          ) : null}
          {semantic.dimensions.length > 0 ? (
            <>
              <dt>Group and filter fields</dt>
              <dd className="cf-ready__field-list">
                {semantic.dimensions.map((column) => (
                  <code key={column.name}>{column.name}</code>
                ))}
              </dd>
            </>
          ) : null}
        </dl>
      </details>
    </main>
  )
}
