import { AuthApiError } from '@/features/auth/api'
import { z } from 'zod'
import type { McpAccess, McpTokenInfo } from '@/features/auth/mcpTokensIndex'
import { CHATGPT_WEB, CLAUDE_WEB } from './assistantSetup'
import { authFetch } from '@/lib/auth'

const ENDPOINT = '/api/auth/mcp-tokens'

const server = z.url({ protocol: /^https$/ }).refine((value) => {
  const url = new URL(value)
  return url.pathname === '/mcp' && !url.username && !url.password && !url.search && !url.hash
})

const endpoints = z.object({
  oauth_endpoint: server.nullable(),
  claude_oauth_endpoint: server.nullish(),
})

export async function oauthEndpoints() {
  const response = await authFetch('/api/auth/mcp-connection')
  if (!response.ok) throw new Error('Could not check sign-in options.')
  const options = endpoints.parse(await response.json())
  return {
    [CHATGPT_WEB]: options.oauth_endpoint,
    [CLAUDE_WEB]: options.claude_oauth_endpoint ?? null,
  }
}

export type OAuthEndpoints = Awaited<ReturnType<typeof oauthEndpoints>>

export interface IssuedMcpToken {
  id: string
  token: string
  access?: McpAccess
}

export async function listMcpTokens(): Promise<McpTokenInfo[]> {
  const response = await authFetch(ENDPOINT)
  if (!response.ok) throw new Error('Could not load your tokens.')
  return (await response.json()) as McpTokenInfo[]
}

export async function createMcpToken(access: McpAccess = 'read'): Promise<IssuedMcpToken> {
  // Preserve the original bodyless request for read-only tokens.
  const response = await authFetch(ENDPOINT, {
    method: 'POST',
    ...(access === 'read'
      ? {}
      : {
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ access }),
        }),
  })
  if (response.status === 403) {
    throw new AuthApiError(
      'AUTH_API_ERROR',
      'Your workspace permissions do not allow this access.',
      response.status,
    )
  }
  if (!response.ok) throw new Error('Could not create a token.')
  return (await response.json()) as IssuedMcpToken
}

/** A token that is already gone counts as revoked. */
export async function revokeMcpToken(id: string): Promise<void> {
  const response = await authFetch(`${ENDPOINT}/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  })
  if (!response.ok && response.status !== 404) {
    throw new Error('Could not revoke the token.')
  }
}
