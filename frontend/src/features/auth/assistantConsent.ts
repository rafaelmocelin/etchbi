import { z } from 'zod'
import type { AuthSession } from './api'
import { CALLBACKS, WEB_CLIENTS } from './assistantSetup'
import { authFetch } from '@/lib/auth'

const permission = z.object({
  client: z.enum(WEB_CLIENTS),
  workspace: z.string(),
  email: z.string(),
  resource: z.url({ protocol: /^https$/ }),
  days: z.number().int().positive(),
})

export type Permission = z.infer<typeof permission>

async function requestApproval(session: AuthSession, request: string, decision?: boolean) {
  const result = await authFetch('/api/auth/assistant-consent', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      workspace_id: session.workspace_id,
      user_id: session.user_id,
      request,
      decision,
    }),
  })
  if (!result.ok) throw new Error('Approval unavailable')
  return result.json() as Promise<unknown>
}

export async function review(session: AuthSession, request: string) {
  const response = await requestApproval(session, request)
  return permission.parse(response)
}

type Approval = Pick<Permission, 'client' | 'resource'>

export function callbackFrom(response: unknown, { client, resource }: Approval, allowed: boolean) {
  const target = new URL(z.object({ redirect: z.string() }).parse(response).redirect)
  const value = target.searchParams
  if (
    target.origin + target.pathname !== CALLBACKS[client] ||
    target.username ||
    target.password ||
    target.hash ||
    value.size !== 3 ||
    value.get('iss') !== new URL(resource).origin ||
    !value.get('state') ||
    (allowed
      ? !value.get('code') || value.has('error')
      : value.get('error') !== 'access_denied' || value.has('code'))
  ) {
    throw new Error('Unexpected connection callback')
  }
  return target.href
}

export async function decide(
  session: AuthSession,
  request: string,
  approval: Approval,
  allowed: boolean,
) {
  const response = await requestApproval(session, request, allowed)
  window.location.replace(callbackFrom(response, approval, allowed))
}
