import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { FeedbackRow } from '@/features/feedback/FeedbackRow'
import * as feedbackApi from '@/features/feedback/api'

vi.mock('@/features/feedback/api', () => ({
  getMyFeedback: vi.fn(),
  submitFeedback: vi.fn(),
}))

describe('FeedbackRow', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(feedbackApi.getMyFeedback).mockResolvedValue(null)
  })

  it('opens the negative feedback form and requires a reason before submit', async () => {
    render(<FeedbackRow turnId="turn-1" />)

    await waitFor(() => {
      expect(feedbackApi.getMyFeedback).toHaveBeenCalledWith('turn-1')
    })

    await userEvent.click(screen.getByRole('button', { name: /thumbs down/i }))

    expect(screen.getByRole('button', { name: /wrong number/i })).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: /comment/i })).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /submit feedback/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Select a reason before submitting negative feedback.',
    )
    expect(feedbackApi.submitFeedback).not.toHaveBeenCalled()
  })

  it('reverts optimistic thumbs-up state when submit fails', async () => {
    let rejectSubmit!: (reason?: unknown) => void
    vi.mocked(feedbackApi.submitFeedback).mockImplementation(
      () =>
        new Promise((_, reject) => {
          rejectSubmit = reject
        }),
    )

    render(<FeedbackRow turnId="turn-1" />)

    await waitFor(() => {
      expect(feedbackApi.getMyFeedback).toHaveBeenCalledWith('turn-1')
    })

    const upButton = screen.getByRole('button', { name: /thumbs up/i })
    await userEvent.click(upButton)

    expect(feedbackApi.submitFeedback).toHaveBeenCalledWith('turn-1', { rating: 1 })
    expect(upButton).toHaveAttribute('aria-pressed', 'true')

    rejectSubmit(new Error('Network error'))

    expect(await screen.findByRole('alert')).toHaveTextContent('Network error')
    expect(upButton).toHaveAttribute('aria-pressed', 'false')
  })

  it('ignores stale initial loads after local optimistic feedback', async () => {
    let resolveLoad!: (value: null) => void
    vi.mocked(feedbackApi.getMyFeedback).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveLoad = resolve
        }),
    )
    vi.mocked(feedbackApi.submitFeedback).mockResolvedValue({
      rating: 1,
      reason_code: null,
      comment: null,
    })

    render(<FeedbackRow turnId="turn-1" />)

    await waitFor(() => {
      expect(feedbackApi.getMyFeedback).toHaveBeenCalledWith('turn-1')
    })

    const upButton = screen.getByRole('button', { name: /thumbs up/i })
    await userEvent.click(upButton)

    await waitFor(() => {
      expect(upButton).toHaveAttribute('aria-pressed', 'true')
    })

    await act(async () => {
      resolveLoad(null)
    })

    expect(upButton).toHaveAttribute('aria-pressed', 'true')
  })

  it('submits negative feedback with reason and comment', async () => {
    vi.mocked(feedbackApi.submitFeedback).mockResolvedValue({
      rating: -1,
      reason_code: 'wrong_number',
      comment: 'Dashboard shows a different figure.',
    })

    render(<FeedbackRow turnId="turn-1" />)

    await waitFor(() => {
      expect(feedbackApi.getMyFeedback).toHaveBeenCalledWith('turn-1')
    })

    // Open negative popover
    await userEvent.click(screen.getByRole('button', { name: /thumbs down/i }))

    // Select a reason
    await userEvent.click(screen.getByRole('button', { name: /wrong number/i }))

    // Fill in a comment
    await userEvent.type(screen.getByRole('textbox', { name: /comment/i }), 'Dashboard shows a different figure.')

    // Submit
    await userEvent.click(screen.getByRole('button', { name: /submit feedback/i }))

    expect(feedbackApi.submitFeedback).toHaveBeenCalledWith('turn-1', {
      rating: -1,
      reasonCode: 'wrong_number',
      comment: 'Dashboard shows a different figure.',
    })

    // After successful submit, popover closes and thumbs-down stays pressed
    const downButton = screen.getByRole('button', { name: /thumbs down/i })
    await waitFor(() => {
      expect(downButton).toHaveAttribute('aria-pressed', 'true')
    })
    expect(screen.queryByRole('button', { name: /wrong number/i })).not.toBeInTheDocument()
  })

  it('closes the reason popover when Cancel is clicked', async () => {
    render(<FeedbackRow turnId="turn-1" />)

    await waitFor(() => {
      expect(feedbackApi.getMyFeedback).toHaveBeenCalledWith('turn-1')
    })

    // Open negative popover
    await userEvent.click(screen.getByRole('button', { name: /thumbs down/i }))
    expect(screen.getByRole('button', { name: /wrong number/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /cancel/i })).toBeInTheDocument()

    // Cancel closes it without submitting
    await userEvent.click(screen.getByRole('button', { name: /cancel/i }))
    expect(screen.queryByRole('button', { name: /wrong number/i })).not.toBeInTheDocument()
    expect(feedbackApi.submitFeedback).not.toHaveBeenCalled()

    // Thumbs-down no longer pressed after cancel
    const downButton = screen.getByRole('button', { name: /thumbs down/i })
    expect(downButton).toHaveAttribute('aria-pressed', 'false')
  })
})
