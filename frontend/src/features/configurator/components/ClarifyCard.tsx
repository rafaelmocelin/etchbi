import { useEffect, useRef } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Panel } from '@/components/ui/panel'
import { ArrowRightIcon, CheckIcon } from '@/features/configurator/components/icons'
import type { ClarifyPair } from '@/features/configurator/clarifyPairs'

interface ClarifyCardProps {
  pairs: ClarifyPair[]
  clarificationIdle: boolean
  draftAnswer: string
  onChangeDraft: (value: string) => void
  onSend: () => void
  canSend: boolean
  isSubmitting: boolean
  isFinalizing: boolean
  onFinalize: () => void
}

/** Splits `question` on backtick spans and renders them as inline mono chips. */
function QuestionText({ text }: { text: string }) {
  const parts = text.split(/(`[^`]+`)/g)

  return (
    <>
      {parts.map((part, index) =>
        part.startsWith('`') && part.endsWith('`') && part.length > 1 ? (
          <code key={index} className="cf-extracted-9">
            {part.slice(1, -1)}
          </code>
        ) : (
          <span key={index}>{part}</span>
        ),
      )}
    </>
  )
}

function AnsweredRow({ pair }: { pair: ClarifyPair }) {
  return (
    <div className="cf-qrow cf-history__row">
      <span className="cf-history__check" aria-hidden="true">
        <CheckIcon />
      </span>
      <div className="cf-history__copy">
        <p className="cf-history__question">{pair.question}</p>
        <p className="cf-history__answer">{pair.answer}</p>
      </div>
    </div>
  )
}

function ActiveRow({
  pair,
  draftAnswer,
  onChangeDraft,
  onSend,
  canSend,
  isSubmitting,
}: {
  pair: ClarifyPair
  draftAnswer: string
  onChangeDraft: (value: string) => void
  onSend: () => void
  canSend: boolean
  isSubmitting: boolean
}) {
  return (
    <section className="cf-active-question" aria-labelledby="configurator-question-label">
      <p className="cf-question-number" id="configurator-question-label">
        Question {pair.index}
      </p>
      <p className="cf-question-text" id="configurator-question-text" tabIndex={-1}>
        <QuestionText text={pair.question} />
      </p>

      {pair.options.length > 0 ? (
        <fieldset className="cf-options">
          <legend className="sr-only">Suggested answers</legend>
          {pair.options.map((option) => (
            <label className="cf-option" data-on={draftAnswer === option ? '1' : '0'} key={option}>
              <input
                checked={draftAnswer === option}
                name="configurator-suggested-answer"
                onChange={() => onChangeDraft(option)}
                type="radio"
                value={option}
              />
              <span>{option}</span>
            </label>
          ))}
        </fieldset>
      ) : null}

      <div className="cf-answer-entry">
        <label className="cf-answer-label" htmlFor="configurator-answer">
          Answer in your own words
        </label>
        <Input
          className="cf-in"
          id="configurator-answer"
          onChange={(event) => onChangeDraft(event.target.value)}
          value={draftAnswer}
        />
        <Button
          className="cf-btn cf-btn--brand cf-continue"
          disabled={!canSend || isSubmitting}
          onClick={onSend}
          type="button"
        >
          {isSubmitting ? 'Continuing…' : 'Continue'}
          <ArrowRightIcon size={13} strokeWidth={2.2} />
        </Button>
      </div>
    </section>
  )
}

function ThinkingRow() {
  return (
    <div data-testid="clarification-idle" className="cf-extracted-21">
      <span className="cf-extracted-22">
        {[0, 0.15, 0.3].map((delay) => (
          <span
            key={delay}
            className="cf-extracted-23"
            style={{ animation: `cf-blink 1.2s infinite ${delay}s` }}
          />
        ))}
      </span>
      <span className="cf-extracted-24">Thinking…</span>
    </div>
  )
}

export function ClarifyCard({
  pairs,
  clarificationIdle,
  draftAnswer,
  onChangeDraft,
  onSend,
  canSend,
  isSubmitting,
  isFinalizing,
  onFinalize,
}: ClarifyCardProps) {
  const answeredPairs = pairs.filter((pair) => pair.answer !== null)
  const activePair = pairs.findLast((pair) => pair.answer === null)
  const pendingPairId = activePair?.id
  const focusNextQuestion = useRef(false)

  useEffect(() => {
    if (pendingPairId === undefined) return
    const input = document.getElementById('configurator-answer')
    input?.scrollIntoView?.({ block: 'center', behavior: 'auto' })
    if (focusNextQuestion.current) {
      document.getElementById('configurator-question-text')?.focus()
      focusNextQuestion.current = false
    }
  }, [pendingPairId])

  return (
    <Panel className="cf-card cf-card--fill">
      <div className="cf-clarify__head">
        <div>
          <p className="cf-extracted-25">Clarify the dataset</p>
          <p className="cf-extracted-26">
            Short questions — your answers become part of the semantic layer.
          </p>
        </div>
      </div>

      <div className="cf-clarify__body">
        {answeredPairs.length > 0 ? (
          <details className="cf-history">
            <summary>Previous answers · {answeredPairs.length}</summary>
            <div className="cf-history__list">
              {answeredPairs.map((pair) => (
                <AnsweredRow key={pair.id} pair={pair} />
              ))}
            </div>
          </details>
        ) : null}

        {activePair ? (
          <ActiveRow
            canSend={canSend}
            draftAnswer={draftAnswer}
            isSubmitting={isSubmitting}
            onChangeDraft={onChangeDraft}
            onSend={() => {
              focusNextQuestion.current = true
              onSend()
            }}
            pair={activePair}
          />
        ) : null}

        {clarificationIdle ? (
          <>
            {activePair || answeredPairs.length > 0 ? <div className="cf-divider" /> : null}
            <ThinkingRow />
          </>
        ) : null}
      </div>

      <div className="cf-clarify__footer">
        <span className="cf-extracted-30">
          Done answering? Anything left open is noted for the semantic layer — you can edit
          everything there later.
        </span>
        <div className="cf-extracted-31" />
        <Button
          className="cf-btn cf-extracted-32"
          disabled={isFinalizing}
          onClick={onFinalize}
          type="button"
        >
          {isFinalizing ? 'Finishing…' : 'Finish now'}
        </Button>
      </div>
    </Panel>
  )
}
