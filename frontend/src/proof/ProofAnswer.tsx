import { Markdown } from '@/components/Markdown'
import { splitPlacements, type ProofAnswerPayload } from '@/lib/answerParts'
import { WidgetRenderer } from '@/widgets/WidgetRenderer'

/**
 * An answer as the narrative format would draw it in chat (AV architecture
 * spike): the model's markdown with each visual drawn by EtchBI's own widget
 * renderers where the text places it. Dev-only harness page; not in the app.
 */
export function ProofAnswer({ payload }: { payload: ProofAnswerPayload }) {
  const byId = new Map(payload.visuals.map((visual) => [visual.id, visual]))
  const placed = new Set<string>()
  const parts = splitPlacements(payload.markdown)
  const unplaced = payload.visuals.filter(
    (visual) => !parts.some((part) => part.kind === 'visual' && part.value === visual.id),
  )

  return (
    <div className="cx-result" data-testid="proof-answer">
      <div className="cx-result__body">
        {parts.map((part, index) => {
          if (part.kind === 'md') {
            return <Markdown key={index} content={part.value} variant="chat" />
          }
          const visual = byId.get(part.value)
          if (!visual || placed.has(part.value)) {
            return (
              <p key={index} className="proof-missing">
                No visual returned for “{part.value}”.
              </p>
            )
          }
          placed.add(part.value)
          return <Visual key={index} visual={visual} />
        })}
        {unplaced.map((visual) => (
          <Visual key={visual.id} visual={visual} />
        ))}
      </div>
    </div>
  )
}

function Visual({ visual }: { visual: ProofAnswerPayload['visuals'][number] }) {
  if (!visual.spec) {
    return (
      <p className="proof-missing" data-visual-id={visual.id}>
        EtchBI drew nothing for “{visual.title ?? visual.id}”
        {visual.error ? `: ${visual.error}` : '.'}
      </p>
    )
  }
  return (
    <div className="proof-visual" data-visual-id={visual.id}>
      <WidgetRenderer spec={visual.spec} rows={visual.rows} question={visual.title ?? undefined} />
    </div>
  )
}
