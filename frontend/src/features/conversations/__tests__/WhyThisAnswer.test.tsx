import { readFileSync } from 'node:fs'
import path from 'node:path'

import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { WhyThisAnswer } from '../WhyThisAnswer'
import * as conversationApi from '../api'

vi.mock('../api', () => ({
  getAppliedContext: vi.fn(),
  correctMemoryEntry: vi.fn(),
  forgetMemoryEntry: vi.fn(),
}))

const entry = {
  entry_id: 'mem-1',
  key: 'exclude-partners',
  category: 'preference',
  content: 'Exclude partner rows from every view.',
  trust_level: 'confirmed',
  source_kind: 'user_explicit',
  active: true,
  superseded_by: null,
}

describe('WhyThisAnswer', () => {
  it('keeps Applied Context Correct and Forget visible without hover', () => {
    const css = readFileSync(
      path.join(process.cwd(), 'src/styles/chat-prose.css'),
      'utf8',
    )
    const rule = css.match(/\.cv-why-edit \.chat-why-action \{[\s\S]*?\}/)
    expect(rule?.[0]).toContain('opacity: 1')
    expect(rule?.[0]).not.toContain('opacity: 0')
  })

  it('renders Correct and Forget as ordinary buttons', async () => {
    vi.mocked(conversationApi.getAppliedContext).mockResolvedValue({
      conversation_id: 'conv-1',
      dataset_id: 'ds-1',
      selected: [entry],
      omitted_entry_ids: [],
      clarification: null,
    })
    vi.mocked(conversationApi.forgetMemoryEntry).mockResolvedValue()

    render(<WhyThisAnswer conversationId="conv-1" />)
    await userEvent.click(screen.getByText('Why this answer?'))

    expect(await screen.findByRole('button', { name: 'Correct' })).toBeInTheDocument()
    const forget = await screen.findByRole('button', { name: 'Forget' })
    expect(forget).toBeEnabled()
    await userEvent.click(forget)
    expect(conversationApi.forgetMemoryEntry).toHaveBeenCalledWith('conv-1', 'mem-1')
  })
})
