/** Whether a report canvas is currently sharing the viewport.
 *
 * At 1440px the two navigation rails cost 532px — 260 for the app sidebar and
 * 272 for the conversation list — leaving 908px to split between the thread and
 * the canvas. That is tolerable while the conversation is full-width, and
 * cramped the moment the canvas opens: a three-tile report rendered into 495px
 * and clipped its own values.
 *
 * So the signal is "a canvas is open", not "we are on the chat route". Nothing
 * here forces a rail shut: it only supplies a better *default* for someone who
 * has never expressed a preference. Once a person uses either toggle, their
 * choice is stored and wins from then on.
 */
import { createContext, useContext } from 'react'

export interface CanvasPresence {
  canvasOpen: boolean
  setCanvasOpen: (open: boolean) => void
}

const CanvasPresenceContext = createContext<CanvasPresence>({
  canvasOpen: false,
  setCanvasOpen: () => {},
})

export const CanvasPresenceProvider = CanvasPresenceContext.Provider

export function useCanvasPresence(): CanvasPresence {
  return useContext(CanvasPresenceContext)
}

/** Read a stored collapse preference, or null when the user has never set one.
 *
 * The distinction matters: `false` is "the user opened it and wants it open",
 * which auto-collapse must respect, while `null` is "no opinion yet", which is
 * the only case where a default may apply.
 */
export function readCollapsePreference(key: string): boolean | null {
  if (typeof window === 'undefined') return null
  try {
    const raw = window.localStorage.getItem(key)
    if (raw === null) return null
    return raw === 'true'
  } catch {
    return null
  }
}

export function writeCollapsePreference(key: string, collapsed: boolean): void {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(key, String(collapsed))
  } catch {
    // Private-browsing modes reject writes; a per-session default is fine.
  }
}
