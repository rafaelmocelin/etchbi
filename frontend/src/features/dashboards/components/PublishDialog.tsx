import { useCallback, useEffect, useState } from 'react'


import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import {
  DashboardsApiError,
  getPublishReadiness,
  publishReport,
  updateDashboard,
  type HydratedDashboard,
  type PublishReadiness,
} from '@/features/dashboards/api'
import {
  blockerGuidance,
  draftChangeLabels,
  isPublishDisabled,
  publishRefusalGuidance,
  recipeChangeSummary,
  sourceOutageAckCopy,
  titleAcceptanceDescription,
  titleAcceptancePrompt,
} from '@/features/dashboards/lib/publication'

interface PublishDialogProps {
  open: boolean
  workspaceId: string
  dashboardId: string
  onOpenChange: (open: boolean) => void
  /** Flushes any pending autosave (title/layout) so readiness and the publish
   * call itself both see the reader's latest edits, then resolves with the
   * dashboard's current version. */
  flushAutosave: () => Promise<number>
  /** `result_not_current` blocker's recoverable action: queues a refresh for
   * one tile's pin, using the existing tile/pin refresh client. */
  onRefreshTile: (tileId: string) => Promise<void>
  /** `invalid_artifact` blocker's recoverable action: selects the tile on the
   * canvas so the editor can open or remove it. */
  onSelectTile: (tileId: string) => void
  /** Called after "Use this title" accepts a title inline (REP-012 / UX
   * 8.1), so the page can sync its own title/version state without a full
   * reload — the dialog itself stays open and never navigates. */
  onTitleAccepted: (dashboard: HydratedDashboard) => void
  /** Called after a successful publish so the page can reload the dashboard
   * and show the new publication status. */
  onPublished: () => void
}

