import { Check, Copy } from 'lucide-react'
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type MutableRefObject } from 'react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import './shareDialog.css'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  createDashboardShareLink,
  DashboardsApiError,
  getDashboardShares,
  grantDashboardViewer,
  revokeDashboardShareLink,
  revokeDashboardViewer,
  type DashboardShareLink,
  type DashboardShareViewer,
  type DashboardVisibility,
  type HydratedDashboard,
  updateDashboardVisibility,
} from '@/features/dashboards/api'
import { linkReminder, reportAudience } from '@/features/dashboards/lib/reportAudience'

interface ShareDialogProps {
  open: boolean
  workspaceId: string
  dashboard: HydratedDashboard | null
  onOpenChange: (open: boolean) => void
  onUpdated: (dashboard: HydratedDashboard) => void
}

const VISIBILITY_OPTIONS: Array<{
  value: DashboardVisibility
  label: string
  description: string
}> = [
  {
    value: 'private',
    label: 'Private',
    description: 'Only the creator and admins can edit. Named viewers can read the published report.',
  },
  {
    value: 'dataset',
    label: 'Dataset members',
    description: 'Members with Dataset access can edit. Viewers can read the published report.',
  },
]

/** Who a share link opens for. A link never admits anyone outside the Workspace:
 * it opens for signed-in members only (ADR 0011). */
const SHARE_LINK_HELP =
  'Anyone in your workspace with the link can view the published report.'

type PendingWrites = MutableRefObject<Map<Promise<unknown>, string>>

export function ShareDialog(props: ShareDialogProps) {
  const { dashboard, open, workspaceId, onUpdated } = props
  const pending = useRef(new Map<Promise<unknown>, string>())
  const scope = dashboard ? `${workspaceId}/${dashboard.id}` : null
  const active = useRef(dashboard)
  useLayoutEffect(() => {
    active.current = dashboard
    return () => { active.current = null }
  }, [dashboard])

  if (!open || !dashboard || !scope) return null
  // Only the Report itself outlives a dismissal. Never carry receipts,
  // errors, pending buttons or a one-time link into another opening.
  return (
    <ShareEditor
      key={scope}
      {...props}
      dashboard={dashboard}
      scope={scope}
      pending={pending}
      onUpdated={(updated) => {
        const current = active.current
        if (current?.id === updated.id && current.workspace_id === updated.workspace_id
          && current.version <= updated.version) onUpdated(updated)
      }}
    />
  )
}

