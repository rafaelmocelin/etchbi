import { callbackFrom, review } from '../assistantConsent'
import { authFetch } from '@/lib/auth'
import type { AuthSession } from '../api'

vi.mock('@/lib/auth', () => ({ authFetch: vi.fn() }))

const resource = 'https://assistant.example.test/mcp'
const consent = { client: 'ChatGPT', resource } as const
const chatgpt = 'https://chatgpt.com/connector_platform_oauth_redirect'
const claude = 'https://claude.ai/api/mcp/auth_callback'
const prefix = chatgpt + '?iss=https%3A%2F%2Fassistant.example.test&state=one'
const ok = prefix + '&code=ok'
const denied = prefix + '&error=access_denied'

it('binds the app review to the session and sends no approval until asked', async () => {
  const payload = {
    client: 'ChatGPT',
    email: 'jules@example.test',
    workspace: 'Northline',
    resource,
    days: 30,
  }
  vi.mocked(authFetch).mockResolvedValueOnce(Response.json(payload))
  const actor = { workspace_id: 'one', user_id: 'jules' } as AuthSession
  expect(await review(actor, 'request')).toEqual(payload)
  expect(vi.mocked(authFetch).mock.calls[0][0]).toBe('/api/auth/assistant-consent')
  const init = vi.mocked(authFetch).mock.calls[0][1]
  expect(JSON.parse(String(init?.body))).toEqual({ ...actor, request: 'request' })
})

it('checks the exact callback, response type, issuer and state before navigating', () => {
  expect(callbackFrom({ redirect: ok }, consent, true)).toBe(ok)
  expect(callbackFrom({ redirect: denied }, consent, false)).toBe(denied)
  for (const redirect of [
    ok.replace('.com/', '.com.example.test/'),
    ok.replace('chatgpt.com', 'person@chatgpt.com'),
    ok.replace('https:', 'http:'),
    ok.replace('assistant', 'other'),
    ok.replace('&state=one', ''),
    ok.replace('redirect', 'redirect/'),
    ok + '#frag',
    ok + '&state=unexpected',
    ok.replace(chatgpt, claude),
    denied,
  ]) {
    expect(() => callbackFrom({ redirect }, consent, true)).toThrow()
  }
  expect(() => callbackFrom({ redirect: ok }, consent, false)).toThrow()
})

it('only returns to the assistant named in the approval', async () => {
  const actor = { workspace_id: 'one', user_id: 'jules' } as AuthSession
  const payload = {
    ...consent,
    client: 'Claude',
    email: 'jules@example.test',
    workspace: 'Northline',
    days: 30,
  }
  vi.mocked(authFetch).mockResolvedValueOnce(Response.json(payload))
  const approval = await review(actor, 'request')
  expect(approval.client).toBe('Claude')
  for (const [redirect, allowed] of [
    [ok, true],
    [denied, false],
  ] as const) {
    const verified = redirect.replace(chatgpt, claude)
    expect(callbackFrom({ redirect: verified }, approval, allowed)).toBe(verified)
    expect(() => callbackFrom({ redirect }, approval, allowed)).toThrow()
  }
  vi.mocked(authFetch).mockResolvedValueOnce(Response.json({ ...payload, client: 'Unknown' }))
  await expect(review(actor, 'request')).rejects.toThrow()
})
