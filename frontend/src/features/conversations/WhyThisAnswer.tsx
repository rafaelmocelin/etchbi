import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { SectionLabel } from '@/components/ui/section-label'
import { useEffect, useState } from 'react'

import {
  correctMemoryEntry,
  forgetMemoryEntry,
  getAppliedContext,
  type AppliedContextEntry,
} from './api'

interface WhyThisAnswerProps {
  conversationId: string
  keepIneligibleReason?: string | null
  sql?: string | null
  semanticLayerVersion?: string | null
}

export function WhyThisAnswer({
  conversationId,
  keepIneligibleReason,
  sql,
  semanticLayerVersion,
}: WhyThisAnswerProps) {
  const [open, setOpen] = useState(false)
  const [entries, setEntries] = useState<AppliedContextEntry[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  const [busyId, setBusyId] = useState<string | null>(null)

  async function handleCorrect(entryId: string) {
    const content = draft.trim()
    if (!content) return
    setBusyId(entryId)
    try {
      const updated = await correctMemoryEntry(conversationId, entryId, content)
      setEntries((prev) =>
        (prev ?? []).map((item) => (item.entry_id === entryId ? updated : item)),
      )
      setEditingId(null)
      setError(null)
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Unable to correct that.')
    } finally {
      setBusyId(null)
    }
  }

  async function handleForget(entryId: string) {
    setBusyId(entryId)
    try {
      await forgetMemoryEntry(conversationId, entryId)
      setEntries((prev) => (prev ?? []).filter((item) => item.entry_id !== entryId))
      setError(null)
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Unable to forget that.')
    } finally {
      setBusyId(null)
    }
  }

  useEffect(() => {
    if (!open || entries !== null) return
    let cancelled = false
    void getAppliedContext(conversationId)
      .then((applied) => {
        if (!cancelled) setEntries(applied.selected)
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Unable to load Applied Context.')
        }
      })
    return () => {
      cancelled = true
    }
  }, [conversationId, entries, open])

  return (
    <details
      className="cv-why"
      open={open}
      onToggle={(event) => setOpen((event.target as HTMLDetailsElement).open)}
    >
      <summary>Why this answer?</summary>
      <div className="cv-why-body">
        {semanticLayerVersion ? (
          <p>
            <SectionLabel className="cv-why-key">Semantic</SectionLabel>
            {semanticLayerVersion}
          </p>
        ) : null}
        {sql ? <pre className="cv-why-sql">{sql}</pre> : null}
        {keepIneligibleReason ? <p>{keepIneligibleReason}</p> : null}
        {error ? <p className="chat-why-error">{error}</p> : null}
        {entries && entries.length > 0 ? (
          <ul>
            {entries.map((entry) => (
              <li key={entry.entry_id}>
                <SectionLabel className="cv-why-key">{entry.key}</SectionLabel>
                {editingId === entry.entry_id ? (
                  <span className="cv-why-edit">
                    <Input className="chat-why-input"
                      aria-label={`Correct ${entry.key}`}
                      value={draft}
                      onChange={(event) => setDraft(event.target.value)}
                      disabled={busyId === entry.entry_id}
                    />
                    <Button variant="outline" className="chat-why-action"
                      type="button"
                      onClick={() => void handleCorrect(entry.entry_id)}
                      disabled={busyId === entry.entry_id || !draft.trim()}
                    >
                      Save
                    </Button>
                    <Button variant="outline" className="chat-why-action" type="button" onClick={() => setEditingId(null)}>
                      Cancel
                    </Button>
                  </span>
                ) : (
                  <span className="cv-why-edit">
                    {entry.content}
                    <Button variant="outline" className="chat-why-action"
                      type="button"
                      onClick={() => {
                        setEditingId(entry.entry_id)
                        setDraft(entry.content)
                      }}
                      disabled={busyId === entry.entry_id}
                    >
                      Correct
                    </Button>
                    <Button variant="outline" className="chat-why-action"
                      type="button"
                      onClick={() => void handleForget(entry.entry_id)}
                      disabled={busyId === entry.entry_id}
                    >
                      Forget
                    </Button>
                  </span>
                )}
              </li>
            ))}
          </ul>
        ) : null}
        {open && entries !== null && entries.length === 0 && !error ? (
          <p>No additional Applied Context was selected for this turn.</p>
        ) : null}
      </div>
    </details>
  )
}
