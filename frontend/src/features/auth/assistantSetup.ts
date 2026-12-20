import type { McpAccess } from '@/features/auth/mcpTokensIndex'

export const CLAUDE_WEB = 'claude-web'
export const CHATGPT_WEB = 'chatgpt-web'
export const WEB_CLIENTS = ['ChatGPT', 'Claude'] as const
export const CALLBACKS: Record<(typeof WEB_CLIENTS)[number], string> = {
  ChatGPT: 'https://chatgpt.com/connector_platform_oauth_redirect',
  Claude: 'https://claude.ai/api/mcp/auth_callback',
}

// Radix uses the values in tab IDs, so keep display names separate.
export const ASSISTANTS = {
  [CLAUDE_WEB]: 'Claude web',
  [CHATGPT_WEB]: 'ChatGPT web',
  'claude-desktop': 'Claude Desktop',
  'claude-code': 'Claude Code',
  codex: 'Codex',
} as const
export type Assistant = keyof typeof ASSISTANTS

export interface ConnectionAccount {
  workspaceId: string
  userId: string
  workspaceName: string
}

const levels = {
  read: {
    name: 'Read',
    scope:
      'Read Kept Answers and published Reports. To create a Report, open EtchBI with editing access.',
    question: 'Which Reports can I open?',
  },
  analyze: {
    name: 'Query',
    scope: 'Ask new questions about your Datasets. Create Reports in EtchBI.',
    question: 'Which team handled the most orders last week?',
  },
  draft: {
    name: 'Draft',
    scope: 'Ask questions and save private Reports. Edit, publish or share them in EtchBI.',
    question: 'Which team handled the most orders last week? Save a private Report.',
  },
}

// A short, stable FNV-1a label for people with several connections. Never
// used for authentication or to decide what someone can read.
function reference(value: string) {
  let hash = 0x811c9dc5
  for (const byte of new TextEncoder().encode(value)) {
    hash = Math.imul(hash ^ byte, 0x01000193)
  }
  return (hash >>> 0).toString(16).padStart(8, '0')
}

export function connectionTarget(origin: string, account: ConnectionAccount, access: McpAccess) {
  const url = new URL(origin)
  const host = url.hostname.replace(/\.$/, '')
  const code = reference(JSON.stringify([url.origin, account.workspaceId, account.userId]))
  const title = account.workspaceName.replace(/[^\p{L}\p{M}\p{N}]+/gu, ' ').trim()
  const short = Array.from(title).slice(0, 20).join('').trim() || 'Workspace'
  // Web hosts prepend “Continue to” in a narrow button. Keep terminal
  // registrations and their secret variables stable.
  const webName = Array.from(short.normalize('NFC')).slice(0, 9).join('').trim()
  const slug =
    short
      .split(' ')[0]
      .normalize('NFKD')
      .toLowerCase()
      .replace(/[^a-z0-9]/g, '')
      .slice(0, 10) || 'team'
  const local =
    host === 'localhost' ||
    host.endsWith('.localhost') ||
    host === '[::1]' ||
    /^127\.\d+\.\d+\.\d+$/.test(host)
  return {
    label: `EtchBI ${webName} ${levels[access].name} ${code.slice(0, 4)}`,
    server: `etchbi-${slug}-${access}-${code}`,
    variable: `ETCHBI_MCP_TOKEN_${code.toUpperCase()}_${access.toUpperCase()}`,
    scope: levels[access].scope,
    question: levels[access].question,
    endpoint: `${url.origin}/mcp`,
    local,
    https: url.protocol === 'https:',
    initialAssistant: local ? 'claude-code' : 'claude-web',
  } as const
}

interface AssistantSetup {
  tip: string
  steps: { text: string; command?: string }[]
  usesToken: boolean
  help: string
  recovery?: string
}

