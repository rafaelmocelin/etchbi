import { describe, expect, it } from 'vitest'
import {
  defaultReaderView,
  draftAction,
  linkedTileId,
  parseReaderView,
  readerViewHref,
  shouldScrollToLinkedTile,
} from '../readerView'

describe('reader view', () => {
  it('offers first publication, then sharing only with permission', () => {
    expect(draftAction({})).toEqual({ label: 'Publish…', search: '?publish=1' })
    expect(draftAction({ published_version: 1 })).toBeNull()
    expect(draftAction({ published_version: 2, can_manage_sharing: true })).toEqual({
      label: 'Share',
      search: '?share=1',
    })
  })

  it('reads only the two known views from the query string', () => {
    expect(parseReaderView('?view=published')).toBe('published')
    expect(parseReaderView('?share=1&view=draft')).toBe('draft')
    expect(parseReaderView('?view=edit')).toBeNull()
    expect(parseReaderView('')).toBeNull()
  })

  it('opens the published version when there is one, else the draft', () => {
    expect(defaultReaderView(3)).toBe('published')
    expect(defaultReaderView(null)).toBe('draft')
    expect(defaultReaderView(undefined)).toBe('draft')
  })

  it('builds the reader view address for a report', () => {
    expect(readerViewHref('/datasets/d/reports/r', 'published')).toBe(
      '/datasets/d/reports/r?view=published',
    )
  })
})

describe('linked Report view', () => {
  it('reads the tile a link points at', () => {
    expect(linkedTileId('?view=published&tile=tile-7')).toBe('tile-7')
    expect(linkedTileId('?view=published')).toBeNull()
    expect(linkedTileId('?tile=')).toBeNull()
    expect(linkedTileId('')).toBeNull()
  })

  it('scrolls to it for readers and the published preview, not a draft preview', () => {
    expect(shouldScrollToLinkedTile(null, 'tile-7')).toBe(true)
    expect(shouldScrollToLinkedTile('published', 'tile-7')).toBe(true)
    expect(shouldScrollToLinkedTile('draft', 'tile-7')).toBe(false)
    expect(shouldScrollToLinkedTile('published', null)).toBe(false)
  })
})
