import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/auth', () => ({ authFetch: vi.fn() }))

import { authFetch } from '@/lib/auth'
import { listSavedAnswers } from '../api'

function response(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), { status, headers: { 'Content-Type': 'application/json' } })
}

describe('listSavedAnswers pagination', () => {
  beforeEach(() => vi.mocked(authFetch).mockReset())

  it('exhausts pages and returns the Pins and groups as one list', async () => {
    const visual = { kind: 'visual' as const, pin: { id: 'pin-1' } }
    const answer = { kind: 'answer' as const, id: 'answer-1', items: [] }
    vi.mocked(authFetch)
      .mockResolvedValueOnce(response({ items: [visual], next_cursor: 'cursor-1', total_count: 2, limit: 1 }))
      .mockResolvedValueOnce(response({ items: [answer], next_cursor: null, total_count: 2, limit: 1 }))

    await expect(listSavedAnswers('ws', 'ds')).resolves.toEqual([visual, answer])
    expect(authFetch).toHaveBeenCalledTimes(2)
    expect(String(vi.mocked(authFetch).mock.calls[1][0])).toContain('cursor=cursor-1')
  })

  it('supports the older unpaginated {items} response', async () => {
    const visual = { kind: 'visual' as const, pin: { id: 'pin-1' } }
    vi.mocked(authFetch).mockResolvedValueOnce(response({ items: [visual] }))
    await expect(listSavedAnswers('ws', 'ds')).resolves.toEqual([visual])
    expect(authFetch).toHaveBeenCalledTimes(1)
  })

  it('stops on an HTTP error in a later page', async () => {
    vi.mocked(authFetch)
      .mockResolvedValueOnce(response({ items: [], next_cursor: 'cursor-1' }))
      .mockResolvedValueOnce(response({ detail: 'unavailable' }, 503))
    await expect(listSavedAnswers('ws', 'ds')).rejects.toThrow('listSavedAnswers: 503')
  })

  it('rejects a repeated cursor rather than looping forever', async () => {
    vi.mocked(authFetch)
      .mockResolvedValueOnce(response({ items: [], next_cursor: 'same' }))
      .mockResolvedValueOnce(response({ items: [], next_cursor: 'same' }))
    await expect(listSavedAnswers('ws', 'ds')).rejects.toThrow(/repeated pagination cursor/)
    expect(authFetch).toHaveBeenCalledTimes(2)
  })
})