export function assistantSetup(
  assistant: Assistant,
  { endpoint, local, https, variable, server }: ReturnType<typeof connectionTarget>,
  oauth = false,
): AssistantSetup {
  if (oauth && (assistant === CHATGPT_WEB || assistant === CLAUDE_WEB)) {
    const chatgpt = assistant === CHATGPT_WEB
    const host = chatgpt ? 'ChatGPT' : 'Claude'
    return {
      usesToken: false,
      tip: 'Sign in to EtchBI to read saved work. You can revoke access here at any time.',
      steps: [
        {
          text: chatgpt
            ? 'Look for your workspace’s plugin first. For a new one, choose Plugins → Add → Add custom MCP server and use the suggested name.'
            : 'Look for your workspace’s plugin first. For a new one, choose Plugins → Add → Add custom connector and use the suggested name.',
        },
        {
          text: chatgpt
            ? 'Enter the server URL and choose OAuth. Leave advanced settings unchanged. Select Create as a plugin.'
            : 'Enter the server URL and choose OAuth. Keep Claude’s OAuth client selected. Choose Add.',
        },
        {
          text: 'Confirm the account, workspace and Read access in EtchBI. Choose Try in chat and ask to see a published Report.',
        },
      ],
      recovery: `If ${host} cannot discover OAuth settings, check the address with your admin. If your session ends, sign in and reconnect. For two local installations, use separate hostnames or browser profiles.`,
      help: chatgpt
        ? 'https://developers.openai.com/api/docs/guides/custom-mcp-server'
        : 'https://claude.com/docs/connectors/custom/add-unlisted',
    }
  }
  if (assistant === CHATGPT_WEB) {
    return {
      usesToken: local || https,
      tip: local
        ? 'ChatGPT cannot reach this local address directly. Ask your admin for an approved HTTPS endpoint or a Secure MCP Tunnel.'
        : https
          ? 'Check that ChatGPT can reach this approved HTTPS endpoint.'
          : 'Reopen EtchBI at an approved HTTPS address before creating a token.',
      steps: [
        {
          text: 'Look for EtchBI in Plugins first. If you need to add it, choose Add custom MCP server. Access depends on your plan and workspace permissions.',
        },
        {
          text: 'For a private setup, enter the approved endpoint, choose API key and set the header to Bearer. If you only see OAuth, ask your admin to enable sign-in. Never choose anonymous access.',
        },
        {
          text: 'Enter just your token in the personal Connect dialog. Keep it out of shared settings and messages. Select only this plugin in a new chat.',
        },
      ],
      help: 'https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt',
    }
  }

  if (assistant === CLAUDE_WEB) {
    return {
      usesToken: local || https,
      tip: local
        ? 'Claude cannot reach this local address. Ask your admin for an approved HTTPS endpoint Claude can reach.'
        : https
          ? 'Check that this HTTPS endpoint is approved and reachable from Claude’s cloud.'
          : 'Reopen EtchBI at an approved HTTPS address that Claude can reach.',
      steps: [
        {
          text: 'In Claude, choose Plugins → Add → Add custom connector. Enter the approved HTTPS address, then use the suggested name.',
        },
        {
          text: 'For a personal connector, choose API key and send it as Authorization: Bearer. Paste only your EtchBI token. Never use a personal token in a shared connector.',
        },
        {
          text: 'Select Connect if prompted, then Try in chat. Check the name before allowing a switch.',
        },
      ],
      recovery:
        'If Claude cannot reach the server, ask your admin to check the address. If setup stops, revoke the unused token below. For an expired connection, replace the token in Claude.',
      help: 'https://claude.com/docs/connectors/custom/add-unlisted',
    }
  }

  if (assistant === 'claude-desktop') {
    const help = 'https://support.claude.com/'
    if (!local && !https) {
      return {
        usesToken: false,
        tip: 'Reopen EtchBI over HTTPS before sending a personal token across the network.',
        steps: [{ text: 'Ask your admin for the approved HTTPS address of this workspace.' }],
        help,
      }
    }
    return {
      usesToken: true,
      tip: 'For managed Claude Desktop. Run the command on the computer where you use Claude.',
      steps: [
        {
          text: 'Create a personal token below. Run this command and paste the token at the prompt.',
          command: 'etchbi mcp-token',
        },
        {
          text: 'In Claude Desktop, choose Setup → Connectors → + Add. Set Transport to Streamable HTTP, URL to the endpoint above and OAuth to None. In Headers helper script, paste the absolute path printed by the command (usually the full path to ~/.etchbi/mcp-headers.sh).',
        },
        {
          text: 'Choose Test connection. Set read-only tools to allow and write tools to ask, then select Apply Changes.',
        },
      ],
      help,
    }
  }

  const claude = assistant === 'claude-code'
  const help = claude
    ? 'https://code.claude.com/docs/en/mcp'
    : 'https://learn.chatgpt.com/docs/extend/mcp?surface=cli'
  if (!local && !https) {
    return {
      usesToken: false,
      tip: 'Reopen EtchBI over HTTPS before sending a personal token across the network.',
      steps: [{ text: 'Ask your admin for the approved HTTPS address of this workspace.' }],
      help,
    }
  }

  // Single quotes keep the variable reference literal in the shell. The client
  // reads its value at connection time. No secret is ever part of this command.
  const address = "'" + endpoint.replaceAll("'", "'\\''") + "'"
  return {
    usesToken: true,
    tip: local
      ? 'Run this on the same computer as EtchBI. Other computers need an approved HTTPS address.'
      : 'Check that your terminal can reach this approved HTTPS endpoint.',
    steps: [
      {
        text: `Sign in to ${claude ? 'Claude Code' : 'the Codex CLI'} and check that your workspace allows MCP servers.`,
      },
      {
        text: `Choose access below. Set ${variable} to your new token using a secret manager. Run this in Bash or Zsh.`,
        command: claude
          ? `claude mcp add --transport http ${server} ${address} --header 'Authorization: Bearer \${${variable}}'`
          : `codex mcp add ${server} --url ${address} --bearer-token-env-var ${variable}`,
      },
      {
        text: `Start ${claude ? 'Claude Code in the same project' : 'Codex'} there. Check /mcp for ${server}.`,
      },
    ],
    help,
  }
}
