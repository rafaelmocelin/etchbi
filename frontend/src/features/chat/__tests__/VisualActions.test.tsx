import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { MessageRenderer } from '@/features/chat/components/MessageRenderer'
import { VisualActions } from '@/features/chat/components/VisualActions'
import { keepTurn } from '@/features/conversations/api'
import type { AnswerVisual } from '@/lib/answerParts'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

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

const keepTurnMock = vi.mocked(keepTurn)

const number = (label: string) => ({
  widget: 'single_number',
  version: 1,
  eyebrow: 'Revenue',
  label,
  value: '$12.4k',
})

const ANSWER: AnswerVisual = {
  id: 'answer',
  spec: number('Answer visual'),
  title: 'Revenue',
  keep: { eligible: true, reason: null },
}
const REGIONS: AnswerVisual = {
  id: 'regions',
  spec: number('Regions'),
  title: 'Revenue by region',
  keep: { eligible: true, reason: null },
}
const EMPTY: AnswerVisual = {
  id: 'returns',
  spec: number('Returns'),
  title: 'Returns',
  keep: { eligible: false, reason: 'This answer returned no rows.' },
}

const PROSE =
  '[[visual:answer]]\n\nBy region.\n\n[[visual:regions]]\n\nReturns.\n\n[[visual:returns]]'

beforeEach(() => {
  keepTurnMock.mockReset()
})

