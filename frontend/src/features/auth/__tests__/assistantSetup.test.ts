import { assistantSetup, connectionTarget as targetFor } from '@/features/auth/assistantSetup'

const workspace = { workspaceName: 'Northline', workspaceId: 'org-1', userId: 'jules' }
const connectionTarget = (origin: string) => targetFor(origin, workspace, 'read')
const local = connectionTarget('http://127.0.0.1:8002')
const remote = connectionTarget('https://bi.example.test:9443')

describe('assistant connection target', () => {
  it('derives only /mcp from the application origin, including a non-standard port', () => {
    const target = connectionTarget('https://bi.example.test:9443/datasets/one?filter=value#tab')
    expect(target.endpoint).toBe('https://bi.example.test:9443/mcp')
    expect(target.initialAssistant).toBe('claude-web')
  })

  it.each(['localhost', 'dev.localhost', '127.0.0.1', '127.0.0.2', '[::1]'])(
    'starts with local instructions for %s, even over HTTPS',
    (host) => {
      const target = connectionTarget(`https://${host}:8443`)
      expect(target.initialAssistant).toBe('claude-code')
      expect(assistantSetup('claude-web', target).tip).toMatch(/local address/i)
      expect(assistantSetup('chatgpt-web', target).tip).toContain('Secure MCP Tunnel')
    },
  )

  it.each(['http://localhost.example.test', 'http://127.0.0.1.example.test', 'http://192.168.0.5'])(
    'does not suggest sending a token to a remote HTTP address at %s',
    (origin) => {
      const target = connectionTarget(origin)
      for (const name of ['claude-code', 'codex', 'claude-web', 'chatgpt-web'] as const) {
        const setup = assistantSetup(name, target)
        expect(setup.tip).toContain('HTTPS')
        expect(setup.steps.some((step) => step.command)).toBe(false)
        expect(setup.usesToken).toBe(false)
      }
    },
  )
})

describe('assistant setup', () => {
  it('fits the visible part of the web consent button and preserves terminal references', () => {
    const account = { ...workspace, workspaceName: 'Northline operations' }
    const target = targetFor(remote.endpoint, account, 'read')
    expect(target.label).toMatch(/^EtchBI Northline Read [a-f0-9]{4}$/)
    expect(target.server).toMatch(/^etchbi-northline-read-[a-f0-9]{8}$/)
    expect(
      targetFor(remote.endpoint, { ...account, workspaceName: '東京都営業部' }, 'read').label,
    ).toMatch(/^EtchBI 東京都営業部 Read [a-f0-9]{4}$/)
    for (const access of ['read', 'draft', 'analyze'] as const) {
      expect(targetFor(remote.endpoint, account, access).label.length).toBeLessThanOrEqual(28)
    }
  })

  it('supports individual credentials on both web clients when offered', () => {
    const chatgpt = assistantSetup('chatgpt-web', remote)
    expect(chatgpt.usesToken).toBe(true)
    expect(chatgpt.tip).toContain('HTTPS')
    expect(chatgpt.steps.map((step) => step.text).join(' ')).toMatch(/private.*API key.*Bearer/)
    expect(assistantSetup('claude-web', remote).usesToken).toBe(true)
  })

  it('keeps the terminal reference literal and separates accounts, sites and permissions', () => {
    const targets = [
      remote,
      local,
      targetFor(remote.endpoint, { ...workspace, userId: 'sam' }, 'read'),
      targetFor(remote.endpoint, { ...workspace, workspaceId: 'org-2' }, 'read'),
      targetFor(remote.endpoint, workspace, 'analyze'),
      targetFor(remote.endpoint, workspace, 'draft'),
    ]
    expect(new Set(targets.map((t) => t.server)).size).toBe(targets.length)
    expect(new Set(targets.map((t) => t.variable)).size).toBe(targets.length)
    expect(new Set(targets.map((t) => t.label)).size).toBe(targets.length)
    for (const t of targets) {
      expect(t).toMatchObject({ label: expect.stringContaining('Northline') })
      expect(t.server).toMatch(/^etchbi-northline-(read|analyze|draft)-[a-f0-9]{8}$/)
      expect(t.variable).toMatch(/^ETCHBI_MCP_TOKEN_[A-F0-9]{8}_(READ|ANALYZE|DRAFT)$/)
      expect(assistantSetup('claude-code', t).steps.find((step) => step.command)?.command).toBe(
        'claude mcp add --transport http ' +
          t.server +
          " '" +
          t.endpoint +
          "' --header 'Authorization: Bearer ${" +
          t.variable +
          "}'",
      )
      expect(assistantSetup('codex', t).steps.find((step) => step.command)?.command).toBe(
        'codex mcp add ' +
          t.server +
          " --url '" +
          t.endpoint +
          "' --bearer-token-env-var " +
          t.variable,
      )
    }
  })

  it('keeps shell characters and raw identifiers out of client commands', () => {
    for (const workspaceName of ["Málaga; echo $(bad) ' `test`", '東京', 'a'.repeat(400), '']) {
      const t = targetFor(remote.endpoint, { ...workspace, workspaceName }, 'analyze')
      expect(t.server).toMatch(/^etchbi-[a-z0-9-]+$/)
      expect(t.server.length).toBeLessThanOrEqual(34)
      expect(t.label.length).toBeLessThanOrEqual(50)
      const command = assistantSetup('claude-code', t).steps.find((step) => step.command)?.command
      expect(command).not.toMatch(/org-1|jules|[`$][(]|;/)
    }
  })
})
