import { Input } from '@/components/ui/input'
import { Button } from '@/components/ui/button'
import { useEffect, useMemo, useState } from 'react'
import { FolderOpen, Plus } from 'lucide-react'

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { listDashboards, type Dashboard } from '@/features/dashboards/api'
import { listPins, type Pin } from '@/features/pins/api'
import { useChatComposer } from '@/features/chat/composerContext'

interface ComposerArtifactMenuProps {
  workspaceId: string
  datasetId: string
  reportId: string | null
  onOpenReport: (reportId: string) => Promise<void>
}

/** One Dataset-scoped picker for the artifacts a conversation can act on. */
export function ComposerArtifactMenu({
  workspaceId,
  datasetId,
  reportId,
  onOpenReport,
}: ComposerArtifactMenuProps) {
  // Adding sends the "add this to the report" chat message and nothing else:
  // the model places the view, so the menu has no result to wait for.
  const composer = useChatComposer()
  const addDisabled = composer === null || composer.isStreaming
  const [open, setOpen] = useState(false)
  const [tab, setTab] = useState<'answers' | 'reports'>('answers')
  const [query, setQuery] = useState('')
  const [pins, setPins] = useState<Pin[] | null>(null)
  const [reports, setReports] = useState<Dashboard[] | null>(null)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    let cancelled = false
    setPins(null)
    setReports(null)
    setError(null)
    Promise.allSettled([
      listPins(workspaceId, datasetId),
      listDashboards(workspaceId, datasetId),
    ]).then(([pinResult, reportResult]) => {
      if (cancelled) return
      setPins(pinResult.status === 'fulfilled' ? pinResult.value : [])
      setReports(reportResult.status === 'fulfilled' ? reportResult.value : [])
      if (pinResult.status === 'rejected' || reportResult.status === 'rejected') {
        setError('Some artifacts are unavailable with your current access.')
      }
    })
    return () => { cancelled = true }
  }, [datasetId, open, workspaceId])

  const normalizedQuery = query.trim().toLocaleLowerCase()
  const visiblePins = useMemo(
    () => (pins ?? []).filter((pin) =>
      !normalizedQuery || `${pin.title} ${pin.original_question}`.toLocaleLowerCase().includes(normalizedQuery),
    ),
    [normalizedQuery, pins],
  )
  const visibleReports = useMemo(
    () => (reports ?? []).filter((report) =>
      (!normalizedQuery || report.title.toLocaleLowerCase().includes(normalizedQuery)) &&
      report.id !== reportId,
    ),
    [normalizedQuery, reportId, reports],
  )

  function addAnswer(pin: Pin) {
    composer?.sendAddToReport(`Add \u201c${pin.title}\u201d to the report`, { pin_id: pin.id })
    setOpen(false)
  }

  async function openReport(target: Dashboard) {
    setBusyId(target.id)
    setError(null)
    try {
      await onOpenReport(target.id)
      setOpen(false)
    } catch {
      setError('Could not open this report’s conversation.')
    } finally {
      setBusyId(null)
    }
  }

  return (
    <>
      <Button variant="ghost"
        type="button"
        className="cx-scope composer-artifact-trigger"
        onClick={() => setOpen(true)}
        aria-label="Add a Kept Answer or open a report"
      >
        <Plus size={14} aria-hidden="true" /> Add artifact
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-w-xl">
          <DialogHeader>
            <DialogTitle>Use an artifact</DialogTitle>
            <DialogDescription>
              Search Kept Answers and reports in this Dataset.
            </DialogDescription>
          </DialogHeader>
          <div className="composer-artifact-tabs" style={{ display: 'flex', gap: 8 }}>
            <Button variant="ghost" className="composer-artifact-tab" type="button" aria-pressed={tab === 'answers'} onClick={() => setTab('answers')}>
              Kept Answers
            </Button>
            <Button variant="ghost" className="composer-artifact-tab" type="button" aria-pressed={tab === 'reports'} onClick={() => setTab('reports')}>
              Reports
            </Button>
          </div>
          <Input
            aria-label="Search artifacts"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search this Dataset…"
            className="composer-artifact-search"
          />
          {error && <p role="alert" className="composer-artifact-error">{error}</p>}
          <div style={{ maxHeight: 320, overflowY: 'auto' }}>
            {tab === 'answers' ? (
              pins === null ? <p>Loading Kept Answers…</p> : visiblePins.length === 0 ? <p>No matching Kept Answers.</p> : (
                <ul style={{ listStyle: 'none', margin: 0, padding: 0 }}>
                  {visiblePins.map((pin) => (
                    <li key={pin.id}>
                      <Button variant="ghost"
                        type="button"
                        disabled={busyId !== null || addDisabled}
                        onClick={() => addAnswer(pin)}
                        className="composer-artifact-option"
                      >
                        <strong>{pin.title}</strong>
                        <span className="composer-artifact-option-detail">
                          {reportId ? 'Add to this report' : 'Start a report with this answer'}
                        </span>
                      </Button>
                    </li>
                  ))}
                </ul>
              )
            ) : reports === null ? <p>Loading reports…</p> : visibleReports.length === 0 ? <p>No matching reports.</p> : (
              <ul style={{ listStyle: 'none', margin: 0, padding: 0 }}>
                {visibleReports.map((report) => (
                  <li key={report.id}>
                    <Button variant="ghost"
                      type="button"
                      disabled={busyId !== null}
                      onClick={() => void openReport(report)}
                      className="composer-artifact-option composer-artifact-report-option"
                    >
                      <FolderOpen size={14} aria-hidden="true" /> {report.title}
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </DialogContent>
      </Dialog>
    </>
  )
}
