/** Pure split/split-preference helpers for the conversation/canvas shell. */

// Share of the space the thread and canvas divide *after* the conversation
// rail, which sits outside the split. 35 was tuned when the rail was still
// inside this column and made the thread read narrower than intended once it
// moved out.
export const DEFAULT_CONVERSATION_WIDTH_PCT = 45
export const MIN_CONVERSATION_WIDTH_PCT = 24
export const MAX_CONVERSATION_WIDTH_PCT = 50

// Lockstep with backend/kept_answers/continuation.py KEEP_CONTINUATION_TEXT
export const KEEP_CONTINUATION_TEXT =
  'The kept answer is now on the canvas. Offer at most one relevant observation or next question. Do not create or apply another artifact unless asked.'

const HIDDEN_USER_TEXTS = new Set([KEEP_CONTINUATION_TEXT])

export function clampConversationWidthPct(value: number): number {
  if (!Number.isFinite(value)) return DEFAULT_CONVERSATION_WIDTH_PCT
  return Math.min(MAX_CONVERSATION_WIDTH_PCT, Math.max(MIN_CONVERSATION_WIDTH_PCT, value))
}

export function splitStorageKey(workspaceId: string, datasetId: string): string {
  return `etchbi.canvas-split.${workspaceId}.${datasetId}`
}

export function readStoredSplitPct(workspaceId: string, datasetId: string): number {
  if (typeof window === 'undefined') return DEFAULT_CONVERSATION_WIDTH_PCT
  try {
    const raw = window.localStorage.getItem(splitStorageKey(workspaceId, datasetId))
    if (raw === null) return DEFAULT_CONVERSATION_WIDTH_PCT
    return clampConversationWidthPct(Number(raw))
  } catch {
    return DEFAULT_CONVERSATION_WIDTH_PCT
  }
}

export function writeStoredSplitPct(workspaceId: string, datasetId: string, pct: number): void {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(
      splitStorageKey(workspaceId, datasetId),
      String(clampConversationWidthPct(pct)),
    )
  } catch {
    // Quota or private-mode storage failures must not block Keep.
  }
}

export function isKeepContinuationText(text: string): boolean {
  return text.trim() === KEEP_CONTINUATION_TEXT
}

/** Sentinels stored as user turns but never shown in the thread. */
export function isHiddenUserText(text: string): boolean {
  return HIDDEN_USER_TEXTS.has(text.trim())
}

/** Nearest visible user question above this assistant turn. */
export function precedingUserQuestion(
  turns: ReadonlyArray<{ type: string; text?: string }>,
  assistantIndex: number,
): string | null {
  for (let i = assistantIndex - 1; i >= 0; i -= 1) {
    const turn = turns[i]
    if (turn?.type === 'user' && turn.text && !isHiddenUserText(turn.text)) {
      return turn.text
    }
  }
  return null
}

/**
 * True when at least one canvas operation this receipt applied has since
 * been undone. Phase 17's rule for the operations timeline is that an
 * undone edit stays visible in its place, legibly marked — never deleted —
 * and the same principle applies to the chat receipt that produced it: the
 * transcript must not go on reading as if a reverted rename/edit is still
 * in effect.
 */
export function isReceiptUndone(
  operationIds: ReadonlyArray<string>,
  undoneOperationIds: ReadonlySet<string>,
): boolean {
  return operationIds.some((id) => undoneOperationIds.has(id))
}

/**
 * Operation ids a `GET .../dashboards/{id}/operations` page reports as
 * already undone. Lets the canvas seed `undoneOperationIds` from server
 * truth on load — not only from the in-memory set an in-session Undo click
 * adds to — so a receipt already reverted before this page loaded (a prior
 * session, another tab) is still marked once its turn is known to carry
 * that operation id.
 */
export function undoneOperationIdsFromPage(
  items: ReadonlyArray<{ id: string; status: string }>,
): string[] {
  return items.filter((item) => item.status === 'undone').map((item) => item.id)
}
