import { useEffect, useRef, useState } from 'react'
import { ThumbsDown, ThumbsUp } from 'lucide-react'

import { Button } from '@/components/ui/button'
import type { FeedbackRating, FeedbackReasonCode, FeedbackRecord } from './api'
import { getMyFeedback, submitFeedback } from './api'

interface FeedbackRowProps {
  turnId: string
}

interface FeedbackState {
  rating: FeedbackRating | null
  reasonCode: FeedbackReasonCode | null
  comment: string
}

interface FeedbackSnapshot {
  feedback: FeedbackState
  draftReasonCode: FeedbackReasonCode | null
  draftComment: string
  isPopoverOpen: boolean
}

const REASON_OPTIONS: Array<{
  code: FeedbackReasonCode
  label: string
}> = [
  { code: 'wrong_number', label: 'Wrong number' },
  { code: 'wrong_interpretation', label: 'Wrong interpretation' },
  { code: 'bad_visual', label: 'Bad visual' },
  { code: 'other', label: 'Other' },
]

const EMPTY_FEEDBACK: FeedbackState = {
  rating: null,
  reasonCode: null,
  comment: '',
}

export function FeedbackRow({ turnId }: FeedbackRowProps) {
  const [feedback, setFeedback] = useState<FeedbackState>(EMPTY_FEEDBACK)
  const [draftReasonCode, setDraftReasonCode] = useState<FeedbackReasonCode | null>(null)
  const [draftComment, setDraftComment] = useState('')
  const [isPopoverOpen, setIsPopoverOpen] = useState(false)
  const [isSaving, setIsSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const hasLocalChangeRef = useRef(false)

  useEffect(() => {
    let cancelled = false
    hasLocalChangeRef.current = false

    void getMyFeedback(turnId)
      .then((record) => {
        if (cancelled || hasLocalChangeRef.current) {
          return
        }
        const next = toFeedbackState(record)
        setFeedback(next)
        setDraftReasonCode(next.reasonCode)
        setDraftComment(next.comment)
      })
      .catch(() => {
        if (!cancelled && !hasLocalChangeRef.current) {
          setError('Unable to load your feedback.')
        }
      })

    return () => {
      cancelled = true
    }
  }, [turnId])

  function submitPositive() {
    const snapshot = captureSnapshot()
    const optimistic = { rating: 1 as const, reasonCode: null, comment: '' }

    hasLocalChangeRef.current = true

    setError(null)
    setIsSaving(true)
    setFeedback(optimistic)
    setDraftReasonCode(null)
    setDraftComment('')
    setIsPopoverOpen(false)

    void submitFeedback(turnId, { rating: 1 })
      .then((record) => {
        const next = record === null ? optimistic : toFeedbackState(record)
        setFeedback(next)
        setDraftReasonCode(next.reasonCode)
        setDraftComment(next.comment)
      })
      .catch((submitError: unknown) => {
        restoreSnapshot(snapshot)
        setError(submitError instanceof Error ? submitError.message : 'Unable to submit feedback.')
      })
      .finally(() => {
        setIsSaving(false)
      })
  }

  function openNegativePopover() {
    hasLocalChangeRef.current = true
    setError(null)
    setDraftReasonCode(feedback.reasonCode)
    setDraftComment(feedback.comment)
    setIsPopoverOpen(true)
  }

  function closePopover() {
    setIsPopoverOpen(false)
    setError(null)
  }

  function submitNegative() {
    if (draftReasonCode === null) {
      setError('Select a reason before submitting negative feedback.')
      return
    }

    const snapshot = captureSnapshot()
    const optimistic = {
      rating: -1 as const,
      reasonCode: draftReasonCode,
      comment: draftComment.trim(),
    }

    hasLocalChangeRef.current = true
    setError(null)
    setIsSaving(true)
    setFeedback(optimistic)
    setIsPopoverOpen(false)

    void submitFeedback(turnId, {
      rating: -1,
      reasonCode: draftReasonCode,
      comment: draftComment,
    })
      .then((record) => {
        const next = record === null ? optimistic : toFeedbackState(record)
        setFeedback(next)
        setDraftReasonCode(next.reasonCode)
        setDraftComment(next.comment)
      })
      .catch((submitError: unknown) => {
        restoreSnapshot(snapshot)
        setError(submitError instanceof Error ? submitError.message : 'Unable to submit feedback.')
      })
      .finally(() => {
        setIsSaving(false)
      })
  }

  function captureSnapshot(): FeedbackSnapshot {
    return {
      feedback,
      draftReasonCode,
      draftComment,
      isPopoverOpen,
    }
  }

  function restoreSnapshot(snapshot: FeedbackSnapshot) {
    setFeedback(snapshot.feedback)
    setDraftReasonCode(snapshot.draftReasonCode)
    setDraftComment(snapshot.draftComment)
    setIsPopoverOpen(snapshot.isPopoverOpen)
  }

  return (
    <div className="feedback-inspection">
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <Button variant="ghost"
          type="button"
          className="cx-act feedback-inspection-action"
          aria-label="Thumbs up"
          aria-pressed={feedback.rating === 1}
          data-on={feedback.rating === 1 ? '1' : '0'}
          disabled={isSaving}
          onClick={submitPositive}
        >
          <ThumbsUp aria-hidden="true" size={14} />
        </Button>
        <Button variant="ghost"
          type="button"
          className="cx-act feedback-inspection-action"
          aria-label="Thumbs down"
          aria-pressed={feedback.rating === -1 || isPopoverOpen}
          data-on={feedback.rating === -1 || isPopoverOpen ? '1' : '0'}
          disabled={isSaving}
          onClick={openNegativePopover}
        >
          <ThumbsDown aria-hidden="true" size={14} />
        </Button>
      </div>

      {isPopoverOpen && (
        <div className="feedback-inspection-popover">
          <div className="feedback-inspection-heading">What went wrong?</div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
            {REASON_OPTIONS.map((option) => (
              <Button
                key={option.code}
                aria-pressed={draftReasonCode === option.code}
                size="sm"
                type="button"
                variant={draftReasonCode === option.code ? 'secondary' : 'outline'}
                onClick={() => {
                  setDraftReasonCode(option.code)
                  setError(null)
                }}
              >
                {option.label}
              </Button>
            ))}
          </div>
          <label className="feedback-inspection-label">
            <span>Comment</span>
            <textarea
              aria-label="Comment"
              rows={3}
              value={draftComment}
              onChange={(event) => {
                setDraftComment(event.target.value)
              }}
              className="feedback-inspection-comment"
            />
          </label>
          <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
            <Button
              disabled={isSaving}
              size="sm"
              type="button"
              variant="outline"
              onClick={closePopover}
            >
              Cancel
            </Button>
            <Button
              disabled={isSaving}
              size="sm"
              type="button"
              variant="secondary"
              onClick={submitNegative}
            >
              Submit feedback
            </Button>
          </div>
        </div>
      )}

      {error && (
        <p role="alert" className="feedback-inspection-error">
          {error}
        </p>
      )}
    </div>
  )
}

function toFeedbackState(record: FeedbackRecord | null): FeedbackState {
  if (record === null) {
    return EMPTY_FEEDBACK
  }
  return {
    rating: record.rating,
    reasonCode: record.reason_code,
    comment: record.comment ?? '',
  }
}
