import { useEffect, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { EtchBILogo } from '@/components/EtchBILogo'
import { Button } from '@/components/ui/button'
import { routePath } from '@/lib/routePolicy'
import type { AuthSession } from './api'
import { decide, review, type Permission } from './assistantConsent'

export function AssistantConsentPage({ session }: { session: AuthSession | null }) {
  const { hash } = useLocation()
  return (
    <main className="auth-page">
      <section className="auth-surface grid min-w-0 gap-4 [overflow-wrap:anywhere]">
        <EtchBILogo />
        {session && hash ? (
          <Approval
            key={`${session.workspace_id}/${session.user_id}/${hash}`}
            session={session}
            request={hash.slice(1)}
          />
        ) : (
          <Unavailable />
        )}
      </section>
    </main>
  )
}

function Unavailable() {
  return (
    <>
      <h1 className="auth-heading">Connection unavailable</h1>
      <p role="alert" className="auth-supporting-copy">
        This request may have expired or the active workspace changed. Start a new connection in
        your assistant.
      </p>
      <Link to={routePath('datasets')} className="underline underline-offset-2">
        Back to datasets
      </Link>
    </>
  )
}

function Approval({ session, request }: { session: AuthSession; request: string }) {
  const [permission, setPermission] = useState<Permission>()
  const [failed, setFailed] = useState(false)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let live = true
    review(session, request).then(
      (result) => {
        if (live) setPermission(result)
      },
      () => {
        if (live) setFailed(true)
      },
    )
    return () => {
      live = false
    }
  }, [session, request])

  if (failed) return <Unavailable />
  if (!permission) return <p role="status">Checking the connection…</p>
  const { client, workspace, email, resource, days } = permission

  async function answer(allow: boolean) {
    setBusy(true)
    try {
      await decide(session, request, { client, resource }, allow)
    } catch {
      setFailed(true)
    }
  }

  return (
    <>
      <h1 className="auth-heading">Connect {client}?</h1>
      <div>
        <p className="font-semibold">{workspace}</p>
        <p className="auth-supporting-copy">{email}</p>
      </div>
      <div className="grid gap-2 border-y border-rule py-4 text-[length:var(--text-ui)]">
        <p className="font-semibold">Read saved work only</p>
        <p>
          {client} can see your Dataset definitions, search saved work and read current figures from
          Kept Answers and published Reports you can access.
        </p>
        <p>It cannot run new analyses, save Reports, publish or share.</p>
        <p className="text-muted">
          Access lasts up to {days} days. Revoke it sooner in Connect an assistant.
        </p>
      </div>
      <p className="auth-supporting-copy">
        Continue only if you requested this connection and recognize the server.
      </p>
      <p className="font-mono text-[length:var(--text-small)]">{resource}</p>
      <div className="flex flex-wrap justify-end gap-2">
        <Button variant="outline" disabled={busy} onClick={() => void answer(false)}>
          Cancel
        </Button>
        <Button disabled={busy} onClick={() => void answer(true)}>
          Allow read access
        </Button>
      </div>
    </>
  )
}
