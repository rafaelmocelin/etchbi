export const TAB_KEYS = ['schema', 'semantic', 'access'] as const
export type TabKey = (typeof TAB_KEYS)[number]
export const DEFAULT_TAB: TabKey = 'schema'

export function parseTab(hash: string | undefined | null): TabKey {
  if (!hash) return DEFAULT_TAB
  const stripped = hash.replace(/^#/, '')
  return (TAB_KEYS as readonly string[]).includes(stripped)
    ? (stripped as TabKey)
    : DEFAULT_TAB
}
