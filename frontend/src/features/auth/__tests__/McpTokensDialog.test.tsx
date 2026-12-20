import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { McpTokensDialog } from '@/features/auth/McpTokensDialog'
import * as api from '@/features/auth/mcpTokensApi'
import { capabilitiesForRole } from '@/lib/capabilities'
import { CapabilityProvider } from '@/lib/CapabilityContext'

vi.mock('@/features/auth/mcpTokensApi')

const mocked = vi.mocked(api)
const existing = { id: 'abcdef12-0000', created_at: new Date().toISOString() }
const issued = { id: existing.id, token: 'one-time-value' }
const endpoint = window.location.origin + '/mcp'

beforeEach(() => {
  vi.resetAllMocks()
  mocked.listMcpTokens.mockResolvedValue([])
  mocked.oauthEndpoints.mockResolvedValue({ 'chatgpt-web': null, 'claude-web': null })
  mocked.createMcpToken.mockResolvedValue(issued)
})

function open(role = 'member') {
  const user = userEvent.setup()
  render(
    <CapabilityProvider session={{ capabilities: capabilitiesForRole(role), role }}>
      <McpTokensDialog
        workspaceName="Acme"
        workspaceId="org-1"
        userId="member-1"
        close={vi.fn()}
        restoreFocus={vi.fn()}
      />
    </CapabilityProvider>,
  )
  return user
}

