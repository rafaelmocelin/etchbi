import type { ReadingView } from './reportPeriod'

/** One block of a view's info popover, in the order it is read. */
export type ViewInfoSection =
  | { kind: 'refresh'; text: string }
  | { kind: 'reading'; text: string }
  | { kind: 'caption'; text: string }
  | { kind: 'label'; text: string }
  /** The Reading describes a different selection or result. */
  | { kind: 'mismatch'; text: string }
  | { kind: 'rows'; text: string }

export interface ViewInfoContent {
  /** False when there is nothing to explain: the view then has no info control. */
  show: boolean
  sections: ViewInfoSection[]
  /** The trigger carries a dot when the Reading may be out of date. */
  mismatched: boolean
  triggerNote?: string
  /** The view counts different rows from the report's other views; it keeps a visible marker. */
  rowsDiffer: boolean
}

export const MISMATCH_NOTE =
  'This reading describes a different selection than the one on screen.'

/**
 * What a report view's info popover holds, in reading order: the model's
 * Reading, what EtchBI could not draw of the request (the widget's caption), the
 * window the Reading was written for, a note when that is not the window on
 * screen, and the rows the view counts. Every report surface (draft, published
 * report, share link) derives it the same way.
 */
export function viewInfoContent({
  reading,
  caption,
}: {
  reading: ReadingView | null | undefined
  caption: string | null | undefined
}): ViewInfoContent {
  const sections: ViewInfoSection[] = []
  if (reading?.viewRefresh) {
    sections.push({
      kind: 'refresh',
      text: 'This refresh applies to this view only. The draft keeps its saved figures.',
    })
  }
  const resultStatus = reading?.resultStatus
  if (resultStatus) {
    sections.push({
      kind: 'mismatch',
      text: resultStatus === 'changed'
        ? 'This reading describes different figures.'
        : 'The data was refreshed after this reading was written. The figures may have changed.',
    })
  }
  if (reading?.text) sections.push({ kind: 'reading', text: reading.text })
  if (caption) sections.push({ kind: 'caption', text: caption })
  if (reading?.label) sections.push({ kind: 'label', text: reading.label })
  const mismatched = reading?.mismatched === true
  if (mismatched && !resultStatus) sections.push({ kind: 'mismatch', text: MISMATCH_NOTE })
  if (reading?.rows) sections.push({ kind: 'rows', text: reading.rows })
  return {
    show: sections.length > 0,
    sections,
    mismatched,
    triggerNote: resultStatus === 'changed'
      ? 'reading describes different figures'
      : resultStatus === 'unverified'
        ? 'reading predates the refresh'
        : mismatched ? 'written for a different selection' : undefined,
    rowsDiffer: reading?.rowsDiffer === true,
  }
}

/**
 * Whether a scrollable area has content hidden below its visible part. The
 * tolerance absorbs sub-pixel rounding so a fully shown area is not reported
 * as cut off.
 */
export function hasContentBelow({
  scrollHeight,
  clientHeight,
  scrollTop = 0,
}: {
  scrollHeight: number
  clientHeight: number
  scrollTop?: number
}): boolean {
  if (clientHeight <= 0) return false
  return scrollHeight > clientHeight + 1 && scrollTop + clientHeight < scrollHeight - 1
}
