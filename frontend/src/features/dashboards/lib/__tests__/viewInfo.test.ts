import { describe, expect, it } from 'vitest'

import type { ReadingView } from '../reportPeriod'
import { MISMATCH_NOTE, hasContentBelow, viewInfoContent } from '../viewInfo'

const READING: ReadingView = {
  text: 'Sign-ups rose 12%.',
  label: 'Written for Aug 2026',
  mismatched: false,
}

describe('viewInfoContent', () => {
  it('orders the Reading, the caption, the label, then the rows', () => {
    const content = viewInfoContent({
      reading: { ...READING, rows: 'Rows: is_manual = false' },
      caption: 'Shown as a table.',
    })

    expect(content.show).toBe(true)
    expect(content.sections.map((section) => section.kind)).toEqual([
      'reading',
      'caption',
      'label',
      'rows',
    ])
    expect(content.mismatched).toBe(false)
    expect(content.rowsDiffer).toBe(false)
  })

  it('adds a note after the label when the Reading was written for another selection', () => {
    const content = viewInfoContent({
      reading: { ...READING, mismatched: true, rows: 'Rows: all rows' },
      caption: null,
    })

    expect(content.mismatched).toBe(true)
    expect(content.sections.map((section) => section.kind)).toEqual([
      'reading',
      'label',
      'mismatch',
      'rows',
    ])
    expect(content.sections[2]).toEqual({ kind: 'mismatch', text: MISMATCH_NOTE })
  })

  it('reports differing rows', () => {
    expect(
      viewInfoContent({
        reading: { text: null, label: null, mismatched: false, rows: 'x', rowsDiffer: true },
        caption: null,
      }).rowsDiffer,
    ).toBe(true)
  })

  it('shows for a caption alone', () => {
    const content = viewInfoContent({ reading: null, caption: 'Shown as a table.' })
    expect(content.show).toBe(true)
    expect(content.sections).toEqual([{ kind: 'caption', text: 'Shown as a table.' }])
  })

  it('does not show when there is no Reading, caption or rows', () => {
    expect(viewInfoContent({ reading: null, caption: null }).show).toBe(false)
    expect(viewInfoContent({ reading: undefined, caption: undefined }).show).toBe(false)
    expect(
      viewInfoContent({
        reading: { text: null, label: null, mismatched: false },
        caption: '',
      }).show,
    ).toBe(false)
  })
})

describe('hasContentBelow', () => {
  it('is true when content is cut off at the bottom', () => {
    expect(hasContentBelow({ scrollHeight: 400, clientHeight: 200 })).toBe(true)
    expect(hasContentBelow({ scrollHeight: 400, clientHeight: 200, scrollTop: 100 })).toBe(true)
  })

  it('is false when everything fits, within a pixel of rounding', () => {
    expect(hasContentBelow({ scrollHeight: 200, clientHeight: 200 })).toBe(false)
    expect(hasContentBelow({ scrollHeight: 201, clientHeight: 200 })).toBe(false)
  })

  it('is false once scrolled to the bottom', () => {
    expect(hasContentBelow({ scrollHeight: 400, clientHeight: 200, scrollTop: 200 })).toBe(false)
    expect(hasContentBelow({ scrollHeight: 400, clientHeight: 200, scrollTop: 199.5 })).toBe(false)
  })

  it('is false for an element that has no height (not laid out)', () => {
    expect(hasContentBelow({ scrollHeight: 0, clientHeight: 0 })).toBe(false)
  })
})
