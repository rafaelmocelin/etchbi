/**
 * A successful account security change ends every session, including this one.
 * The next request then fails with a 401 and the session recovery screen would
 * replace the whole app, taking the Account security dialog and any one-time
 * backup codes with it.
 *
 * This holder lives outside React so a revalidation, a polling failure or a
 * remount of the app shell cannot lose what is on screen. App renders
 * `AccountChangeScreen` from it ahead of the recovery screen, and the screen
 * stays until the person confirms they have saved the codes.
 *
 * The codes are kept in this module's memory only. They are never written to
 * browser storage, a URL, a log or a request, and a reload discards them.
 */
import { useSyncExternalStore } from 'react'

export type AccountChange =
  | { kind: 'authenticator_enabled'; backupCodes: string[] }
  | { kind: 'backup_codes_replaced'; backupCodes: string[] }
  | { kind: 'authenticator_disabled' }
  | { kind: 'password_changed' }

let current: AccountChange | null = null
const listeners = new Set<() => void>()

function notify(): void {
  for (const listener of listeners) listener()
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function getAccountChange(): AccountChange | null {
  return current
}

/** Record a change the server has already applied. The first announcement wins
 * until it is acknowledged, so a late duplicate cannot replace unsaved codes. */
export function announceAccountChange(change: AccountChange): void {
  if (current !== null && 'backupCodes' in current) return
  current = change
  notify()
}

/** Called once the person has seen the notice and, for backup codes, saved them. */
export function acknowledgeAccountChange(): void {
  if (current === null) return
  current = null
  notify()
}

export function useAccountChange(): AccountChange | null {
  return useSyncExternalStore(subscribe, getAccountChange)
}
