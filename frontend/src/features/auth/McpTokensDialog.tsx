import { useEffect, useId, useRef, useState } from 'react'
import { Check, Copy, ExternalLink } from 'lucide-react'

import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { AuthApiError } from '@/features/auth/api'
import {
  ASSISTANTS,
  CHATGPT_WEB,
  CLAUDE_WEB,
  assistantSetup,
  connectionTarget,
  type Assistant,
  type ConnectionAccount,
} from '@/features/auth/assistantSetup'
import {
  createMcpToken,
  listMcpTokens,
  oauthEndpoints,
  revokeMcpToken,
  type IssuedMcpToken,
  type OAuthEndpoints,
} from '@/features/auth/mcpTokensApi'
import {
  ACCESS_LABELS,
  describeTokens,
  issuedAfterRevoke,
  tokenAccessOptions,
  withoutToken,
  type McpAccess,
  type McpTokenInfo,
} from '@/features/auth/mcpTokensIndex'
import { useCapabilities } from '@/lib/useCapabilities'

type CopyTarget = 'endpoint' | 'command' | 'token' | 'name'

function CopyRow({
  kind,
  value,
  describedBy,
}: {
  kind: CopyTarget
  value: string
  describedBy?: string
}) {
  const [result, setResult] = useState<'copied' | 'failed' | null>(null)
  const endpoint = kind === 'endpoint' ? new URL(value) : null
  const token = useRef<HTMLInputElement>(null)
  const copyButton = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    // Announce the action and the one-time warning without reading the secret aloud.
    if (kind === 'token') copyButton.current?.focus()
  }, [kind])

  useEffect(() => {
    if (result !== 'copied') return
    const timer = setTimeout(() => setResult(null), 2500)
    return () => clearTimeout(timer)
  }, [result])

  async function copy() {
    try {
      await navigator.clipboard.writeText(value)
      setResult('copied')
    } catch {
      setResult('failed')
      token.current?.focus()
      token.current?.select()
    }
  }

  return (
    <div>
      <div className="flex min-w-0 items-center gap-2">
        {kind === 'token' ? (
          <Input
            aria-label="New token"
            ref={token}
            readOnly
            autoComplete="off"
            spellCheck={false}
            value={value}
            onFocus={(event) => event.target.select()}
            className="min-w-0 font-mono"
          />
        ) : (
          <code className="min-w-0 flex-1 select-all font-mono text-[length:var(--text-small)] text-ink [overflow-wrap:anywhere]">
            {endpoint ? (
              <>
                {endpoint.origin}
                <wbr />
                {endpoint.pathname}
              </>
            ) : (
              value
            )}
          </code>
        )}
        <Button
          ref={copyButton}
          type="button"
          variant={kind === 'token' ? 'default' : 'ghost'}
          size="sm"
          aria-label={`Copy ${kind}`}
          aria-describedby={describedBy}
          title={`Copy ${kind}`}
          onClick={() => void copy()}
        >
          {result === 'copied' ? <Check aria-hidden /> : <Copy aria-hidden />}
          <span aria-live="polite" className={kind === 'command' ? 'sr-only' : undefined}>
            {result === 'copied' ? (
              'Copied'
            ) : (
              <>
                Copy<span className="hidden sm:inline"> {kind}</span>
              </>
            )}
          </span>
        </Button>
      </div>
      {result === 'failed' && (
        <p role="alert" className="text-negative">
          Could not copy. Select the {kind} and copy it manually.
        </p>
      )}
    </div>
  )
}

function AssistantGuide({
  name,
  target,
  web,
  setup,
}: {
  name: string
  target: ReturnType<typeof connectionTarget>
  web: boolean
  setup: ReturnType<typeof assistantSetup>
}) {
  return (
    <div className="grid min-w-0 grid-cols-1 gap-3 [overflow-wrap:anywhere]">
      {web && (
        <div>
          <p className="font-semibold">Suggested connection name</p>
          <CopyRow kind="name" value={target.label} key={target.label} />
        </div>
      )}
      <div>
        <p className="font-semibold">{web ? 'Server URL' : 'MCP endpoint'}</p>
        {(!web || (!target.local && target.https)) && (
          <CopyRow kind="endpoint" value={target.endpoint} />
        )}
        <p className="text-[length:var(--text-small)] text-muted">{setup.tip}</p>
      </div>
      <ol className="grid list-decimal gap-2 pl-5 text-ink-soft marker:text-muted">
        {setup.steps.map(({ text, command }) => (
          <li key={text} className="pl-1">
            {text}
            {command && (
              <div className="mt-2 border border-rule px-2 py-1">
                <CopyRow kind="command" value={command} />
              </div>
            )}
          </li>
        ))}
      </ol>
      <p aria-live="polite">{target.scope}</p>
      {setup.recovery && (
        <details className="text-ink-soft">
          <summary className="cursor-pointer text-ink">Trouble connecting?</summary>
          <p className="mt-1">{setup.recovery}</p>
        </details>
      )}
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p>Try asking “{target.question}”</p>
        <a
          className="inline-flex items-center gap-1 text-ink underline underline-offset-2"
          href={setup.help}
          target="_blank"
          rel="noreferrer"
        >
          {name} guide <ExternalLink aria-hidden />
        </a>
      </div>
    </div>
  )
}

