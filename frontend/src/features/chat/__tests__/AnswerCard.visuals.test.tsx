import { fireEvent, render, screen, waitFor } from '@testing-library/react'

import { AnswerCard } from '@/features/chat/components/AnswerCard'
import { MessageRenderer } from '@/features/chat/components/MessageRenderer'
import type { AnswerVisual } from '@/lib/answerParts'

vi.mock('@/features/conversations/api', () => ({
  keepTurn: vi.fn(),
  getAppliedContext: vi.fn().mockResolvedValue({
    conversation_id: 'conv-1',
    dataset_id: 'ds-1',
    selected: [],
    omitted_entry_ids: [],
    clarification: null,
  }),
  correctMemoryEntry: vi.fn(),
  forgetMemoryEntry: vi.fn(),
}))

const number = (label: string) => ({
  widget: 'single_number',
  version: 1,
  eyebrow: 'Revenue',
  label,
  value: '$12.4k',
})

const ANSWER: AnswerVisual = { id: 'answer', spec: number('Answer visual'), queryId: 'q1' }
const TREND: AnswerVisual = { id: 'by-day', spec: number('Supporting visual') }
const LOOSE: AnswerVisual = { id: 'loose', spec: number('Unplaced visual') }

const PROSE = [
  'First finding.',
  '',
  '[[visual:answer]]',
  '',
  'Second paragraph.',
  '',
  '[[visual:by-day]]',
  '',
  'Closing paragraph.',
].join('\n')

function before(first: HTMLElement, second: HTMLElement): boolean {
  return Boolean(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING)
}

describe('AnswerCard with placed visuals', () => {
  it('draws each visual where the text places it, and an unplaced one after the text', () => {
    render(<AnswerCard prose={PROSE} visuals={[LOOSE, TREND, ANSWER]} />)

    const first = screen.getByText('First finding.')
    const answer = screen.getByText('Answer visual')
    const second = screen.getByText('Second paragraph.')
    const supporting = screen.getByText('Supporting visual')
    const closing = screen.getByText('Closing paragraph.')
    const unplaced = screen.getByText('Unplaced visual')

    expect(before(first, answer)).toBe(true)
    expect(before(answer, second)).toBe(true)
    expect(before(second, supporting)).toBe(true)
    expect(before(supporting, closing)).toBe(true)
    expect(before(closing, unplaced)).toBe(true)
    expect(
      screen.getAllByTestId('answer-visual').map((node) => node.getAttribute('data-visual-id')),
    ).toEqual(['answer', 'by-day', 'loose'])
  })

  it('draws nothing for a placement whose visual has not arrived', () => {
    render(<AnswerCard prose={PROSE} visuals={[ANSWER]} />)

    expect(screen.getAllByTestId('answer-visual')).toHaveLength(1)
    expect(screen.getByText('Closing paragraph.')).toBeInTheDocument()
    expect(screen.queryByText(/\[\[visual:/)).not.toBeInTheDocument()
  })

  it('draws a placed visual once even if its marker repeats', () => {
    render(<AnswerCard prose={'A.\n\n[[visual:answer]]\n\nB.\n\n[[visual:answer]]'} visuals={[ANSWER]} />)

    expect(screen.getAllByTestId('answer-visual')).toHaveLength(1)
  })

  it('accepts a hyphenated visual id', () => {
    render(<AnswerCard prose={'[[visual:by-day]]'} visuals={[TREND]} />)

    expect(screen.getByText('Supporting visual')).toBeInTheDocument()
  })

  it('draws a legacy answer (no visuals) as its text, then its one widget', () => {
    render(<AnswerCard prose="Revenue improved." widgets={[number('Legacy widget')]} />)

    expect(
      before(screen.getByText('Revenue improved.'), screen.getByText('Legacy widget')),
    ).toBe(true)
    expect(screen.queryByTestId('answer-visual')).not.toBeInTheDocument()
  })
})

describe('MessageRenderer copy with placed visuals', () => {
  it('copies the text without the visual markers', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    })

    render(
      <MessageRenderer
        who="assistant"
        prose={PROSE}
        state="complete"
        visuals={[ANSWER, TREND]}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: /copy/i }))

    await waitFor(() => expect(writeText).toHaveBeenCalled())
    expect(writeText).toHaveBeenCalledWith(
      'First finding.\n\nSecond paragraph.\n\nClosing paragraph.',
    )
  })

  it('shows the answer surface when only visuals arrived', () => {
    render(<MessageRenderer who="assistant" state="complete" visuals={[ANSWER]} />)

    expect(screen.getByTestId('answer-card')).toBeInTheDocument()
  })
})