describe('assistant guide', () => {
  it('copies a recognizable web connection name for the access actually issued', async () => {
    const user = open()
    await user.click(screen.getByRole('tab', { name: 'Claude web' }))
    await user.click(screen.getByRole('button', { name: 'Copy name' }))
    const read = await navigator.clipboard.readText()
    expect(read).toMatch(/^EtchBI Acme Read [a-f0-9]{4}$/)
    expect(screen.getByText(/To create a Report, open EtchBI/i)).toBeVisible()
    await user.click(screen.getByRole('radio', { name: /create private Reports/i }))
    const name = read.replace('Read', 'Draft')
    expect(screen.getByText(name)).toBeVisible()
    expect(screen.queryByText('Copied')).toBeNull()
    mocked.createMcpToken.mockResolvedValue({ ...issued, access: 'draft' })
    await user.click(screen.getByRole('button', { name: 'Create token' }))
    await screen.findByLabelText('New token')
    expect(screen.getByText(name)).toBeVisible()
    expect(screen.getByText(/Edit, publish or share/i)).toBeVisible()
    await user.click(screen.getByRole('tab', { name: 'Codex' }))
    expect(screen.queryByLabelText('New token')).toBeNull()
    expect(screen.getByRole('radio', { name: /Read saved work/i })).toBeChecked()
    expect(screen.getByText(/codex mcp add/)).toHaveTextContent('etchbi-acme-read-')
  })

  it('keeps a command tied to the selected permissions when the token is revealed', async () => {
    const user = open()
    await user.click(screen.getByRole('tab', { name: 'Codex' }))
    const copy = async () => {
      await user.click(screen.getByRole('button', { name: 'Copy command' }))
      return navigator.clipboard.readText()
    }
    const read = await copy()
    await user.click(screen.getByRole('radio', { name: 'Analyze data' }))
    const analyze = await copy()
    expect(analyze).not.toBe(read)
    expect(analyze).toContain('etchbi-acme-analyze-')
    mocked.createMcpToken.mockResolvedValue({ ...issued, access: 'analyze' })
    await user.click(screen.getByRole('button', { name: 'Create token' }))
    await screen.findByLabelText('New token')
    expect(await copy()).toBe(analyze)
  })

  it('offers personal sign-in when configured and keeps local tools on the local endpoint', async () => {
    mocked.oauthEndpoints.mockResolvedValue({
      'chatgpt-web': 'https://assistant.example.test/mcp',
      'claude-web': null,
    })
    mocked.listMcpTokens.mockResolvedValue([{ ...existing, client: 'ChatGPT', access: 'read' }])
    const user = open('viewer')
    await user.click(screen.getByRole('tab', { name: 'ChatGPT web' }))
    expect(await screen.findByText('https://assistant.example.test/mcp')).toBeVisible()
    expect(screen.getByText(/choose OAuth/)).toBeVisible()
    expect(screen.getByText(/Try in chat/)).toBeVisible()
    expect(screen.getByText(/Create as a plugin/)).toBeVisible()
    await user.click(screen.getByText(/Trouble connecting/))
    expect(screen.getByText(/discover.*settings/i)).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Create token' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Revoke ChatGPT abcdef12' })).toBeEnabled()
    await user.click(screen.getByRole('tab', { name: 'Codex' }))
    expect(screen.getByText(endpoint)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Create token' })).toBeEnabled()
  })
  it('lets a keyboard user choose an assistant and read its named setup panel', async () => {
    const user = open()
    await screen.findByText(/you have no tokens/i)
    const current = screen.getByRole('tab', { name: 'Claude Code' })
    await user.click(current)
    await user.keyboard('{ArrowRight}')
    await waitFor(() => expect(screen.getByRole('tab', { name: 'Codex' })).toHaveFocus())
    await user.keyboard('{Enter}')
    expect(screen.getByRole('tabpanel', { name: 'Codex' })).toHaveTextContent('codex mcp add')
    expect(screen.queryByRole('tabpanel', { name: 'Claude Code' })).not.toBeInTheDocument()
  })

  it('shows the current application endpoint, copies it and starts with no tokens', async () => {
    const user = open()
    expect(await screen.findByText(/you have no tokens/i)).toBeInTheDocument()
    expect(screen.getByText(endpoint)).toBeVisible()
    expect(screen.getByText(/try asking/i)).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Copy endpoint' }))
    expect(await navigator.clipboard.readText()).toBe(endpoint)
    expect(screen.getByText('Copied')).toBeVisible()
    expect(mocked.createMcpToken).not.toHaveBeenCalled()
  })

  it('explains the personal credential screens and reachability for both web clients', async () => {
    const user = open()
    await user.click(screen.getByRole('tab', { name: 'Claude web' }))
    const claude = screen.getByRole('tabpanel', { name: 'Claude web' })
    expect(claude).toHaveTextContent(/approved HTTPS/i)
    expect(claude).not.toHaveTextContent(endpoint)
    expect(within(claude).queryByRole('button', { name: 'Copy endpoint' })).toBeNull()
    expect(claude).toHaveTextContent(/Plugins.*Add custom connector/)
    expect(claude).toHaveTextContent(/Try in chat/)
    await user.click(screen.getByText(/Trouble connecting/))
    expect(claude).toHaveTextContent(/revoke.*unused token/i)
    expect(claude).toHaveTextContent(/API key.*Authorization: Bearer/i)
    expect(claude).toHaveTextContent(/never use a personal token in a shared connector/i)
    expect(screen.getByRole('button', { name: 'Create token' })).toBeEnabled()

    await user.click(screen.getByRole('tab', { name: 'ChatGPT web' }))
    const chatgpt = screen.getByRole('tabpanel', { name: 'ChatGPT web' })
    expect(chatgpt).toHaveTextContent(/plan and workspace permissions/i)
    expect(chatgpt).toHaveTextContent('Secure MCP Tunnel')
    expect(chatgpt).not.toHaveTextContent(endpoint)
    expect(chatgpt).toHaveTextContent(/API key.*Bearer/i)
    expect(chatgpt).toHaveTextContent(/personal Connect dialog.*shared settings/i)
    expect(screen.getByRole('button', { name: 'Create token' })).toBeEnabled()
    expect(screen.queryByRole('button', { name: 'Copy command' })).not.toBeInTheDocument()
    expect(screen.getByText(/you have no tokens/i)).toBeVisible()
  })

  it('copies only the local helper command for managed Claude Desktop', async () => {
    const user = open()
    await user.click(screen.getByRole('tab', { name: 'Claude Desktop' }))
    const guide = screen.getByRole('tabpanel', { name: 'Claude Desktop' })
    expect(guide).toHaveTextContent(endpoint)
    expect(guide).toHaveTextContent(/Streamable HTTP.*OAuth to None.*Headers helper script/)
    expect(guide).toHaveTextContent(/Test connection.*allow.*ask.*Apply Changes/)
    await user.click(screen.getByRole('button', { name: 'Create token' }))
    await screen.findByLabelText('New token')
    expect(guide).not.toHaveTextContent(issued.token)
    await user.click(within(guide).getByRole('button', { name: 'Copy command' }))
    expect(await navigator.clipboard.readText()).toBe('etchbi mcp-token')
  })

  it.each(['Claude Code', 'Codex'])(
    'keeps the token out of the %s command and endpoint',
    async (name) => {
      const user = open()
      await user.click(screen.getByRole('tab', { name }))
      await user.click(screen.getByRole('button', { name: 'Create token' }))
      const guide = screen.getByRole('tabpanel', { name })
      expect(guide).toHaveTextContent(/same computer/i)
      expect(guide).not.toHaveTextContent(issued.token)
      await user.click(within(guide).getByRole('button', { name: 'Copy command' }))
      const command = await navigator.clipboard.readText()
      expect(command).toContain(endpoint)
      expect(command).toContain('ETCHBI_MCP_TOKEN')
      expect(command).not.toContain(issued.token)
      await user.click(within(guide).getByRole('button', { name: 'Copy endpoint' }))
      expect(await navigator.clipboard.readText()).toBe(endpoint)
    },
  )
})

