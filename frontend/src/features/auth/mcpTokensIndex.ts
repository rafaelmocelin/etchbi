import type { CapabilityString } from '@/lib/capabilities'

export const ACCESS_LABELS = {
  read: 'Read saved work only',
  analyze: 'Analyze data',
  draft: 'Analyze data and create private Reports',
} as const

export type McpAccess = keyof typeof ACCESS_LABELS

// These are the workspace choices. EtchBI checks the user's access to the
// specific Dataset again when the assistant makes a request.
export function tokenAccessOptions(
  hasCapability: (name: CapabilityString) => boolean,
): McpAccess[] {
  if (!hasCapability('chat_dataset')) return ['read']
  return hasCapability('dashboard_edit') ? ['read', 'analyze', 'draft'] : ['read', 'analyze']
}

export interface McpTokenInfo {
  id: string
  created_at: string
  access?: McpAccess
  client?: string
}

export interface McpTokenRow {
  id: string
  label: string
  access: string
  created: string
}

const DAY_MS = 24 * 60 * 60 * 1000

function describeAge(createdAt: Date, now: Date): string {
  const days = Math.floor((now.getTime() - createdAt.getTime()) / DAY_MS)
  if (days <= 0) return 'today'
  if (days === 1) return 'yesterday'
  return `${days} days ago`
}

export function describeTokens(tokens: McpTokenInfo[], now: Date): McpTokenRow[] {
  return [...tokens]
    .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))
    .map(({ id, created_at, access = 'read', client }) => {
      const created = new Date(created_at)
      const valid = !Number.isNaN(created.getTime())
      return {
        id,
        label: `${client || 'Token'} ${id.slice(0, 8)}`,
        access: ACCESS_LABELS[access],
        created: valid ? `Created ${describeAge(created, now)}` : 'Created at an unknown time',
      }
    })
}

export function withoutToken(tokens: McpTokenInfo[], id: string): McpTokenInfo[] {
  return tokens.filter((token) => token.id !== id)
}

/** A token's secret is dropped as soon as the token it belongs to is revoked. */
export function issuedAfterRevoke<T extends { id: string }>(
  issued: T | null,
  revokedId: string,
): T | null {
  return issued?.id === revokedId ? null : issued
}
