/** The id of the visual that is the answer itself (its actions are the card footer's). */
export const ANSWER_VISUAL_ID = 'answer'

/** A visual an answer places in its text: the spec EtchBI drew from its own query. */
export interface AnswerVisual {
  id: string
  spec: Record<string, unknown>
  title?: string | null
  /** The `query_id` of the run behind it; its rows come from that query's result. */
  queryId?: string | null
  /** Whether this visual can be kept, from the turn's `visual_keep`; absent until the turn is done. */
  keep?: VisualKeep
}

/** Keep's decision for one visual: a plain-words reason when it cannot be kept. */
export interface VisualKeep {
  eligible: boolean
  reason: string | null
}

/** The payload the proof capture injects: an answer and its EtchBI-drawn visuals. */
export interface ProofAnswerPayload {
  markdown: string
  visuals: {
    id: string
    title: string | null
    spec: unknown
    rows: Record<string, unknown>[]
    error: string | null
  }[]
}

export type AnswerPart = { kind: 'md'; value: string } | { kind: 'visual'; value: string }

/** `[[visual:<id>]]` alone on its line (mirrors `backend/widgets/placements.py`). */
const PLACEMENT = /^[ \t]*\[\[visual:([^\]\s]+)\]\][ \t]*$/gm

/** The markdown as text and visual parts, in order (mirrors `split_placements` in the backend). */
export function splitPlacements(markdown: string): AnswerPart[] {
  const parts: AnswerPart[] = []
  let cursor = 0
  for (const match of markdown.matchAll(PLACEMENT)) {
    const text = markdown.slice(cursor, match.index).trim()
    if (text) parts.push({ kind: 'md', value: text })
    parts.push({ kind: 'visual', value: match[1] })
    cursor = (match.index ?? 0) + match[0].length
  }
  const tail = markdown.slice(cursor).trim()
  if (tail) parts.push({ kind: 'md', value: tail })
  return parts
}

/**
 * Visuals referenced by markdown, in placement order. Repeated markers draw a visual once;
 * markers for visuals that have not arrived are ignored. Unplaced visuals are excluded.
 */
export function orderedPlacedVisuals(markdown: string, visuals: AnswerVisual[]): AnswerVisual[] {
  const byId = new Map(visuals.map((visual) => [visual.id, visual]))
  const selected = new Set<string>()

  return splitPlacements(markdown).flatMap((part) => {
    if (part.kind !== 'visual' || selected.has(part.value)) return []
    const visual = byId.get(part.value)
    if (!visual) return []
    selected.add(part.value)
    return [visual]
  })
}

export interface CompleteAnswerEligibility {
  /** True when the prose contains more than one placement marker, even if a member is missing. */
  isMultiVisual: boolean
  visuals: AnswerVisual[]
  eligible: boolean
  reason: string | null
}

/**
 * Strict completed-action selection. Rendering intentionally tolerates markers for
 * visuals that have not arrived and repeated markers; saving the complete answer
 * must not turn those cases into a partial group.
 */
export function completeAnswerEligibility(
  markdown: string,
  visuals: AnswerVisual[],
): CompleteAnswerEligibility {
  const parts = splitPlacements(markdown)
  const references = parts.flatMap((part) => part.kind === 'visual' ? [part.value] : [])
  const placed = orderedPlacedVisuals(markdown, visuals)
  const missing = references.find((id) => !visuals.some((visual) => visual.id === id))
  const repeated = references.find((id, index) => references.indexOf(id) !== index)
  let reason: string | null = null

  if (missing) reason = `The ${missing} visual in this answer is unavailable. Refresh the conversation before saving the complete answer.`
  else if (repeated) reason = `The ${repeated} visual is placed more than once. Refresh the conversation before saving the complete answer.`
  else if (references.length === 0) reason = 'This answer has no placed visuals to save.'
  else if (placed.some((visual) => !visual.keep)) reason = 'Keep eligibility is unavailable for one or more visuals. Refresh the conversation before saving the complete answer.'
  else {
    const ineligible = placed.find((visual) => visual.keep?.eligible === false)
    if (ineligible) reason = ineligible.keep?.reason || 'One or more visuals cannot be kept.'
  }

  return {
    isMultiVisual: references.length > 1 || placed.length > 1,
    visuals: placed,
    eligible: reason === null && placed.length > 0,
    reason,
  }
}

/** The markdown without its marker lines, blank runs collapsed and trimmed. */
export function stripPlacements(markdown: string): string {
  return markdown
    .replace(PLACEMENT, '')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}
