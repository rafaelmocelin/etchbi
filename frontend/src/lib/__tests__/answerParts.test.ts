import { describe, expect, it } from 'vitest'

import {
  orderedPlacedVisuals,
  completeAnswerEligibility,
  splitPlacements,
  stripPlacements,
  type AnswerVisual,
} from '../answerParts'

describe('splitPlacements', () => {
  it('splits the text where each visual is placed, in order', () => {
    expect(
      splitPlacements(
        'Revenue rose.\n\n[[visual:answer]]\n\n**CPA drove it.** [[visual:inline]] stays text.\n[[visual:split]]',
      ),
    ).toEqual([
      { kind: 'md', value: 'Revenue rose.' },
      { kind: 'visual', value: 'answer' },
      { kind: 'md', value: '**CPA drove it.** [[visual:inline]] stays text.' },
      { kind: 'visual', value: 'split' },
    ])
  })

  it('keeps an answer with no placements as one text part', () => {
    expect(splitPlacements('Revenue was $100.')).toEqual([
      { kind: 'md', value: 'Revenue was $100.' },
    ])
  })
})

describe('stripPlacements', () => {
  it('removes the marker lines and collapses the blank lines they leave', () => {
    expect(
      stripPlacements(
        'Revenue rose.\n\n[[visual:answer]]\n\nEurope drove it.\n  [[visual:by-site]]  \nThat is the pattern.',
      ),
    ).toBe('Revenue rose.\n\nEurope drove it.\n\nThat is the pattern.')
  })

  it('leaves a marker inside a line of text alone', () => {
    expect(stripPlacements('See [[visual:answer]] for it.')).toBe('See [[visual:answer]] for it.')
  })

  it('leaves text without markers unchanged apart from trimming', () => {
    expect(stripPlacements('  Revenue was $100.  ')).toBe('Revenue was $100.')
  })

  it('accepts a hyphenated id', () => {
    expect(splitPlacements('[[visual:by-site]]')).toEqual([{ kind: 'visual', value: 'by-site' }])
  })
})

describe('orderedPlacedVisuals', () => {
  const answer: AnswerVisual = { id: 'answer', spec: { title: 'Answer' } }
  const supporting: AnswerVisual = { id: 'by-region', spec: { title: 'By region' } }
  const unplaced: AnswerVisual = { id: 'unplaced', spec: { title: 'Unplaced' } }

  it('returns placed visuals in markdown order, independent of array order', () => {
    expect(
      orderedPlacedVisuals('[[visual:by-region]]\n\n[[visual:answer]]', [answer, supporting]),
    ).toEqual([supporting, answer])
  })

  it('excludes unplaced visuals', () => {
    expect(orderedPlacedVisuals('[[visual:answer]]', [answer, unplaced])).toEqual([answer])
  })

  it('ignores missing references and returns a repeated visual only once', () => {
    expect(
      orderedPlacedVisuals('[[visual:missing]]\n\n[[visual:answer]]\n\n[[visual:answer]]', [
        answer,
      ]),
    ).toEqual([answer])
  })
})

describe('completeAnswerEligibility', () => {
  const answer: AnswerVisual = {
    id: 'answer', spec: { title: 'Answer' }, keep: { eligible: true, reason: null },
  }
  const supporting: AnswerVisual = {
    id: 'by-region', spec: { title: 'By region' }, keep: { eligible: true, reason: null },
  }

  it('uses placement order and rejects a missing member instead of reducing the saved set', () => {
    expect(completeAnswerEligibility(
      '[[visual:by-region]]\n\n[[visual:missing]]', [supporting],
    )).toMatchObject({
      isMultiVisual: true,
      visuals: [supporting],
      eligible: false,
      reason: expect.stringContaining('missing visual in this answer is unavailable'),
    })
  })

  it('rejects repeated references and any ineligible member', () => {
    expect(completeAnswerEligibility(
      '[[visual:answer]]\n\n[[visual:answer]]', [answer],
    ).eligible).toBe(false)
    expect(completeAnswerEligibility(
      '[[visual:answer]]\n\n[[visual:by-region]]', [answer, {
        ...supporting, keep: { eligible: false, reason: 'No rows.' },
      }],
    )).toMatchObject({ eligible: false, reason: 'No rows.' })
  })
})
