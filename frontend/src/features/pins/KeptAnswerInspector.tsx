import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'

import { Markdown } from '@/components/Markdown'
import { Badge } from '@/components/ui/badge'
import { SectionLabel } from '@/components/ui/section-label'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import {
  getVerificationReview,
  listPinDependencies,
  listPinVersions,
  pinErrorDetail,
  revokePinVerification,
  verifyPin,
  type KeptAnswerVersion,
  type Pin,
  type PinDependency,
  type VerificationReview,
} from './api'
import { deriveFreshness } from './pinLibrary'

interface KeptAnswerInspectorProps {
  open: boolean
  workspaceId: string
  pin: Pin | null
  canVerify: boolean
  onOpenChange: (open: boolean) => void
  onPinChanged: (pin: Pin) => void
  onRefresh: (pinId: string) => Promise<void>
  onTogglePause: (pinId: string, paused: boolean) => Promise<void>
  onArchived: (pinId: string) => Promise<void>
  onUnarchived: (pinId: string) => Promise<void>
  onDeleted: (pinId: string) => Promise<void>
  onOpenSource: ((pinId: string) => Promise<void>) | null
}

export function KeptAnswerInspector({
  open,
  workspaceId,
  pin,
  canVerify,
  onOpenChange,
  onPinChanged,
  onRefresh,
  onTogglePause,
  onArchived,
  onUnarchived,
  onDeleted,
  onOpenSource,
}: KeptAnswerInspectorProps) {
  const [versions, setVersions] = useState<KeptAnswerVersion[]>([])
  const [dependencies, setDependencies] = useState<PinDependency[]>([])
  const [review, setReview] = useState<VerificationReview | null>(null)
  const [paraphrases, setParaphrases] = useState('')
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open || !pin) return
    let cancelled = false
    // Opening a different artifact intentionally resets the async detail state.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setLoading(true)
    setError(null)
    Promise.all([
      listPinVersions(workspaceId, pin.id),
      listPinDependencies(workspaceId, pin.id),
      canVerify
        ? getVerificationReview(workspaceId, pin.id).catch(() => null)
        : Promise.resolve(null),
    ])
      .then(([loadedVersions, loadedDependencies, loadedReview]) => {
        if (cancelled) return
        setVersions(loadedVersions)
        setDependencies(loadedDependencies)
        setReview(loadedReview)
        setParaphrases((pin.accepted_paraphrases ?? []).join('\n'))
      })
      .catch(() => {
        if (!cancelled) setError('Could not load this Kept Answer’s details.')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [canVerify, open, pin, workspaceId])

  if (!pin) return null
  const inspectedPin = pin
  const freshness = deriveFreshness(pin)

  async function perform(action: () => Promise<void>) {
    setBusy(true)
    setError(null)
    try {
      await action()
    } catch (caught) {
      setError(pinErrorDetail(caught) ?? 'That action could not be completed.')
    } finally {
      setBusy(false)
    }
  }

  async function handleVerify() {
    await perform(async () => {
      const updated = await verifyPin(
        workspaceId,
        inspectedPin.id,
        paraphrases
          .split('\n')
          .map((value) => value.trim())
          .filter(Boolean),
      )
      onPinChanged(updated)
      setReview(await getVerificationReview(workspaceId, inspectedPin.id))
    })
  }

  async function handleRevoke() {
    await perform(async () => {
      const updated = await revokePinVerification(workspaceId, inspectedPin.id)
      onPinChanged(updated)
      setReview(await getVerificationReview(workspaceId, inspectedPin.id))
    })
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        aria-label={`Inspect ${pin.title}`}
        className="kept-answer-inspector sm:max-w-3xl"
      >
        <DialogHeader className="text-left">
          <SectionLabel className="kai-eyebrow">Kept Answer</SectionLabel>
          <DialogTitle className="kai-title">{pin.title}</DialogTitle>
          <DialogDescription>{pin.original_question}</DialogDescription>
        </DialogHeader>

        <div className="kai-statuses">
          <StatusPill
            label={
              pin.verification_status === 'verified'
                ? 'Verified'
                : pin.verification_status === 'needs_reverification'
                  ? 'Needs re-verification'
                  : 'Not verified'
            }
          />
          <StatusPill label={freshness.label} />
          {pin.result_is_stale ? <StatusPill label="Result is stale" /> : null}
          <StatusPill label={`Version ${versions[0]?.version ?? 1}`} />
        </div>

        {error ? (
          <p role="alert" className="kai-error">
            {error}
          </p>
        ) : null}
        {loading ? <p className="kai-muted">Loading details…</p> : null}

        <Tabs defaultValue="interpretation">
          <TabsList aria-label="Kept Answer details">
            <TabsTrigger value="interpretation">Interpretation</TabsTrigger>
            <TabsTrigger value="sql">SQL</TabsTrigger>
            <TabsTrigger value="history">History</TabsTrigger>
          </TabsList>

          <TabsContent value="interpretation">
            <DetailGrid>
              <Detail
                label="Answer"
                value={
                  <div className="kai-answer-content">
                    <Markdown content={pin.prose ?? 'No narrative was saved.'} variant="widget" />
                  </div>
                }
              />
              <Detail
                label="Semantic version"
                value={pin.semantic_layer_version ?? 'Not recorded'}
                mono
              />
              <Detail
                label="Context policy"
                value={pin.context_policy_version ?? 'Not recorded'}
                mono
              />
              <Detail
                label="Provenance"
                value={
                  pin.conversation_id
                    ? 'Source conversation retained'
                    : 'Created outside a conversation'
                }
              />
              <Detail label="Freshness" value={freshness.label} />
              <Detail
                label="Used in"
                value={
                  dependencies.length === 0
                    ? 'No reports'
                    : dependencies.map((item) => item.title).join(', ')
                }
              />
            </DetailGrid>
          </TabsContent>

          <TabsContent value="sql">
            <pre className="kai-sql">{pin.sql}</pre>
          </TabsContent>

          <TabsContent value="history">
            <div className="kai-history-list">
              {versions.map((version) => (
                <div key={version.id} className="kai-history-entry">
                  <div>
                    <strong>Version {version.version}</strong>
                    <span className="kai-muted"> · {version.change_reason}</span>
                  </div>
                  <div className="kai-muted">
                    {new Date(version.created_at).toLocaleString()}
                    {version.changed_fields.length > 0
                      ? ` · ${version.changed_fields.join(', ')}`
                      : ' · initial recipe'}
                  </div>
                </div>
              ))}
            </div>
          </TabsContent>
        </Tabs>

        {canVerify && !pin.archived_at ? (
          <section className="kai-verification" aria-label="Verification">
            <div className="kai-verification-copy">
              <div className="kai-verification-title">Verification</div>
              {review?.blocking_reasons.length ? (
                <p className="kai-error">{review.blocking_reasons.join(' · ')}</p>
              ) : (
                <p className="kai-muted">Confirm the current recipe against Dataset meaning.</p>
              )}
              <textarea
                aria-label="Accepted paraphrases"
                placeholder="One accepted paraphrase per line"
                value={paraphrases}
                onChange={(event) => setParaphrases(event.target.value)}
                className="kai-textarea"
              />
            </div>
            {pin.verification_status === 'verified' ? (
              <Button disabled={busy} variant="outline" onClick={handleRevoke}>
                Remove verification
              </Button>
            ) : (
              <Button
                disabled={busy || review === null || review.blocking_reasons.length > 0}
                onClick={handleVerify}
              >
                Verify answer
              </Button>
            )}
          </section>
        ) : null}

        <DialogFooter className="kai-footer">
          <div className="kai-footer-group">
            {onOpenSource ? (
              <Button
                variant="ghost"
                disabled={busy}
                onClick={() => perform(() => onOpenSource(pin.id))}
              >
                Open source conversation
              </Button>
            ) : null}
            {!pin.archived_at ? (
              <>
                <Button
                  variant="outline"
                  disabled={busy}
                  onClick={() => perform(() => onRefresh(pin.id))}
                >
                  Refresh
                </Button>
                <Button
                  variant="ghost"
                  disabled={busy}
                  onClick={() => perform(() => onTogglePause(pin.id, !pin.refresh_paused))}
                >
                  {pin.refresh_paused ? 'Resume refresh' : 'Pause refresh'}
                </Button>
              </>
            ) : null}
          </div>
          <div className="kai-footer-group kai-footer-actions">
            {pin.archived_at ? (
              <Button
                variant="ghost"
                disabled={busy}
                onClick={() => perform(() => onUnarchived(pin.id))}
              >
                Unarchive
              </Button>
            ) : (
              <Button
                variant="ghost"
                disabled={busy || dependencies.length > 0}
                onClick={() => perform(() => onArchived(pin.id))}
              >
                Archive
              </Button>
            )}
            <Button
              variant="destructive"
              disabled={busy}
              onClick={() => perform(() => onDeleted(pin.id))}
            >
              Move to Trash
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function DetailGrid({ children }: { children: ReactNode }) {
  return (
    <div className="kai-detail-grid">
      {children}
    </div>
  )
}

function Detail({ label, value, mono = false }: { label: string; value: ReactNode; mono?: boolean }) {
  return (
    <div className="kai-detail">
      <SectionLabel className="kai-eyebrow">{label}</SectionLabel>
      <div className={mono ? 'kai-detail-value kai-identifier' : 'kai-detail-value'}>
        {value}
      </div>
    </div>
  )
}

function StatusPill({ label }: { label: string }) {
  return (
    <Badge className="kai-status">
      {label}
    </Badge>
  )
}
