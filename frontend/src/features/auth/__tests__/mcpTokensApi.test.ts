import {
  createMcpToken,
  listMcpTokens,
  oauthEndpoints,
  revokeMcpToken,
} from '@/features/auth/mcpTokensApi'
import { authFetch } from '@/lib/auth'

vi.mock('@/lib/auth', () => ({ authFetch: vi.fn() }))
const request = vi.mocked(authFetch)
const endpoint = '/api/auth/mcp-tokens'

beforeEach(() => {
  request.mockReset()
})

it('keeps the bodyless read request and accepts responses without access', async () => {
  const issued = { id: 'id', token: 'shown-once' }
  request.mockResolvedValueOnce(Response.json(issued))
  expect(await createMcpToken()).toEqual(issued)
  expect(request).toHaveBeenCalledWith(endpoint, { method: 'POST' })
})

it.each(['analyze', 'draft'] as const)('requests only the selected %s grant', async (access) => {
  const issued = { id: 'id', token: 'shown-once', access }
  request.mockResolvedValueOnce(Response.json(issued))
  expect(await createMcpToken(access)).toEqual(issued)
  expect(request).toHaveBeenCalledWith(endpoint, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ access }),
  })
})

it('reports denied access without retrying with another grant', async () => {
  request.mockResolvedValueOnce(new Response(null, { status: 403 }))
  await expect(createMcpToken('draft')).rejects.toThrow(/permissions/i)
  expect(request).toHaveBeenCalledTimes(1)
})

it('lists both token formats and treats an already revoked token as gone', async () => {
  const tokens = [
    { id: 'old', created_at: '2026-11-18T09:00:00Z' },
    { id: 'new', created_at: '2026-12-16T09:00:00Z', access: 'draft' },
  ]
  request.mockResolvedValueOnce(Response.json(tokens))
  expect(await listMcpTokens()).toEqual(tokens)
  expect(request).toHaveBeenCalledWith(endpoint)
  request.mockResolvedValueOnce(new Response(null, { status: 404 }))
  await expect(revokeMcpToken('old')).resolves.toBeUndefined()
  expect(request).toHaveBeenLastCalledWith(endpoint + '/old', { method: 'DELETE' })
})

it('retains the original ChatGPT-only installation and allows separate Claude setup', async () => {
  const url = 'https://reports.example.test/mcp'
  request.mockResolvedValueOnce(Response.json({ oauth_endpoint: url }))
  expect(await oauthEndpoints()).toEqual({ 'chatgpt-web': url, 'claude-web': null })
  request.mockResolvedValueOnce(Response.json({ oauth_endpoint: null, claude_oauth_endpoint: url }))
  expect(await oauthEndpoints()).toEqual({ 'chatgpt-web': null, 'claude-web': url })
  for (const value of [
    'http://example.test/mcp',
    'https://a@example.test/mcp',
    url + '?key=hidden',
    url + '/',
  ]) {
    request.mockResolvedValueOnce(Response.json({ oauth_endpoint: value }))
    await expect(oauthEndpoints()).rejects.toThrow()
  }
})