export function PublishDialog({
  open,
  workspaceId,
  dashboardId,
  onOpenChange,
  flushAutosave,
  onRefreshTile,
  onSelectTile,
  onTitleAccepted,
  onPublished,
}: PublishDialogProps) {
  const [readiness, setReadiness] = useState<PublishReadiness | null>(null)
  const [readinessLoading, setReadinessLoading] = useState(false)
  const [readinessError, setReadinessError] = useState<string | null>(null)
  const [acknowledgedGapKeys, setAcknowledgedGapKeys] = useState<Set<string>>(new Set())
  const [acknowledgeSourceOutage, setAcknowledgeSourceOutage] = useState(false)
  const [publishing, setPublishing] = useState(false)
  const [publishBanner, setPublishBanner] = useState<string | null>(null)
  const [refreshingTileId, setRefreshingTileId] = useState<string | null>(null)
  const [titleDraft, setTitleDraft] = useState('')
  const [titleSyncKey, setTitleSyncKey] = useState('')
  const [titleSaving, setTitleSaving] = useState(false)
  const [titleActionError, setTitleActionError] = useState<string | null>(null)

  const loadReadiness = useCallback(async () => {
    setReadinessLoading(true)
    setReadinessError(null)
    try {
      await flushAutosave()
      const next = await getPublishReadiness(workspaceId, dashboardId)
      setReadiness(next)
    } catch {
      setReadinessError('Could not check whether this report is ready to publish.')
    } finally {
      setReadinessLoading(false)
    }
  }, [flushAutosave, workspaceId, dashboardId])

  // Reset local acknowledgement state exactly once per open — a render-phase
  // sync (the same pattern `ShareDialog` uses) rather than an effect, since
  // this is adjusting THIS component's own state before the render commits,
  // not synchronizing with an external system.
  const [syncKey, setSyncKey] = useState('')
  const openKey = `${workspaceId}:${dashboardId}:${String(open)}`
  if (open && openKey !== syncKey) {
    setSyncKey(openKey)
    setAcknowledgedGapKeys(new Set())
    setAcknowledgeSourceOutage(false)
    setPublishBanner(null)
    setReadiness(null)
    setTitleDraft('')
    setTitleSyncKey('')
    setTitleActionError(null)
  }

  // The inline title-acceptance field's derived state, and a second
  // render-phase sync (same pattern as above) that seeds `titleDraft` from
  // it exactly once per readiness fetch — not on every keystroke, and not
  // clobbering what the reader is mid-typing when something else in this
  // component re-renders.
  const titlePrompt = readiness ? titleAcceptancePrompt(readiness) : null
  const titleSyncValue = readiness ? `${readiness.dashboard_version}:${readiness.title}` : ''
  if (titlePrompt && titleSyncValue !== titleSyncKey) {
    setTitleSyncKey(titleSyncValue)
    setTitleDraft(titlePrompt.value)
  }

  // The actual network fetch belongs in an effect — it is exactly the "sync
  // with an external system" case effects are for. Keyed on `open` (plus the
  // stable inputs), not on `openKey`, so it does not double-fire alongside
  // the render-phase reset above.
  useEffect(() => {
    if (!open) return
    void loadReadiness()
  }, [open, loadReadiness])

  async function handlePublish() {
    if (!readiness) return
    setPublishing(true)
    setPublishBanner(null)
    try {
      await publishReport(workspaceId, dashboardId, {
        expected_version: readiness.dashboard_version,
        acknowledged_gap_keys: [...acknowledgedGapKeys],
        acknowledge_source_outage: acknowledgeSourceOutage,
      })
      onOpenChange(false)
      onPublished()
    } catch (err) {
      const status = err instanceof DashboardsApiError ? err.status : 0
      const detail =
        err instanceof DashboardsApiError && err.code
          ? { code: err.code, message: err.message, tile_id: err.tileId }
          : null
      const guidance = publishRefusalGuidance(status, detail)
      setPublishBanner(guidance.message)
      // The draft moved out from under us — a stale blocker, a newly-missing
      // gap ack, another editor's concurrent save. Re-derive the true state
      // from the server rather than guessing which of ours is now wrong.
      await loadReadiness()
    } finally {
      setPublishing(false)
    }
  }

  /** "Use this title" — accepts `titleDraft` via the SAME editor update
   * client a manual title edit uses (REP-012 / UX 8.1). Flushes any pending
   * autosave first so the write lands on the latest version, then re-fetches
   * readiness; never closes the dialog or navigates. */
  async function handleUseThisTitle() {
    const trimmed = titleDraft.trim()
    if (!trimmed) return
    setTitleSaving(true)
    setTitleActionError(null)
    try {
      const latestVersion = await flushAutosave()
      const updated = await updateDashboard(workspaceId, dashboardId, {
        title: trimmed,
        expected_version: latestVersion,
      })
      onTitleAccepted(updated)
      await loadReadiness()
    } catch (err) {
      setTitleActionError(
        err instanceof DashboardsApiError && err.status === 409
          ? 'The draft changed — recheck and try again.'
          : 'Could not save the title. Try again.',
      )
    } finally {
      setTitleSaving(false)
    }
  }

  async function handleBlockerAction(blocker: PublishReadiness['blockers'][number]) {
    const guidance = blockerGuidance(blocker.code)
    if (guidance.actionKind === 'open-or-remove-artifact' && blocker.tile_id) {
      onSelectTile(blocker.tile_id)
      onOpenChange(false)
      return
    }
    if (guidance.actionKind === 'refresh-view' && blocker.tile_id) {
      setRefreshingTileId(blocker.tile_id)
      try {
        await onRefreshTile(blocker.tile_id)
        setPublishBanner('Refresh queued — check back in a moment, then try publishing again.')
      } finally {
        setRefreshingTileId(null)
      }
    }
  }

  const gaps = readiness?.gaps ?? []
  // title_required gets its own dedicated inline section below (REP-012 /
  // UX 8.1) rather than the generic blocker row + "Add a title" jump-out —
  // filtered out here so it never renders twice.
  const blockers = (readiness?.blockers ?? []).filter((blocker) => blocker.code !== 'title_required')
  const sourceOutageCopy = readiness ? sourceOutageAckCopy(readiness.source_outage) : null
  const changeLabels = readiness ? draftChangeLabels(readiness.draft_changes) : []
  const recipeSummary = readiness ? recipeChangeSummary(readiness.recipe_changes) : null
  const hasWhatsChanging = changeLabels.length > 0 || Boolean(recipeSummary)
  const publishDisabled =
    readinessLoading || !readiness || isPublishDisabled(readiness, acknowledgedGapKeys, acknowledgeSourceOutage)
  const isRepublish = (readiness?.published_version ?? null) !== null

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="report-dialog report-publish-dialog sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{isRepublish ? 'Republish this report' : 'Publish this report'}</DialogTitle>
          <DialogDescription>
            Publishing freezes the current draft into a new version that viewers see. Your draft
            keeps working underneath it.
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-3">
          {readinessLoading ? (
            <p role="status" className="text-sm text-[var(--ink-soft)]">
              Checking whether this report is ready to publish…
            </p>
          ) : readinessError ? (
            <div className="rounded-[var(--radius)] border border-[var(--negative)] bg-[var(--negative-tint)] px-4 py-3 text-sm text-[var(--ink)]">
              {readinessError}{' '}
              <button
                type="button"
                className="underline"
                onClick={() => void loadReadiness()}
              >
                Try again
              </button>
            </div>
          ) : (
            <>
              {publishBanner ? (
                <div role="alert" className="rounded-[var(--radius)] border border-[var(--negative)] bg-[var(--negative-tint)] px-4 py-3 text-sm text-[var(--ink)]">
                  {publishBanner}
                </div>
              ) : null}

              {titlePrompt ? (
                <section className="grid gap-2 rounded-[var(--radius)] border border-[var(--rule)] bg-[var(--raised)] p-4">
                  <label
                    htmlFor="publish-title-acceptance"
                    className="text-sm font-medium text-[var(--ink)]"
                  >
                    Name this report
                  </label>
                  <p className="text-sm text-[var(--ink-soft)]">
                    {readiness ? titleAcceptanceDescription(readiness) : null}
                  </p>
                  <div className="flex items-center gap-2">
                    <Input
                      id="publish-title-acceptance"
                      type="text"
                      value={titleDraft}
                      placeholder={titlePrompt.placeholder}
                      disabled={titleSaving}
                      onChange={(event) => setTitleDraft(event.target.value)}
                      className="border-[var(--ink)] bg-[var(--raised)] text-[var(--ink)]"
                    />
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={!titleDraft.trim() || titleSaving}
                      onClick={() => void handleUseThisTitle()}
                    >
                      {titleSaving ? 'Saving…' : 'Use this title'}
                    </Button>
                  </div>
                  {titleActionError ? (
                    <p role="alert" className="text-sm text-[var(--negative)]">
                      {titleActionError}
                    </p>
                  ) : null}
                </section>
              ) : null}

              {blockers.length > 0 ? (
                <section className="grid gap-2 rounded-[var(--radius)] border border-[var(--rule)] bg-[var(--raised)] p-4">
                  <p className="text-sm font-medium text-[var(--ink)]">
                    Resolve these before publishing
                  </p>
                  {blockers.map((blocker, index) => {
                    const guidance = blockerGuidance(blocker.code)
                    return (
                      <div
                        key={`${blocker.code}-${blocker.tile_id ?? index}`}
                        className="flex items-center justify-between gap-3 rounded-[var(--radius)] border border-[var(--rule)] bg-[var(--raised)] px-3 py-2"
                      >
                        <div className="grid gap-0.5">
                          {blocker.tile_title ? (
                            <p className="text-sm font-medium text-[var(--ink)]">{blocker.tile_title}</p>
                          ) : null}
                          <p className="text-sm text-[var(--ink-soft)]">{blocker.message}</p>
                        </div>
                        {guidance.actionLabel ? (
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            disabled={
                              blocker.tile_id !== null && refreshingTileId === blocker.tile_id
                            }
                            onClick={() => void handleBlockerAction(blocker)}
                          >
                            {blocker.tile_id !== null && refreshingTileId === blocker.tile_id
                              ? 'Refreshing…'
                              : guidance.actionLabel}
                          </Button>
                        ) : null}
                      </div>
                    )
                  })}
                </section>
              ) : null}

              {gaps.length > 0 ? (
                <section className="grid gap-2 rounded-[var(--radius)] border border-[var(--warning)] bg-[var(--warning-tint)] p-4">
                  <p className="text-sm font-medium text-[var(--ink)]">Confirm these gaps</p>
                  <p className="text-sm text-[var(--ink-soft)]">
                    These sections aren&apos;t in this report. Viewers will see it without them.
                  </p>
                  {gaps.map((gap) => (
                    <label
                      key={gap.key}
                      className="flex items-start gap-2 rounded-[var(--radius)] border border-[var(--rule)] bg-[var(--raised)] px-3 py-2 text-sm text-[var(--ink)]"
                    >
                      <input
                        type="checkbox"
                        checked={acknowledgedGapKeys.has(gap.key)}
                        onChange={(event) =>
                          setAcknowledgedGapKeys((current) => {
                            const next = new Set(current)
                            if (event.target.checked) next.add(gap.key)
                            else next.delete(gap.key)
                            return next
                          })
                        }
                      />
                      <span>
                        <span className="font-medium">{gap.title ?? gap.key}</span>
                        {' — '}
                        <span className="text-[var(--ink-soft)]">{gap.message}</span>
                      </span>
                    </label>
                  ))}
                </section>
              ) : null}

              {sourceOutageCopy ? (
                <section className="grid gap-2 rounded-[var(--radius)] border border-[var(--warning)] bg-[var(--warning-tint)] p-4">
                  <label className="flex items-start gap-2 text-sm text-[var(--ink)]">
                    <input
                      type="checkbox"
                      checked={acknowledgeSourceOutage}
                      onChange={(event) => setAcknowledgeSourceOutage(event.target.checked)}
                    />
                    <span>{sourceOutageCopy}</span>
                  </label>
                </section>
              ) : null}

              {hasWhatsChanging ? (
                <section className="grid gap-2 rounded-[var(--radius)] border border-[var(--rule)] bg-[var(--raised)] p-4">
                  <p className="text-sm font-medium text-[var(--ink)]">What viewers will see change</p>
                  {changeLabels.length > 0 ? (
                    <p className="text-sm text-[var(--ink-soft)]">Updated: {changeLabels.join(', ')}</p>
                  ) : null}
                  {recipeSummary ? <p className="text-sm text-[var(--ink-soft)]">{recipeSummary}</p> : null}
                </section>
              ) : null}

              {readiness &&
              !titlePrompt &&
              blockers.length === 0 &&
              gaps.length === 0 &&
              !sourceOutageCopy &&
              !hasWhatsChanging ? (
                <p className="text-sm text-[var(--ink-soft)]">This report is ready to publish.</p>
              ) : null}
            </>
          )}
        </div>

        <DialogFooter>
          {blockers.length > 0 && !readinessLoading ? (
            <Button
              type="button"
              variant="outline"
              onClick={() => void loadReadiness()}
              className="mr-auto"
            >
              Recheck
            </Button>
          ) : null}
          <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button type="button" disabled={publishDisabled || publishing} onClick={() => void handlePublish()}>
            {publishing ? 'Publishing…' : isRepublish ? 'Republish' : 'Publish'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
