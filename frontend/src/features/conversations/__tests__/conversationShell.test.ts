import {
  KEEP_CONTINUATION_TEXT,
  clampConversationWidthPct,
  DEFAULT_CONVERSATION_WIDTH_PCT,
  isHiddenUserText,
  isKeepContinuationText,
  isReceiptUndone,
  precedingUserQuestion,
  undoneOperationIdsFromPage,
} from '../conversationShell'

describe('conversationShell', () => {
  it('clamps the conversation rail to the persisted split range', () => {
    expect(clampConversationWidthPct(10)).toBe(24)
    expect(clampConversationWidthPct(80)).toBe(50)
    // An in-range value passes through untouched. Asserting it equals the
    // default only held while the default happened to be 35.
    expect(clampConversationWidthPct(35)).toBe(35)
    expect(clampConversationWidthPct(DEFAULT_CONVERSATION_WIDTH_PCT)).toBe(
      DEFAULT_CONVERSATION_WIDTH_PCT,
    )
    expect(clampConversationWidthPct(Number.NaN)).toBe(DEFAULT_CONVERSATION_WIDTH_PCT)
  })

  it('hides the Keep continuation sentinel from the transcript', () => {
    expect(isKeepContinuationText(KEEP_CONTINUATION_TEXT)).toBe(true)
    expect(isKeepContinuationText(`  ${KEEP_CONTINUATION_TEXT}  `)).toBe(true)
    expect(isKeepContinuationText('How many orders?')).toBe(false)
    expect(isHiddenUserText(KEEP_CONTINUATION_TEXT)).toBe(true)
    expect(isHiddenUserText(` ${KEEP_CONTINUATION_TEXT} `)).toBe(true)
    expect(isHiddenUserText('Break that down by region')).toBe(false)
  })

  it('finds the visible user question above an assistant turn', () => {
    const turns = [
      { type: 'user', text: 'What was total revenue last 30 days?' },
      { type: 'assistant', text: 'Here is the number.' },
      { type: 'user', text: KEEP_CONTINUATION_TEXT },
      { type: 'assistant', text: 'Want a trend next?' },
    ]
    expect(precedingUserQuestion(turns, 1)).toBe('What was total revenue last 30 days?')
    expect(precedingUserQuestion(turns, 3)).toBe('What was total revenue last 30 days?')
    expect(precedingUserQuestion(turns, 0)).toBeNull()
  })

  it('marks a receipt undone only when one of its own operations was reverted', () => {
    expect(isReceiptUndone(['op-1'], new Set(['op-1']))).toBe(true)
    expect(isReceiptUndone(['op-1', 'op-2'], new Set(['op-2']))).toBe(true)
    expect(isReceiptUndone(['op-1'], new Set(['op-2']))).toBe(false)
    // A turn that never applied a canvas operation (a plain question) has
    // nothing that could have been undone.
    expect(isReceiptUndone([], new Set(['op-1']))).toBe(false)
    // No operations have been reverted yet.
    expect(isReceiptUndone(['op-1'], new Set())).toBe(false)
  })

  it('reads the undone operation ids off a dashboard operations page', () => {
    expect(
      undoneOperationIdsFromPage([
        { id: 'op-1', status: 'applied' },
        { id: 'op-2', status: 'undone' },
        { id: 'op-3', status: 'failed' },
        { id: 'op-4', status: 'undone' },
      ]),
    ).toEqual(['op-2', 'op-4'])
    expect(undoneOperationIdsFromPage([])).toEqual([])
    expect(undoneOperationIdsFromPage([{ id: 'op-1', status: 'applied' }])).toEqual([])
  })
})
