/**
 * The caption a widget spec carries (what EtchBI could not draw of the request),
 * or `null` when it has none to show. Shared by `WidgetRenderer`, which draws
 * it under the visual, and by a report view's info popover, which carries it
 * instead (AV-7).
 */
export function widgetCaption(spec: unknown): string | null {
  if (typeof spec !== 'object' || spec === null || !('caption' in spec)) {
    return null
  }
  const caption = (spec as { caption?: unknown }).caption
  return typeof caption === 'string' && caption.trim() !== '' ? caption : null
}

/**
 * The note a widget spec carries: the model's own short sentence under the
 * visual (what the numbers are, when the title cannot say it), or `null` when
 * it has none. Unlike the caption it is part of the visual, so it is drawn on
 * every surface, report tiles included, and exactly as written.
 */
export function widgetNote(spec: unknown): string | null {
  if (typeof spec !== 'object' || spec === null || !('note' in spec)) {
    return null
  }
  const note = (spec as { note?: unknown }).note
  return typeof note === 'string' && note.trim() !== '' ? note : null
}
