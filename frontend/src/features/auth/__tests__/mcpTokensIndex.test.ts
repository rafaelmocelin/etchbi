import {
  describeTokens,
  issuedAfterRevoke,
  tokenAccessOptions,
  withoutToken,
} from '@/features/auth/mcpTokensIndex'
import { capabilitiesForRole } from '@/lib/capabilities'

const now = new Date('2026-11-18T12:00:00Z')

describe('tokenAccessOptions', () => {
  it.each(['admin', 'member'])('offers all grants to a %s', (role) => {
    expect(
      tokenAccessOptions((capability) => capabilitiesForRole(role).includes(capability)),
    ).toEqual(['read', 'analyze', 'draft'])
  })

  it('limits Viewers and sessions without chat access to reading saved work', () => {
    expect(
      tokenAccessOptions((capability) => capabilitiesForRole('viewer').includes(capability)),
    ).toEqual(['read'])
    expect(tokenAccessOptions((capability) => capability === 'dashboard_edit')).toEqual(['read'])
  })

  it('needs both chat and Report editing for drafts', () => {
    expect(tokenAccessOptions((capability) => capability === 'chat_dataset')).toEqual([
      'read',
      'analyze',
    ])
  })
})

describe('describeTokens', () => {
  it('labels granted access and treats existing tokens as read-only', () => {
    const created_at = now.toISOString()
    expect(
      describeTokens(
        [
          { id: 'legacy', created_at },
          { id: 'read', access: 'read', created_at },
          { id: 'analysis', access: 'analyze', created_at },
          { id: 'draft', access: 'draft', created_at },
        ],
        now,
      ).map((row) => row.access),
    ).toEqual([
      'Read saved work only',
      'Read saved work only',
      'Analyze data',
      'Analyze data and create private Reports',
    ])
  })

  it('lists newest first with a short label and relative age', () => {
    const rows = describeTokens(
      [
        { id: 'aaaaaaaa-1111', created_at: '2026-11-10T08:00:00Z' },
        { id: 'bbbbbbbb-2222', created_at: '2026-11-18T09:00:00Z' },
        { id: 'cccccccc-3333', created_at: '2026-11-17T09:00:00Z' },
      ],
      now,
    )
    expect(rows.map((row) => row.label)).toEqual([
      'Token bbbbbbbb',
      'Token cccccccc',
      'Token aaaaaaaa',
    ])
    expect(rows.map((row) => row.created)).toEqual([
      'Created today',
      'Created yesterday',
      'Created 8 days ago',
    ])
  })

  it('does not throw on an unreadable date', () => {
    const [row] = describeTokens([{ id: 'dddddddd', created_at: 'nope' }], now)
    expect(row.created).toBe('Created at an unknown time')
  })
})

describe('token lifecycle helpers', () => {
  it('removes only the revoked token', () => {
    const tokens = [
      { id: 'a', created_at: '2026-11-18T00:00:00Z' },
      { id: 'b', created_at: '2026-11-18T00:00:00Z' },
    ]
    expect(withoutToken(tokens, 'a').map((token) => token.id)).toEqual(['b'])
  })

  it('drops the shown secret only when its own token is revoked', () => {
    const issued = { id: 'a', token: 'secret' }
    expect(issuedAfterRevoke(issued, 'a')).toBeNull()
    expect(issuedAfterRevoke(issued, 'b')).toBe(issued)
    expect(issuedAfterRevoke(null, 'a')).toBeNull()
  })
})
