import {
  pendingClarificationFromSession,
  clarificationMessagesFromSession,
} from '@/features/configurator/clarifyPairs'

const QUESTION_ID = 'cc57786d-1eda-5bbb-835d-ff838b8f0916'

function snapshot(overrides: {
  status?: string
  nextQuestionId?: string | null
  events?: Array<{
    event?: {
      event_type?: string
      question_id?: string
      prompt?: string
      options?: unknown
    }
  }>
} = {}) {
  return {
    session: {
      status: overrides.status ?? 'waiting',
      resumable_state: {
        next_question_id:
          overrides.nextQuestionId === undefined
            ? QUESTION_ID
            : overrides.nextQuestionId,
      },
    },
    events: overrides.events ?? [
      {
        event: {
          event_type: 'question',
          question_id: QUESTION_ID,
          prompt: 'Which representative metric should we approve?',
          options: ['Signups → FTD conversion', 'All three'],
        },
      },
    ],
  }
}

describe('pendingClarificationFromSession', () => {
  it('returns the unanswered next question when the UI never received it', () => {
    expect(pendingClarificationFromSession(snapshot(), [])).toEqual({
      questionId: QUESTION_ID,
      question: 'Which representative metric should we approve?',
      options: ['Signups → FTD conversion', 'All three'],
    })
  })

  it('returns null when the UI already has that question', () => {
    expect(
      pendingClarificationFromSession(snapshot(), [QUESTION_ID]),
    ).toBeNull()
  })

  it('returns null when the agent is not waiting on a question', () => {
    expect(
      pendingClarificationFromSession(snapshot({ nextQuestionId: null }), []),
    ).toBeNull()
  })

  it('returns null once the session has finalized', () => {
    expect(
      pendingClarificationFromSession(snapshot({ status: 'finalized' }), []),
    ).toBeNull()
  })
})

describe('clarificationMessagesFromSession', () => {
  it('rebuilds answered pairs and appends the pending question', () => {
    const answeredId = 'q-1'
    const pendingId = 'q-8'
    const messages = clarificationMessagesFromSession({
      session: {
        status: 'waiting',
        resumable_state: { next_question_id: pendingId },
      },
      events: [
        {
          event: {
            event_type: 'question',
            question_id: answeredId,
            prompt: 'What does one row mean?',
            options: ['One order'],
          },
        },
        {
          event: {
            event_type: 'answer',
            question_id: answeredId,
            answer_id: 'a-1',
            value: 'One order',
          },
        },
        {
          event: {
            event_type: 'question',
            question_id: pendingId,
            prompt: 'Which representative metric should we approve?',
            options: ['All three'],
          },
        },
      ],
    })

    expect(messages).toEqual([
      {
        id: answeredId,
        role: 'ai',
        text: 'What does one row mean?',
        options: ['One order'],
      },
      {
        id: 'a-1',
        role: 'user',
        text: 'One order',
        options: [],
      },
      {
        id: pendingId,
        role: 'ai',
        text: 'Which representative metric should we approve?',
        options: ['All three'],
      },
    ])
  })

  it('omits unanswered questions that are not the session pending question', () => {
    const skippedId = 'q-skipped'
    const pendingId = 'q-pending'
    const messages = clarificationMessagesFromSession({
      session: {
        status: 'waiting',
        resumable_state: { next_question_id: pendingId },
      },
      events: [
        {
          event: {
            event_type: 'question',
            question_id: skippedId,
            prompt: 'Confirm the grain again?',
            options: ['Yes'],
          },
        },
        {
          event: {
            event_type: 'question',
            question_id: pendingId,
            prompt: 'Retry finalization now?',
            options: ['Retry finalization now', 'Skip finalization and stop'],
          },
        },
      ],
    })

    expect(messages.map((message) => message.id)).toEqual([pendingId])
    expect(messages[0]?.text).toBe('Retry finalization now?')
  })

  it('does not duplicate a pending question that is already in the event log', () => {
    const messages = clarificationMessagesFromSession(
      snapshot({
        events: [
          {
            event: {
              event_type: 'question',
              question_id: QUESTION_ID,
              prompt: 'Which representative metric should we approve?',
              options: ['All three'],
            },
          },
        ],
      }),
    )
    expect(messages).toHaveLength(1)
    expect(messages[0]?.id).toBe(QUESTION_ID)
  })
})