interface McpTokensDialogProps extends ConnectionAccount {
  close: () => void
  restoreFocus: () => void
}

export function McpTokensDialog({ close, restoreFocus, ...account }: McpTokensDialogProps) {
  const fieldId = useId()
  const { hasCapability } = useCapabilities()
  const options = tokenAccessOptions(hasCapability)
  const [access, setAccess] = useState<McpAccess>('read')
  const [issued, setIssued] = useState<IssuedMcpToken | null>(null)
  const localTarget = connectionTarget(window.location.origin, account, issued?.access ?? access)
  const [assistant, setAssistant] = useState<Assistant>(localTarget.initialAssistant)
  const [endpoints, setEndpoints] = useState<OAuthEndpoints | null>()
  const [personal, setPersonal] = useState(false)
  const web = assistant === CHATGPT_WEB || assistant === CLAUDE_WEB
  const endpoint = web ? endpoints?.[assistant] : null
  const signIn = Boolean(endpoint) && !personal
  const target = endpoint
    ? connectionTarget(endpoint, account, signIn ? 'read' : (issued?.access ?? access))
    : localTarget
  const setup = assistantSetup(assistant, target, signIn)
  const ready = !web || Boolean(endpoints)
  const [tokens, setTokens] = useState<McpTokenInfo[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [listError, setListError] = useState(false)

  useEffect(() => {
    if (endpoints !== undefined) return
    let active = true
    oauthEndpoints().then(
      (value) => {
        if (active) setEndpoints(value)
      },
      () => {
        if (active) setEndpoints(null)
      },
    )
    return () => {
      active = false
    }
  }, [endpoints])

  useEffect(() => {
    if (!loading) return
    let active = true
    listMcpTokens()
      .then((rows) => {
        if (active) {
          setTokens(rows)
          setListError(false)
        }
      })
      .catch(() => {
        if (active) setListError(true)
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [loading])

  async function create() {
    setBusy(true)
    setError(null)
    try {
      const token = await createMcpToken(access)
      setIssued({ ...token, access: token.access ?? 'read' })
      setAccess('read')
      setLoading(true)
    } catch (cause) {
      setError(cause instanceof AuthApiError ? cause.message : 'Could not create a token.')
    } finally {
      setBusy(false)
    }
  }

  async function revoke(id: string) {
    setBusy(true)
    setError(null)
    try {
      await revokeMcpToken(id)
      setTokens((rows) => withoutToken(rows, id))
      setIssued((current) => issuedAfterRevoke(current, id))
    } catch {
      setError('Could not revoke the token.')
    } finally {
      setBusy(false)
    }
  }

  function changeAssistant(next: string, useToken = false) {
    setAssistant(next as Assistant)
    setPersonal(useToken)
    setAccess('read')
    setIssued(null)
    setError(null)
  }

  const rows = describeTokens(tokens, new Date())

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) close()
      }}
    >
      <DialogContent
        className="max-h-[calc(100dvh-1rem)] w-[calc(100%-1rem)] grid-cols-1 overflow-y-auto p-4 text-[length:var(--text-ui)] sm:max-w-2xl sm:p-6"
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          restoreFocus()
        }}
      >
        <DialogHeader className="pr-6 text-left">
          <DialogTitle className="text-[length:var(--text-title)] font-extrabold">
            Connect an assistant
          </DialogTitle>
          <DialogDescription className="[overflow-wrap:anywhere]">
            Choose an assistant approved to use data from {account.workspaceName}.
          </DialogDescription>
        </DialogHeader>

        <Tabs value={assistant} onValueChange={changeAssistant} activationMode="manual">
          <TabsList
            aria-label="Assistant"
            className="grid grid-cols-2 sm:grid-cols-[1fr_1fr_auto_1fr_auto] sm:gap-x-3"
          >
            {Object.entries(ASSISTANTS).map(([id, name]) => (
              <TabsTrigger key={id} value={id} disabled={busy} className="justify-center px-1">
                {name}
              </TabsTrigger>
            ))}
          </TabsList>
          {Object.entries(ASSISTANTS).map(([id, name]) => (
            <TabsContent key={id} value={id} className="mt-3">
              {id === assistant && !ready && endpoints === undefined && (
                <p role="status">Checking sign-in options…</p>
              )}
              {id === assistant && !ready && endpoints === null && (
                <div className="grid justify-items-start gap-2">
                  <p role="alert">Could not check sign-in options for {name}.</p>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => setEndpoints(undefined)}
                  >
                    Check again
                  </Button>
                </div>
              )}
              {id === assistant && ready && (
                <AssistantGuide name={name} target={target} web={web} setup={setup} />
              )}
            </TabsContent>
          ))}
        </Tabs>

        {assistant === CLAUDE_WEB && endpoint && options.length > 1 && !issued && (
          <div className="flex flex-wrap items-center gap-2">
            <p className="min-w-44 flex-1 text-ink-soft">
              {personal
                ? 'Use a token only if your admin approves it for this server.'
                : 'Personal tokens offer other access levels for eligible editors.'}
            </p>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={busy}
              onClick={() => changeAssistant(assistant, !personal)}
            >
              {personal ? 'Use EtchBI sign-in' : 'Use a personal token'}
            </Button>
          </div>
        )}

        {setup.usesToken && ready && (
          <section className="grid gap-2 border-t border-rule pt-3" aria-label="Personal token">
            {issued ? (
              <>
                <p className="font-semibold">New token</p>
                <CopyRow kind="token" value={issued.token} describedBy={fieldId} />
                <p id={fieldId} className="text-[length:var(--text-small)] text-muted">
                  Shown only once. Copy it before closing or switching assistants. Keep it out of
                  chats and shared settings.
                </p>
              </>
            ) : (
              <>
                <fieldset disabled={busy} aria-describedby={fieldId}>
                  <legend className="mb-1 font-semibold">Token access</legend>
                  {options.map((option) => (
                    <label
                      key={option}
                      className="flex min-h-10 cursor-pointer items-center gap-2 sm:min-h-8"
                    >
                      <input
                        type="radio"
                        name="access"
                        value={option}
                        className="accent-ink"
                        checked={option === access}
                        onChange={() => setAccess(option)}
                      />
                      {ACCESS_LABELS[option]}
                    </label>
                  ))}
                </fieldset>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p
                    id={fieldId}
                    className="min-w-48 flex-1 text-[length:var(--text-small)] text-muted"
                  >
                    {options.length === 1
                      ? 'You can read Kept Answers and published Reports you have access to.'
                      : 'All options include saved work you can read. Analysis and private Reports require chat access to each Dataset.'}
                  </p>
                  <Button type="button" disabled={busy || loading} onClick={() => void create()}>
                    Create token
                  </Button>
                </div>
              </>
            )}
          </section>
        )}

        {error && (
          <p role="alert" className="text-negative">
            {error}
          </p>
        )}

        <section aria-label="Your tokens" className="grid gap-1 border-t border-rule pt-3">
          <p className="font-semibold">Your tokens</p>
          {rows.length > 0 && (
            <p className="text-[length:var(--text-small)] text-muted">
              To change access, revoke the old connection, reconnect and refresh the tools in your
              assistant.
            </p>
          )}
          {loading ? (
            <p role="status" className="text-muted">
              Loading tokens…
            </p>
          ) : listError ? (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p role="alert" className="text-negative">
                Could not load your tokens.
              </p>
              <Button type="button" variant="outline" size="sm" onClick={() => setLoading(true)}>
                Try again
              </Button>
            </div>
          ) : rows.length === 0 ? (
            <p className="text-muted">You have no tokens in this workspace.</p>
          ) : (
            <ul className="divide-y divide-rule sm:max-h-48 sm:overflow-y-auto">
              {rows.map((row) => (
                <li key={row.id} className="flex items-center justify-between gap-3 py-2">
                  <div>
                    <span className="font-medium">{row.label}</span>{' '}
                    <span className="text-[length:var(--text-small)] text-muted">
                      {row.created}
                    </span>
                    <p className="text-ink-soft">{row.access}</p>
                  </div>
                  <Button
                    type="button"
                    variant="destructive"
                    size="sm"
                    disabled={busy}
                    aria-label={`Revoke ${row.label}`}
                    onClick={() => void revoke(row.id)}
                  >
                    Revoke
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </section>

        <div className="flex justify-end">
          <Button type="button" variant="ghost" onClick={close}>
            Done
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
