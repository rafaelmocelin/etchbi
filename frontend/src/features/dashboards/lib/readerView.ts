/**
 * Reader view: an editor looking at a report the way its readers do, with no
 * conversation and no editing controls. `published` is exactly what readers
 * get; `draft` previews unpublished edits before they go out.
 */
export type ReaderView = 'published' | 'draft'

export const READER_VIEW_PARAM = 'view'

export function parseReaderView(search: string): ReaderView | null {
  const value = new URLSearchParams(search).get(READER_VIEW_PARAM)
  return value === 'published' || value === 'draft' ? value : null
}

/** Readers see the published version; before the first publish there is only
 * the draft to preview. */
export function defaultReaderView(publishedVersion: number | null | undefined): ReaderView {
  return publishedVersion ? 'published' : 'draft'
}

export function readerViewHref(reportPath: string, view: ReaderView): string {
  return `${reportPath}?${READER_VIEW_PARAM}=${view}`
}

/** Open the existing confirmation dialog. Sharing applies to the publication. */
export function draftAction(report: {
  published_version?: number | null
  can_manage_sharing?: boolean
}) {
  if (!report.published_version) return { label: 'Publish…', search: '?publish=1' }
  return report.can_manage_sharing ? { label: 'Share', search: '?share=1' } : null
}

/** `?tile=<id>`: the Report view a shared link points at, if any. */
export const LINKED_TILE_PARAM = 'tile'

export function linkedTileId(search: string): string | null {
  const value = new URLSearchParams(search).get(LINKED_TILE_PARAM)
  return value ? value : null
}

/**
 * Whether to bring the linked view into sight. Links open the published Report;
 * a draft preview is not what the link points at.
 */
export function shouldScrollToLinkedTile(view: ReaderView | null, tileId: string | null): boolean {
  return tileId !== null && view !== 'draft'
}