describe('VisualActions', () => {
  it('keeps the visual by its id and then says Kept', async () => {
    keepTurnMock.mockResolvedValue({ pin_id: 'pin-1', title: 'Revenue by region' } as never)
    const user = userEvent.setup()
    render(<VisualActions conversationId="c1" turnId="t1" visual={REGIONS} canKeep />)

    await user.click(screen.getByRole('button', { name: 'Actions for Revenue by region' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Keep this visual' }))

    expect(keepTurnMock).toHaveBeenCalledWith('c1', 't1', { scope: 'visual', visualId: 'regions' })
    await user.click(screen.getByRole('button', { name: 'Actions for Revenue by region' }))
    expect(await screen.findByRole('menuitem', { name: 'Kept' })).toHaveAttribute('data-disabled')
  })

  it('disables Keep and says why when the visual cannot be kept', async () => {
    const user = userEvent.setup()
    const onAdd = vi.fn()
    render(
      <VisualActions
        conversationId="c1"
        turnId="t1"
        visual={EMPTY}
        canKeep
        onAddToReport={onAdd}
      />,
    )

    await user.click(screen.getByRole('button', { name: 'Actions for Returns' }))
    const keepItem = await screen.findByRole('menuitem', { name: /Keep/ })
    expect(keepItem).toHaveAttribute('data-disabled')
    expect(keepItem).toHaveTextContent('This answer returned no rows.')
    expect(screen.getByRole('menuitem', { name: 'Add this visual to report' })).toHaveAttribute(
      'data-disabled',
    )
    expect(keepTurnMock).not.toHaveBeenCalled()
    expect(onAdd).not.toHaveBeenCalled()
  })

  it('sends the turn and the visual to Add to report', async () => {
    const user = userEvent.setup()
    const onAdd = vi.fn()
    render(
      <VisualActions
        conversationId="c1"
        turnId="t1"
        visual={REGIONS}
        canKeep
        onAddToReport={onAdd}
      />,
    )

    await user.click(screen.getByRole('button', { name: 'Actions for Revenue by region' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Add this visual to report' }))

    expect(onAdd).toHaveBeenCalledWith({ turn_id: 't1', scope: 'visual', visual_id: 'regions' })
  })

  it('disables Add to report while a turn streams', async () => {
    const user = userEvent.setup()
    render(
      <VisualActions
        conversationId="c1"
        turnId="t1"
        visual={REGIONS}
        canKeep
        onAddToReport={vi.fn()}
        addToReportDisabled
      />,
    )

    await user.click(screen.getByRole('button', { name: 'Actions for Revenue by region' }))
    expect(
      await screen.findByRole('menuitem', { name: 'Add this visual to report' }),
    ).toHaveAttribute('data-disabled')
  })

  it('shows why a Keep was refused', async () => {
    keepTurnMock.mockRejectedValue(new Error('That chart is no longer in this answer.'))
    const user = userEvent.setup()
    render(<VisualActions conversationId="c1" turnId="t1" visual={REGIONS} canKeep />)

    await user.click(screen.getByRole('button', { name: 'Actions for Revenue by region' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Keep this visual' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'That chart is no longer in this answer.',
    )
  })

  it('opens from the keyboard and moves between items with the arrows', async () => {
    const user = userEvent.setup()
    render(
      <VisualActions
        conversationId="c1"
        turnId="t1"
        visual={REGIONS}
        canKeep
        onAddToReport={vi.fn()}
      />,
    )

    await user.tab()
    const trigger = screen.getByRole('button', { name: 'Actions for Revenue by region' })
    expect(trigger).toHaveFocus()
    await user.keyboard('{Enter}')
    const keep = await screen.findByRole('menuitem', { name: 'Keep this visual' })
    await waitFor(() => expect(keep).toHaveFocus())
    await user.keyboard('{ArrowDown}')
    expect(screen.getByRole('menuitem', { name: 'Add this visual to report' })).toHaveFocus()
  })

  it('renders nothing until Keep has decided for the visual', () => {
    const { container } = render(
      <VisualActions
        conversationId="c1"
        turnId="t1"
        visual={{ ...REGIONS, keep: undefined }}
        canKeep
      />,
    )
    expect(container).toBeEmptyDOMElement()
  })
})

describe('the card draws the menu on every placed visual', () => {
  it('draws actions for the answer and supporting visuals', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose={PROSE}
        state="complete"
        conversationId="c1"
        turnId="t1"
        canPin
        keepEligible
        visuals={[ANSWER, REGIONS, EMPTY]}
        onAddToReport={vi.fn()}
      />,
    )

    expect(screen.getByRole('button', { name: 'Actions for Revenue' })).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Actions for Revenue by region' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Actions for Returns' })).toBeInTheDocument()
    expect(screen.getAllByTestId('visual-actions')).toHaveLength(3)
    expect(screen.getByRole('button', { name: 'Keep answer · 3 visuals' })).toBeDisabled()
  })

  it('keeps the answer visual second when markdown places it after another chart', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose={'[[visual:regions]]\n\n[[visual:answer]]'}
        state="complete"
        conversationId="c1"
        turnId="t1"
        canPin
        visuals={[ANSWER, REGIONS]}
      />,
    )

    const ids = screen
      .getAllByTestId('answer-visual')
      .map((node) => node.getAttribute('data-visual-id'))
    expect(ids).toEqual(['regions', 'answer'])
    expect(
      screen.getByRole('button', { name: 'Actions for Revenue by region' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Actions for Revenue' })).toBeInTheDocument()
  })

  it('keeps all placed visuals with answer scope, in markdown order, and labels the group', async () => {
    keepTurnMock.mockResolvedValue({
      kind: 'answer', kept_answer_id: 'group-1', title: 'Revenue', visual_count: 2, items: [],
    })
    const onAdd = vi.fn()
    const user = userEvent.setup()
    render(
      <MemoryRouter initialEntries={['/datasets/ds-1/chat/c1']}>
        <Routes>
          <Route
            path="/datasets/:datasetId/chat/:conversationId"
            element={
              <MessageRenderer
                who="assistant"
                prose={'[[visual:regions]]\n\n[[visual:answer]]'}
                state="complete"
                conversationId="c1"
                turnId="t1"
                canPin
                keepEligible
                visuals={[ANSWER, REGIONS]}
                onAddToReport={onAdd}
              />
            }
          />
        </Routes>
      </MemoryRouter>,
    )

    await user.click(screen.getByRole('button', { name: 'Keep answer · 2 visuals' }))
    expect(keepTurnMock).toHaveBeenCalledWith('c1', 't1', { scope: 'answer' })
    expect(await screen.findByRole('status')).toHaveTextContent('Answer kept · 2 visuals')
    expect(screen.getByRole('link', { name: 'Kept Answers' })).toHaveAttribute(
      'href', '/datasets/ds-1/kept-answers?answer=group-1',
    )
    await user.click(screen.getByRole('button', { name: 'Add all answer visuals to the report' }))
    expect(onAdd).toHaveBeenCalledWith({ turn_id: 't1', scope: 'answer' })
  })

  it('uses both/all labels and refuses partial complete actions for missing or ineligible members', async () => {
    keepTurnMock.mockResolvedValue({ pin_id: 'pin-regions', title: 'Revenue by region' } as never)
    const user = userEvent.setup()
    const onAdd = vi.fn()
    render(
      <MessageRenderer
        who="assistant"
        prose={'[[visual:regions]]\n\n[[visual:missing]]'}
        state="complete"
        conversationId="c1"
        turnId="t1"
        canPin
        keepEligible
        visuals={[REGIONS]}
        onAddToReport={onAdd}
      />,
    )
    expect(screen.getByRole('button', { name: 'Keep answer · 1 visuals' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Keep answer · 1 visuals' })).toHaveAttribute(
      'title', expect.stringContaining('missing visual in this answer is unavailable'),
    )
    expect(screen.getByRole('button', { name: 'Add all answer visuals to the report' })).toBeDisabled()

    await user.click(screen.getByRole('button', { name: 'Actions for Revenue by region' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Keep this visual' }))
    expect(keepTurnMock).toHaveBeenCalledWith('c1', 't1', { scope: 'visual', visualId: 'regions' })
    expect(onAdd).not.toHaveBeenCalled()
  })

  it('blocks the complete Keep for one ineligible member while keeping eligible visual menus active', async () => {
    keepTurnMock.mockResolvedValue({ pin_id: 'pin-regions', title: 'Revenue by region' } as never)
    const user = userEvent.setup()
    render(
      <MessageRenderer
        who="assistant"
        prose={PROSE}
        state="complete"
        conversationId="c1"
        turnId="t1"
        canPin
        keepEligible
        visuals={[ANSWER, REGIONS, EMPTY]}
      />,
    )
    expect(screen.getByRole('button', { name: 'Keep answer · 3 visuals' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Actions for Revenue by region' }))
    expect(await screen.findByRole('menuitem', { name: 'Keep this visual' })).toBeEnabled()
    await user.click(screen.getByRole('menuitem', { name: 'Keep this visual' }))
    expect(keepTurnMock).toHaveBeenCalledWith('c1', 't1', { scope: 'visual', visualId: 'regions' })
  })

  it('restores whole-answer and independent visual states separately', async () => {
    render(
      <MessageRenderer
        who="assistant"
        prose={'[[visual:answer]]\n\n[[visual:regions]]'}
        state="complete"
        conversationId="c1"
        turnId="t1"
        canPin
        keepEligible
        keptVisualIds={['answer']}
        visuals={[ANSWER, REGIONS]}
      />,
    )
    expect(screen.getByRole('button', { name: 'Keep answer · 2 visuals' })).toBeEnabled()
    await userEvent.click(screen.getByRole('button', { name: 'Actions for Revenue' }))
    expect(await screen.findByRole('menuitem', { name: 'Kept' })).toHaveAttribute('data-disabled')
  })

  it('draws no menu while the turn is still streaming', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose={PROSE}
        state="streaming"
        conversationId="c1"
        turnId="t1"
        canPin
        visuals={[ANSWER, { ...REGIONS, keep: undefined }]}
      />,
    )

    expect(screen.queryByTestId('visual-actions')).not.toBeInTheDocument()
  })

  it('draws no menu on a legacy answer', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose="Revenue improved."
        state="complete"
        conversationId="c1"
        turnId="t1"
        canPin
        keepEligible
        widgets={[number('Legacy widget')]}
      />,
    )

    expect(screen.queryByTestId('visual-actions')).not.toBeInTheDocument()
  })
})
