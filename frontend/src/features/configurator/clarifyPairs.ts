import type { ClarificationQuestion } from '@/features/configurator/types'

/**
 * A single clarification question paired with its answer (if any). Derived
 * from the flat `clarificationMessages` list (`ai` question followed by its
 * `user` answer) rather than restructuring SSE state — the backend's
 * one-question-at-a-time loop guarantees strict ai → user → ai → user
 * ordering, so a single sequential scan is enough.
 */
export interface ClarifyPair {
  /** id of the `ai` message that asked this question. */
  id: string
  /** 1-based position among questions asked so far. */
  index: number
  question: string
  options: string[]
  /** null while the question is still awaiting an answer. */
  answer: string | null
}

export function pairClarificationMessages(
  messages: ClarificationQuestion[],
): ClarifyPair[] {
  const pairs: ClarifyPair[] = []

  for (const message of messages) {
    if (message.role === 'ai') {
      pairs.push({
        id: message.id,
        index: pairs.length + 1,
        question: message.text,
        options: message.options,
        answer: null,
      })
      continue
    }

    const active = pairs[pairs.length - 1]
    if (active && active.answer === null) {
      active.answer = message.text
    }
  }

  return pairs
}

/** The question text of the currently unanswered pair, if any. */
export function activeClarificationQuestion(
  messages: ClarificationQuestion[],
): string | null {
  const last = messages[messages.length - 1]
  return last?.role === 'ai' ? last.text : null
}

/**
 * Durable session snapshot as GET /configurator/session returns it.
 * Only the fields the idle-recovery path needs; extra payload is ignored.
 */
export interface ConfiguratorSessionQuestionSource {
  session: {
    status: string
    resumable_state?: { next_question_id?: string | null } | null
  }
  events: ReadonlyArray<{
    event?: {
      event_type?: string
      question_id?: string
      answer_id?: string
      prompt?: string
      options?: unknown
      value?: unknown
    }
  }>
}

export interface PendingClarification {
  questionId: string
  question: string
  options: string[]
}

/**
 * The question the agent is blocked on, when the SSE stream never delivered it.
 * Progress in the UI is derived from in-memory messages, so a missed
 * `ask_clarification_started` leaves the card on "Thinking…" at N/N.
 */
export function pendingClarificationFromSession(
  snapshot: ConfiguratorSessionQuestionSource,
  knownQuestionIds: Iterable<string>,
): PendingClarification | null {
  if (snapshot.session.status === 'finalized') return null

  const nextId = snapshot.session.resumable_state?.next_question_id
  if (typeof nextId !== 'string' || nextId.length === 0) return null
  if (new Set(knownQuestionIds).has(nextId)) return null

  const match = snapshot.events.find(
    (row) =>
      row.event?.event_type === 'question' && row.event.question_id === nextId,
  )
  const prompt = match?.event?.prompt
  if (typeof prompt !== 'string' || prompt.length === 0) return null

  const rawOptions = match?.event?.options
  const options = Array.isArray(rawOptions)
    ? rawOptions.filter((item): item is string => typeof item === 'string')
    : []

  return { questionId: nextId, question: prompt, options }
}

function stringOptions(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string')
    : []
}

function answerText(value: unknown): string | null {
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return null
}

/**
 * Rebuild the in-memory Q&A list from the durable session so a refresh of
 * `/datasets/:id/configure` shows every answered pair plus the pending
 * question, instead of an empty Clarify card waiting on SSE.
 */
export function clarificationMessagesFromSession(
  snapshot: ConfiguratorSessionQuestionSource,
): ClarificationQuestion[] {
  const messages: ClarificationQuestion[] = []

  for (const row of snapshot.events) {
    const event = row.event
    if (event === undefined) continue

    if (event.event_type === 'question') {
      const questionId = event.question_id
      const prompt = event.prompt
      if (typeof questionId !== 'string' || questionId.length === 0) continue
      if (typeof prompt !== 'string' || prompt.length === 0) continue
      messages.push({
        id: questionId,
        role: 'ai',
        text: prompt,
        options: stringOptions(event.options),
      })
      continue
    }

    if (event.event_type === 'answer') {
      const text = answerText(event.value)
      if (text === null) continue
      const answerId =
        typeof event.answer_id === 'string' && event.answer_id.length > 0
          ? event.answer_id
          : `${event.question_id ?? 'answer'}:reply`
      messages.push({
        id: answerId,
        role: 'user',
        text,
        options: [],
      })
    }
  }

  const pendingId = snapshot.session.resumable_state?.next_question_id
  const pairs = pairClarificationMessages(messages)
  const keepQuestionIds = new Set(
    pairs
      .filter((pair) => pair.answer !== null || pair.id === pendingId)
      .map((pair) => pair.id),
  )
  const visible: ClarificationQuestion[] = []
  for (const message of messages) {
    if (message.role === 'ai') {
      if (keepQuestionIds.has(message.id)) visible.push(message)
      continue
    }
    const last = visible.at(-1)
    if (last?.role === 'ai' && keepQuestionIds.has(last.id)) {
      visible.push(message)
    }
  }

  const knownIds = visible
    .filter((message) => message.role === 'ai')
    .map((message) => message.id)
  const pending = pendingClarificationFromSession(snapshot, knownIds)
  if (pending !== null) {
    visible.push({
      id: pending.questionId,
      role: 'ai',
      text: pending.question,
      options: pending.options,
    })
  }

  return visible
}