describe('personal token access', () => {
  it('limits the Viewer to reading saved work and labels existing tokens without access', async () => {
    mocked.listMcpTokens.mockResolvedValue([existing])
    const user = open('viewer')
    await screen.findByText('Token abcdef12')
    expect(screen.getAllByRole('radio')).toHaveLength(1)
    expect(screen.getByRole('radio', { name: 'Read saved work only' })).toBeChecked()
    expect(screen.queryByText(/analyze data/i)).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Your tokens' })).toHaveTextContent(
      'Read saved work only',
    )
    await user.click(screen.getByRole('button', { name: 'Create token' }))
    expect(mocked.createMcpToken).toHaveBeenCalledWith('read')
  })

  it.each([
    ['member', 'analyze', 'Analyze data'],
    ['admin', 'draft', 'Analyze data and create private Reports'],
  ] as const)('lets a %s opt into %s and shows the returned access', async (role, access, name) => {
    mocked.listMcpTokens.mockResolvedValueOnce([]).mockResolvedValue([{ ...existing, access }])
    const user = open(role)
    expect(await screen.findByText(/chat access to each Dataset/i)).toBeVisible()
    expect(screen.getByRole('radio', { name: /read saved work/i })).toBeChecked()
    await user.click(screen.getByRole('radio', { name }))
    await user.click(screen.getByRole('button', { name: 'Create token' }))
    expect(mocked.createMcpToken).toHaveBeenCalledWith(access)
    expect(await screen.findByText('Token abcdef12')).toBeVisible()
    expect(screen.getByRole('region', { name: 'Your tokens' })).toHaveTextContent(name)
  })

  it('shows a new token once, copies it on request and drops it on revocation', async () => {
    mocked.listMcpTokens
      .mockResolvedValueOnce([])
      .mockResolvedValue([{ ...existing, access: 'draft' }])
    const user = open()
    await screen.findByText(/you have no tokens/i)
    await user.click(screen.getByRole('radio', { name: /private reports/i }))
    await user.click(screen.getByRole('button', { name: 'Create token' }))

    const field = await screen.findByLabelText('New token')
    expect(field).toHaveValue(issued.token)
    const copy = screen.getByRole('button', { name: 'Copy token' })
    expect(copy).toHaveFocus()
    expect(copy).toHaveAccessibleDescription(/shown only once/i)
    expect(screen.queryByRole('button', { name: 'Create token' })).not.toBeInTheDocument()
    expect(await navigator.clipboard.readText()).toBe('')
    await user.click(copy)
    expect(await navigator.clipboard.readText()).toBe(issued.token)

    await user.click(screen.getByRole('button', { name: 'Revoke Token abcdef12' }))
    await waitFor(() => expect(screen.queryByText('Token abcdef12')).not.toBeInTheDocument())
    expect(mocked.revokeMcpToken).toHaveBeenCalledWith(existing.id)
    expect(screen.queryByLabelText('New token')).not.toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /read saved work/i })).toBeChecked()
  })

  it('keeps the token revocable when switching clients and resets elevated choices', async () => {
    mocked.listMcpTokens
      .mockResolvedValueOnce([])
      .mockResolvedValue([{ ...existing, access: 'draft' }])
    const user = open()
    await user.click(screen.getByRole('radio', { name: /private reports/i }))
    await user.click(screen.getByRole('button', { name: 'Create token' }))
    expect(await screen.findByLabelText('New token')).toBeVisible()
    await user.click(screen.getByRole('tab', { name: 'ChatGPT web' }))
    expect(screen.queryByDisplayValue(issued.token)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Revoke Token abcdef12' })).toBeEnabled()
    await user.click(screen.getByRole('tab', { name: 'Claude web' }))
    expect(screen.getByRole('radio', { name: /read saved work/i })).toBeChecked()
    expect(screen.queryByDisplayValue(issued.token)).not.toBeInTheDocument()
  })

  it('supports manual copy when clipboard permission is unavailable', async () => {
    const user = open()
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValueOnce(new Error('Denied'))
    await screen.findByText(/you have no tokens/i)
    await user.click(screen.getByRole('button', { name: 'Create token' }))
    await user.click(screen.getByRole('button', { name: 'Copy token' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/copy it manually/i)
    expect(screen.getByLabelText('New token')).toHaveValue(issued.token)
    expect(screen.getByLabelText('New token')).toHaveFocus()
  })

  it('keeps an unreadable issuance response out of the error message', async () => {
    mocked.createMcpToken.mockRejectedValueOnce(
      new SyntaxError('Unexpected content ' + issued.token),
    )
    const user = open()
    await screen.findByText(/you have no tokens/i)
    await user.click(screen.getByRole('button', { name: 'Create token' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(/could not create a token/i)
    expect(alert).not.toHaveTextContent(issued.token)
  })

  it('retains the one-time value when refreshing fails and supports retry', async () => {
    mocked.listMcpTokens
      .mockResolvedValueOnce([])
      .mockRejectedValueOnce(new Error())
      .mockResolvedValue([existing])
    const user = open()
    await screen.findByText(/you have no tokens/i)
    await user.click(screen.getByRole('button', { name: 'Create token' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/could not load your tokens/i)
    expect(screen.queryByText(/you have no tokens/i)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('button', { name: 'Revoke Token abcdef12' })).toBeEnabled()
    expect(screen.getByLabelText('New token')).toHaveValue(issued.token)
    expect(mocked.createMcpToken).toHaveBeenCalledTimes(1)
  })

  it('reports a failed revoke and keeps the token listed', async () => {
    mocked.listMcpTokens.mockResolvedValue([existing])
    mocked.revokeMcpToken.mockRejectedValue(new Error('Could not revoke the token.'))
    const user = open()
    await user.click(await screen.findByRole('button', { name: 'Revoke Token abcdef12' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not revoke the token.')
    expect(screen.getByText('Token abcdef12')).toBeInTheDocument()
  })
})

it('opens Claude with Read consent and keeps the separate personal draft flow explicit', async () => {
  const server = 'https://assistant.example.test/mcp'
  mocked.oauthEndpoints.mockResolvedValue({ 'chatgpt-web': null, 'claude-web': server })
  mocked.listMcpTokens.mockResolvedValue([{ ...existing, client: 'Claude', access: 'read' }])
  const user = open()
  const tab = (name: string) => user.click(screen.getByRole('tab', { name }))
  await tab('Claude web')
  expect(await screen.findByText(server)).toBeVisible()
  expect(screen.getByText(/choose OAuth/i)).toBeVisible()
  expect(screen.getByText(/Claude’s OAuth client/)).toBeVisible()
  await user.click(screen.getByText(/Trouble connecting/))
  expect(screen.getByText(/browser profiles/)).toBeVisible()
  expect(screen.getByRole('button', { name: 'Revoke Claude abcdef12' })).toBeEnabled()
  expect(screen.queryByRole('button', { name: 'Create token' })).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Copy endpoint' }))
  expect(await navigator.clipboard.readText()).toBe(server)
  await user.click(screen.getByRole('button', { name: 'Use a personal token' }))
  await user.click(screen.getByRole('radio', { name: /create private Reports/i }))
  expect(screen.getByText(/^EtchBI Acme Draft/)).toBeVisible()
  expect(screen.getByText(/API key.*Bearer/)).toBeVisible()
  expect(screen.getByText(server)).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Use EtchBI sign-in' }))
  expect(screen.getByText(/^EtchBI Acme Read/)).toBeVisible()
  expect(mocked.createMcpToken).not.toHaveBeenCalled()
  await tab('ChatGPT web')
  expect(screen.queryByText(server)).toBeNull()
  expect(screen.queryByText(/choose OAuth/)).toBeNull()
  await tab('Claude Code')
  expect(screen.getByText(endpoint)).toBeVisible()
})

it('offers to retry an unavailable sign-in check without steering people to a token', async () => {
  mocked.oauthEndpoints.mockRejectedValueOnce(new Error('Offline'))
  const user = open()
  await user.click(screen.getByRole('tab', { name: 'Claude web' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not check sign-in')
  expect(screen.queryByRole('button', { name: 'Create token' })).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Check again' }))
  expect(await screen.findByRole('button', { name: 'Create token' })).toBeEnabled()
})

it('keeps the Viewer on Read sign-in when Claude supports it', async () => {
  mocked.oauthEndpoints.mockResolvedValue({
    'chatgpt-web': null,
    'claude-web': 'https://assistant.example.test/mcp',
  })
  const user = open('viewer')
  await user.click(screen.getByRole('tab', { name: 'Claude web' }))
  expect(await screen.findByText(/choose OAuth/)).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Use a personal token' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Create token' })).toBeNull()
})
