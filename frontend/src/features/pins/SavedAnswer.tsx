import { Markdown } from '@/components/Markdown'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { splitPlacements } from '@/lib/answerParts'
import { WidgetRenderer } from '@/widgets/WidgetRenderer'
import type { KeptAnswerGroup, Pin } from './api'
import { deriveFreshness, savedVisualPin } from './pinLibrary'

export function SavedAnswerCard({
  answer,
  datasetName,
  lifecycle,
  busy,
  onOpen,
  onRefresh,
  onArchive,
  onUnarchive,
  onRestore,
  onDelete,
}: {
  answer: KeptAnswerGroup
  datasetName: string
  lifecycle: 'active' | 'archived' | 'trash'
  busy: boolean
  onOpen: () => void
  onRefresh: () => void
  onArchive: () => void
  onUnarchive: () => void
  onRestore: () => void
  onDelete: () => void
}) {
  return (
    <article className="saved-answer-card" data-testid="saved-answer-card">
      <div className="saved-answer-card__heading">
        <div>
          <h2><button type="button" onClick={onOpen}>{answer.title}</button></h2>
          <p>{answer.items.length} {answer.items.length === 1 ? 'visual' : 'visuals'} · {datasetName} · Saved {new Date(answer.created_at).toLocaleDateString()}</p>
        </div>
        <Button variant="ghost" size="sm" onClick={onOpen}>Open answer</Button>
      </div>
      <p className="saved-answer-card__question">{answer.original_question}</p>
      <div className="saved-answer-card__actions">
        {lifecycle === 'active' ? <>
          <Button variant="ghost" size="sm" disabled={busy} onClick={onRefresh}>{busy ? 'Refreshing…' : 'Refresh all'}</Button>
          <Button variant="ghost" size="sm" disabled={busy} onClick={onArchive}>Archive</Button>
          <Button variant="ghost" size="sm" disabled={busy} onClick={onDelete}>Move to trash</Button>
        </> : lifecycle === 'archived' ? <>
          <Button variant="ghost" size="sm" disabled={busy} onClick={onUnarchive}>Unarchive</Button>
          <Button variant="ghost" size="sm" disabled={busy} onClick={onDelete}>Move to trash</Button>
        </> : <Button variant="ghost" size="sm" disabled={busy} onClick={onRestore}>Restore</Button>}
      </div>
    </article>
  )
}

export function SavedAnswerDetail({
  answer,
  datasetName,
  open,
  onOpenChange,
  onInspectPin,
  onOpenSource,
  refreshing,
  itemErrors,
}: {
  answer: KeptAnswerGroup | null
  datasetName: string
  open: boolean
  onOpenChange: (open: boolean) => void
  onInspectPin: (pin: Pin) => void
  onOpenSource: (pin: Pin) => void
  refreshing: boolean
  itemErrors: Record<string, string>
}) {
  if (!answer) return null
  const parts = splitPlacements(answer.original_markdown)
  const byId = new Map(answer.items.map((item) => [item.visual_id, savedVisualPin(item)]))
  const drawn = new Set<string>()
  const savedDate = new Date(answer.created_at).toLocaleDateString()
  const originalDate = answer.source_provenance?.written_at
  const writtenDate = originalDate && Number.isFinite(Date.parse(originalDate)) ? new Date(originalDate).toLocaleDateString() : null
  const scopeLabel = answer.source_provenance?.scope_label

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="saved-answer-detail sm:max-w-5xl" aria-label={`Saved answer ${answer.title}`}>
        <DialogHeader>
          <DialogTitle>{answer.title}</DialogTitle>
          <DialogDescription>{answer.original_question}</DialogDescription>
        </DialogHeader>
        <div className="saved-answer-detail__attribution">
          <span>Original answer · {datasetName}{writtenDate ? ` · Written ${writtenDate}` : ''} · Saved {savedDate}</span>
          <p>{typeof scopeLabel === 'string' && scopeLabel ? scopeLabel : 'Scope is defined by the saved queries; inspect each visual for its dates and filters.'}</p>
          <p>Charts show the latest saved query results. The original narrative and its written-for scope are preserved as saved.</p>
        </div>
        <div className="saved-answer-detail__content" data-testid="saved-answer-narrative">
          {parts.map((part, index) => {
            if (part.kind === 'md') return <Markdown key={`markdown-${index}`} content={part.value} variant="chat" />
            const pin = byId.get(part.value)
            if (!pin || drawn.has(part.value)) return null
            drawn.add(part.value)
            return <SavedVisual key={part.value} pin={pin} refreshing={refreshing} error={itemErrors[part.value]} onInspect={() => onInspectPin(pin)} onOpenSource={() => onOpenSource(pin)} />
          })}
          {answer.items.filter((item) => !drawn.has(item.visual_id)).map((item) => {
            const { visual_id } = item
            const pin = savedVisualPin(item)
            return (
            <SavedVisual key={visual_id} pin={pin} refreshing={refreshing} error={itemErrors[visual_id]} onInspect={() => onInspectPin(pin)} onOpenSource={() => onOpenSource(pin)} />
          )})}
        </div>
      </DialogContent>
    </Dialog>
  )
}

function SavedVisual({ pin, refreshing, error, onInspect, onOpenSource }: { pin: Pin; refreshing: boolean; error?: string; onInspect: () => void; onOpenSource: () => void }) {
  const freshness = deriveFreshness(pin)
  return (
    <section className="saved-answer-visual" aria-label={pin.title}>
      <div className="saved-answer-visual__heading">
        <h3>{pin.title}</h3>
        <div>
          <Button variant="ghost" size="sm" onClick={onInspect}>Inspect details</Button>
          {pin.conversation_id ? <Button variant="ghost" size="sm" onClick={onOpenSource}>Open source</Button> : null}
        </div>
      </div>
      <p className="saved-answer-visual__freshness" role="status">{refreshing ? 'Refreshing…' : freshness.label}</p>
      {error || pin.last_refresh_error ? <p className="saved-answer-visual__error">Latest refresh failed: {error ?? pin.last_refresh_error}</p> : null}
      <WidgetRenderer spec={pin.widget_spec} rows={pin.last_result_rows ?? undefined} question={pin.original_question} />
    </section>
  )
}