function ShareEditor({
  workspaceId, dashboard, onOpenChange, onUpdated, pending, scope,
}: ShareDialogProps & { dashboard: HydratedDashboard; pending: PendingWrites; scope: string }) {
  const { id: dashboardId, visibility: currentVisibility } = dashboard
  const [choice, setSelectedVisibility] = useState<DashboardVisibility | null>(null)
  const selectedVisibility = choice ?? currentVisibility
  const [isSaving, setIsSaving] = useState(false)
  const [members, setMembers] = useState<DashboardShareViewer[] | null>(null)
  const [links, setLinks] = useState<DashboardShareLink[] | null>(null)
  const [grantNotice, setGrantNotice] = useState<string | null>(null)
  const [pendingMemberId, setPendingMemberId] = useState<string | null>(null)
  const [pendingLinkId, setPendingLinkId] = useState<string | null>(null)
  const [isCreatingLink, setIsCreatingLink] = useState(false)
  const [copiedLinkId, setCopiedLinkId] = useState<string | null>(null)
  const copyResetTimerRef = useRef<number | null>(null)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [loadAttempt, setLoadAttempt] = useState(0)
  const active = useRef(false)

  // A request can commit on the server after Escape. A new opening for
  // that same Report must read its audience after the write has settled.
  async function write<T>(request: Promise<T>): Promise<T> {
    pending.current.set(request, scope)
    try {
      return await request
    } finally {
      pending.current.delete(request)
    }
  }

  useEffect(() => {
    let cancelled = false
    const prior = Array.from(pending.current)
      .filter(([, key]) => key === scope)
      .map(([request]) => request)
    async function load() {
      if (prior.length) await Promise.allSettled(prior)
      if (cancelled) return
      try {
        const response = await getDashboardShares(workspaceId, dashboardId)
        if (!cancelled) {
          setMembers(response.viewers)
          setLinks(response.links)
        }
      } catch (error) {
        if (!cancelled) {
          setErrorMessage(
            error instanceof DashboardsApiError
              ? `Could not load sharing details. (${error.status})`
              : 'Could not load sharing details.',
          )
        }
      }
    }
    void load()
    return () => { cancelled = true }
  }, [dashboardId, workspaceId, loadAttempt, pending, scope])

  useLayoutEffect(() => {
    active.current = true
    return () => {
      active.current = false
      if (copyResetTimerRef.current !== null) window.clearTimeout(copyResetTimerRef.current)
    }
  }, [])

  const published = Boolean(dashboard.published_version)
  const reminder = linkReminder(published ? links?.length ?? 0 : 0)
  const hasChanges = selectedVisibility !== currentVisibility
  // The creator already has access — offering them "Grant view" on their own
  // report is noise, not a real choice.
  const grantableMembers = useMemo(
    () => members?.filter((member) => member.id !== dashboard.created_by) ?? null,
    [members, dashboard.created_by],
  )

  async function handleSave() {
    if (!hasChanges) {
      onOpenChange(false)
      return
    }

    setIsSaving(true)
    setErrorMessage(null)
    try {
      const updated = await write(updateDashboardVisibility(workspaceId, dashboardId, {
        visibility: selectedVisibility,
      }))
      onUpdated(updated)
      if (active.current) onOpenChange(false)
    } catch (error) {
      setErrorMessage(
        error instanceof DashboardsApiError
          ? `Could not update sharing. (${error.status})`
          : 'Could not update sharing.',
      )
    } finally {
      setIsSaving(false)
    }
  }

  async function handleCreateLink() {
    setIsCreatingLink(true)
    setErrorMessage(null)
    try {
      const created = await write(createDashboardShareLink(workspaceId, dashboardId))
      setLinks((current) => [created, ...(current ?? [])])
    } catch (error) {
      setErrorMessage(
        error instanceof DashboardsApiError
          ? `Could not create share link. (${error.status})`
          : 'Could not create share link.',
      )
    } finally {
      setIsCreatingLink(false)
    }
  }

  async function handleCopyLink(link: DashboardShareLink) {
    if (!link.share_url) {
      return
    }
    try {
      await navigator.clipboard.writeText(link.share_url)
    } catch {
      setErrorMessage('Could not copy the link. Select it and copy it by hand.')
      return
    }
    if (!active.current) return
    setCopiedLinkId(link.id)
    if (copyResetTimerRef.current !== null) {
      window.clearTimeout(copyResetTimerRef.current)
    }
    copyResetTimerRef.current = window.setTimeout(() => {
      setCopiedLinkId(null)
      copyResetTimerRef.current = null
    }, 1_200)
  }

  async function handleRevokeLink(link: DashboardShareLink) {
    if (links === null) {
      return
    }

    setPendingLinkId(link.id)
    setErrorMessage(null)
    try {
      await write(revokeDashboardShareLink(workspaceId, dashboardId, link.id))
      setLinks((current) => current?.filter((candidate) => candidate.id !== link.id) ?? current)
    } catch (error) {
      setErrorMessage(
        error instanceof DashboardsApiError
          ? `Could not revoke share link. (${error.status})`
          : 'Could not revoke share link.',
      )
    } finally {
      setPendingLinkId(null)
    }
  }

  async function handleToggleViewer(member: DashboardShareViewer) {
    if (members === null) {
      return
    }

    setPendingMemberId(member.id)
    setErrorMessage(null)
    setGrantNotice(null)
    try {
      if (member.has_viewer_grant) {
        await write(revokeDashboardViewer(workspaceId, dashboardId, member.id))
        setMembers((current) =>
          current?.flatMap((person) => {
            if (person.id !== member.id) return [person]
            if (person.has_dataset_access === false) return []
            return [{ ...person, has_viewer_grant: false }]
          }) ?? null,
        )
        setGrantNotice(`Removed the named grant for ${member.display_name}.`)
      } else {
        const updated = await write(grantDashboardViewer(workspaceId, dashboardId, member.id))
        setMembers((current) =>
          current?.map((person) => (person.id === member.id ? updated : person)) ?? null,
        )
        setGrantNotice(`Added a named grant for ${member.display_name}.`)
      }
    } catch (error) {
      setErrorMessage(
        error instanceof DashboardsApiError
          ? `Could not update viewer grants. (${error.status})`
          : 'Could not update viewer grants.',
      )
    } finally {
      setPendingMemberId(null)
    }
  }

  if (members === null && errorMessage) {
    return (
      <Dialog open onOpenChange={onOpenChange}>
        <DialogContent className="report-dialog report-share-dialog sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>Share report</DialogTitle>
            <DialogDescription>{errorMessage}</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              Close
            </Button>
            <Button
              type="button"
              onClick={() => {
                setErrorMessage(null)
                setLoadAttempt((attempt) => attempt + 1)
              }}
            >
              Try again
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    )
  }

  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent className="report-dialog report-share-dialog sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Share report</DialogTitle>
          <DialogDescription>
            Choose who can edit the draft and who can read the published report.
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-3">
          <div className="grid gap-2" role="radiogroup" aria-label="Dashboard visibility">
            {VISIBILITY_OPTIONS.map((option) => {
              const checked = selectedVisibility === option.value
              return (
                <label
                  key={option.value}
                  className={
                    checked
                      ? 'share-option is-selected grid gap-1 p-4'
                      : 'share-option grid gap-1 p-4'
                  }
                >
                  <span className="flex items-center gap-3 text-sm font-medium text-[var(--ink)]">
                    <input
                      type="radio"
                      name="dashboard-visibility"
                      value={option.value}
                      disabled={isSaving || members === null}
                      checked={checked}
                      onChange={() => setSelectedVisibility(option.value)}
                    />
                    {option.label}
                  </span>
                  <span className="pl-6 text-sm text-[var(--ink-soft)]">{option.description}</span>
                </label>
              )
            })}
          </div>

          {reminder && (
            <p role="status" className="share-note px-4 pt-3 text-sm text-[var(--ink)]">
              {reminder}
            </p>
          )}

          {hasChanges ? (
            <div className="share-note px-4 py-3 text-sm text-[var(--ink-soft)]">
              Save changes to apply the selected audience.
            </div>
          ) : null}

          {errorMessage ? (
            <div className="rounded-[var(--radius)] border border-[var(--negative)] bg-[var(--negative-tint)] px-4 py-3 text-sm text-[var(--ink)]">
              {errorMessage}
            </div>
          ) : null}

          <section className="share-section grid gap-3 p-4">
            <div className="grid gap-1">
              <p className="text-sm font-medium text-[var(--ink)]">Viewer grants</p>
              <p className="text-sm text-[var(--ink-soft)]">
                Named viewers need Dataset access. Grants apply immediately and leave existing editing rights unchanged.
              </p>
              {!dashboard.published_version ? (
                <p className="text-sm text-[var(--ink-soft)]">
                  Publish the report before named viewers can open it.
                </p>
              ) : null}
            </div>

            {grantNotice && (
              <p role="status" className="text-sm text-[var(--ink)]">{grantNotice}</p>
            )}
            {grantableMembers === null ? (
              <div className="share-row px-4 py-3 text-sm text-[var(--ink-soft)]">
                Loading workspace members...
              </div>
            ) : grantableMembers.length === 0 ? (
              <div className="share-row px-4 py-3 text-sm text-[var(--ink-soft)]">
                No one else is available for a named grant. An Admin can give people access in Dataset settings.
              </div>
            ) : (
              <div className="grid gap-3">
                {grantableMembers.map((member) => {
                  const isPending = pendingMemberId === member.id
                  const access = reportAudience(
                    member,
                    { visibility: currentVisibility, published, hasLiveLink: Boolean(reminder) },
                    selectedVisibility,
                  )
                  return (
                    <div
                      key={member.id}
                      role="group"
                      aria-label={member.display_name}
                      className="share-row flex flex-wrap items-center justify-between gap-4 px-4 py-3"
                    >
                      <div className="grid gap-1">
                        <p className="text-sm font-medium text-[var(--ink)]">{member.display_name}</p>
                        <p className="text-sm text-[var(--ink-soft)]">
                          {member.email} · {member.role}
                        </p>
                        <p className="text-sm text-[var(--ink)]">{access.now}</p>
                        {access.afterSave && (
                          <p className="text-sm text-[var(--ink-soft)]">
                            After saving · {access.afterSave}
                          </p>
                        )}
                      </div>
                      <Button
                        type="button"
                        disabled={pendingMemberId !== null}
                        variant={member.has_viewer_grant ? 'outline' : 'default'}
                        onClick={() => void handleToggleViewer(member)}
                      >
                        {isPending
                          ? 'Saving...'
                          : member.has_viewer_grant
                            ? 'Remove grant'
                            : 'Grant view'}
                      </Button>
                    </div>
                  )
                })}
              </div>
            )}
          </section>

          <section className="share-section grid gap-3 p-4">
            <div className="flex flex-col items-start justify-between gap-4 sm:flex-row sm:items-center">
              <div className="grid gap-1">
                <p className="text-sm font-medium text-[var(--ink)]">Share link</p>
                <p className="text-sm text-[var(--ink-soft)]">{SHARE_LINK_HELP}</p>
              </div>
              {published && links !== null ? (
                <Button
                  type="button"
                  variant="outline"
                  className="shrink-0"
                  disabled={isCreatingLink}
                  onClick={() => void handleCreateLink()}
                >
                  {isCreatingLink ? 'Creating...' : 'Create link'}
                </Button>
              ) : null}
            </div>

            {!dashboard.published_version ? (
              <div className="share-row px-4 py-3 text-sm text-[var(--ink-soft)]">
                Publish the report to create a share link.
              </div>
            ) : links === null ? (
              <div className="share-row px-4 py-3 text-sm text-[var(--ink-soft)]">
                Loading share links...
              </div>
            ) : links.length === 0 ? (
              <div className="share-row px-4 py-3 text-sm text-[var(--ink-soft)]">
                No live share links yet.
              </div>
            ) : (
              <div className="grid gap-3">
                {links.map((link) => {
                  const isPending = pendingLinkId === link.id
                  const isCopied = copiedLinkId === link.id
                  const shareUrl = link.share_url
                  return (
                    <div
                      key={link.id}
                      className="share-row grid gap-3 px-4 py-3"
                    >
                      <div className="grid gap-1">
                        <p className="text-sm font-medium text-[var(--ink)]">
                          Link created {new Date(link.created_at).toLocaleString()}
                        </p>
                        {shareUrl ? (
                          <Input
                            aria-label={`Share URL ${link.id}`}
                            className="h-10 min-w-0 rounded-[var(--radius)] border border-input bg-[var(--raised)] px-3 py-2 text-sm"
                            readOnly
                            value={shareUrl}
                          />
                        ) : (
                          <p className="text-sm text-[var(--ink-soft)]">Token hidden after creation.</p>
                        )}
                      </div>
                      <div className="flex flex-wrap items-center justify-end gap-2">
                        {shareUrl ? (
                          <Button
                            type="button"
                            variant="outline"
                            aria-live="polite"
                            onClick={() => void handleCopyLink(link)}
                          >
                            {isCopied ? (
                              <>
                                <Check aria-hidden="true" />
                                Copied
                              </>
                            ) : (
                              <>
                                <Copy aria-hidden="true" />
                                Copy link
                              </>
                            )}
                          </Button>
                        ) : null}
                        <Button
                          type="button"
                          disabled={pendingLinkId !== null}
                          variant="outline"
                          onClick={() => void handleRevokeLink(link)}
                        >
                          {isPending ? 'Revoking...' : 'Revoke'}
                        </Button>
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </section>
        </div>

        <DialogFooter>
          {hasChanges && (
            <Button
              type="button"
              variant="ghost"
              disabled={isSaving}
              onClick={() => setSelectedVisibility(null)}
            >
              Discard audience change
            </Button>
          )}
          <Button type="button" disabled={isSaving || members === null} onClick={() => void handleSave()}>
            {isSaving ? 'Saving...' : hasChanges ? 'Save changes' : 'Done'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
