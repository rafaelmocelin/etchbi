import { authFetch } from '@/lib/auth'

export type FeedbackRating = 1 | -1
export type FeedbackReasonCode =
  | 'wrong_number'
  | 'wrong_interpretation'
  | 'bad_visual'
  | 'other'

export interface FeedbackRecord {
  rating: FeedbackRating
  reason_code: FeedbackReasonCode | null
  comment: string | null
}

interface TurnFeedbackResponse {
  turn_id: string
  aggregate: {
    positive: number
    negative: number
  }
  mine: FeedbackRecord | null
}

export interface SubmitFeedbackInput {
  rating: FeedbackRating
  reasonCode?: FeedbackReasonCode | null
  comment?: string | null
}

class FeedbackApiError extends Error {
  code: string

  constructor(code: string, message: string) {
    super(message)
    this.name = 'FeedbackApiError'
    this.code = code
  }
}

export async function getMyFeedback(
  turnId: string,
): Promise<FeedbackRecord | null> {
  const response = await authFetch(feedbackPath(turnId))
  return (await readJson<TurnFeedbackResponse>(response)).mine
}

export async function submitFeedback(
  turnId: string,
  input: SubmitFeedbackInput,
): Promise<FeedbackRecord | null> {
  const response = await authFetch(feedbackPath(turnId), {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({
      rating: input.rating,
      reason_code: input.reasonCode ?? null,
      comment: normalizeComment(input.comment),
    }),
  })
  return (await readJson<TurnFeedbackResponse>(response)).mine
}

function feedbackPath(turnId: string): string {
  return `/api/turns/${turnId}/feedback`
}

function normalizeComment(value: string | null | undefined): string | null {
  const trimmed = value?.trim() ?? ''
  return trimmed.length > 0 ? trimmed : null
}

async function readJson<T>(response: Response): Promise<T> {
  const text = await response.text()
  const body = text ? (JSON.parse(text) as unknown) : null
  if (!response.ok) {
    const message =
      typeof body === 'object' && body !== null && 'detail' in body && typeof body.detail === 'string'
        ? body.detail
        : `Request failed with status ${response.status}`
    const code =
      typeof body === 'object' && body !== null && 'code' in body && typeof body.code === 'string'
        ? body.code
        : 'FEEDBACK_API_ERROR'
    throw new FeedbackApiError(code, message)
  }
  return body as T
}
