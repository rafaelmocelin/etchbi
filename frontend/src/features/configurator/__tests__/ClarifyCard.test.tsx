import { fireEvent, render, screen, within } from '@testing-library/react'
import { useState } from 'react'
import { ClarifyCard } from '@/features/configurator/components/ClarifyCard'
import type { ClarifyPair } from '@/features/configurator/clarifyPairs'

function pair(overrides: Partial<ClarifyPair> = {}): ClarifyPair {
  return {
    id: 'question-1',
    index: 1,
    question: 'What does one row represent?',
    options: ['One order', 'One line item'],
    answer: null,
    ...overrides,
  }
}

function renderCard({
  pairs = [pair()],
  draftAnswer = '',
  isSubmitting = false,
  clarificationIdle = false,
}: {
  pairs?: ClarifyPair[]
  draftAnswer?: string
  isSubmitting?: boolean
  clarificationIdle?: boolean
} = {}) {
  const onChangeDraft = vi.fn()
  const onSend = vi.fn()
  const onFinalize = vi.fn()
  function Harness() {
    const [draft, setDraft] = useState(draftAnswer)
    return (
      <ClarifyCard
        pairs={pairs}
        clarificationIdle={clarificationIdle}
        draftAnswer={draft}
        onChangeDraft={(value) => {
          onChangeDraft(value)
          setDraft(value)
        }}
        onSend={onSend}
        canSend={isSubmitting ? false : draft.trim().length > 0}
        isSubmitting={isSubmitting}
        isFinalizing={false}
        onFinalize={onFinalize}
      />
    )
  }
  const view = render(<Harness />)
  return { onChangeDraft, onSend, onFinalize, ...view }
}

describe('ClarifyCard', () => {
  it('focuses the next question after Continue without stealing focus on independent updates', () => {
    const props = {
      pairs: [pair()],
      clarificationIdle: false,
      draftAnswer: 'One order',
      onChangeDraft: vi.fn(),
      onSend: vi.fn(),
      canSend: true,
      isSubmitting: false,
      isFinalizing: false,
      onFinalize: vi.fn(),
    }
    const view = render(<ClarifyCard {...props} />)
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    const history = pair({ answer: 'One order' })
    view.rerender(<ClarifyCard {...props} pairs={[history]} clarificationIdle />)
    const next = pair({ id: 'question-2', index: 2, question: 'Which date should reports use?' })
    view.rerender(<ClarifyCard {...props} pairs={[history, next]} />)
    expect(screen.getByText(next.question).closest('p')).toHaveFocus()

    const finish = screen.getByRole('button', { name: 'Finish now' })
    finish.focus()
    view.rerender(<ClarifyCard {...props} pairs={[
      history,
      { ...next, answer: 'Reporting date' },
      pair({ id: 'question-3', index: 3, question: 'Should cancelled orders count?' }),
    ]} />)
    expect(finish).toHaveFocus()
  })

  it('selects a suggested answer as a draft without submitting it', () => {
    const { onChangeDraft, onSend } = renderCard()

    fireEvent.click(screen.getByRole('radio', { name: 'One order' }))

    expect(onChangeDraft).toHaveBeenCalledWith('One order')
    expect(onSend).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Continue' })).toBeEnabled()
  })

  it('submits a selected or custom answer only on Continue', () => {
    const selected = renderCard({ draftAnswer: 'One line item' })

    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    expect(selected.onSend).toHaveBeenCalledTimes(1)

    selected.unmount()
    const custom = renderCard({ draftAnswer: 'Each row is one shipment' })
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    expect(custom.onSend).toHaveBeenCalledTimes(1)
  })

  it('clears the suggested selection when the answer text is edited', () => {
    const { onChangeDraft } = renderCard({ draftAnswer: 'One order' })
    const order = screen.getByRole('radio', { name: 'One order' })
    const lineItem = screen.getByRole('radio', { name: 'One line item' })

    expect(order).toBeChecked()
    fireEvent.change(screen.getByLabelText('Answer in your own words'), {
      target: { value: 'One order, but split across shipments' },
    })

    expect(onChangeDraft).toHaveBeenCalledWith('One order, but split across shipments')
    expect(order).not.toBeChecked()
    expect(lineItem).not.toBeChecked()
  })

  it('keeps previous answers in a collapsed disclosure and the active question outside it', () => {
    const history = pair({ id: 'question-1', answer: 'One order' })
    const active = pair({
      id: 'question-2',
      index: 2,
      question: 'Which date should reports use?',
    })
    renderCard({ pairs: [history, active] })

    const disclosure = screen.getByText('Previous answers · 1').closest('details')
    expect(disclosure).not.toBeNull()
    expect(disclosure).not.toHaveAttribute('open')
    expect(disclosure).not.toContainElement(screen.getByText('Which date should reports use?'))
    expect(screen.getByText('Question 2')).toBeInTheDocument()

    fireEvent.click(screen.getByText('Previous answers · 1'))
    expect(disclosure).toHaveAttribute('open')
    expect(within(disclosure as HTMLElement).getByText('What does one row represent?')).toBeInTheDocument()
    expect(within(disclosure as HTMLElement).getByText('One order')).toBeInTheDocument()
  })

  it('shows an ordinal for a newly discovered question without a denominator', () => {
    renderCard({
      pairs: [
        pair({ answer: 'One order' }),
        pair({ id: 'question-2', index: 2, question: 'Should cancelled orders count?' }),
      ],
    })

    expect(screen.getByText('Question 2')).toBeInTheDocument()
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
    expect(screen.queryByText(/\bof\s+\d+\b|\d+\s*\/\s*\d+/i)).not.toBeInTheDocument()
  })

  it('keeps Continue disabled while empty or submitting and supports legacy questions without options', () => {
    const { onFinalize } = renderCard({ pairs: [pair({ options: [] })], isSubmitting: true })

    expect(screen.queryByRole('radio')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Answer in your own words')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Continuing…' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Finish now' })).toBeEnabled()

    fireEvent.click(screen.getByRole('button', { name: 'Finish now' }))
    expect(onFinalize).toHaveBeenCalledTimes(1)
  })
})
