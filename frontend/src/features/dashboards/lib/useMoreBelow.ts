import { useCallback, useEffect, useState } from 'react'

import { hasContentBelow } from './viewInfo'

/**
 * Whether a scrollable element has content cut off below its visible part, so
 * a view can say so instead of silently clipping rows. Recomputed when the
 * element or its content changes size, when its children change, and on scroll.
 * Returns the flag and `scrollDown`, which pages the element down.
 */
export function useMoreBelow(element: HTMLElement | null): {
  moreBelow: boolean
  scrollDown: () => void
} {
  const [moreBelow, setMoreBelow] = useState(false)

  useEffect(() => {
    if (!element) return undefined
    const measure = () => setMoreBelow(hasContentBelow(element))
    measure()
    element.addEventListener('scroll', measure, { passive: true })
    const resize =
      typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure)
    resize?.observe(element)
    if (element.firstElementChild) resize?.observe(element.firstElementChild)
    const mutation =
      typeof MutationObserver === 'undefined' ? null : new MutationObserver(measure)
    mutation?.observe(element, { childList: true, subtree: true })
    return () => {
      element.removeEventListener('scroll', measure)
      resize?.disconnect()
      mutation?.disconnect()
    }
  }, [element])

  const scrollDown = useCallback(() => {
    if (!element) return
    const reduce =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    element.scrollTo?.({
      top: element.scrollTop + element.clientHeight * 0.8,
      behavior: reduce ? 'auto' : 'smooth',
    })
  }, [element])

  return { moreBelow, scrollDown }
}
