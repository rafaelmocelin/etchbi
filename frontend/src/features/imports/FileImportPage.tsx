import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowLeft, FileUp } from 'lucide-react'

import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/select'
import { getDatasetSettings } from '@/features/dataset-settings/api'
import { routePath } from '@/lib/routePolicy'
import { ImportApiError, previewImport } from './api'
import { ImportReview, type Replacement } from './ImportReview'
import { OfflineViewerLink } from './OfflineViewerLink'
import {
  FILE_ACCEPT, fileImportPath, fileOverview, importError, previewSelection, selectionLabel, validateImportFile,
  type FileSource, type ImportPreview, type SourceSelection,
} from './importModel'

function useReview(previous?: FileSource) {
  const [source, setSource] = useState<SourceSelection | null>(null)
  const [preview, setPreview] = useState<ImportPreview | null>(null)
  const [choices, setChoices] = useState<string[]>([])
  const [problem, setProblem] = useState('')
  const current = useRef<AbortController | null>(null)
  useEffect(() => () => current.current?.abort(), [])

  async function review(files: FileList | File[], selection?: number) {
    current.current?.abort()
    setPreview(null)
    if (selection === undefined) setChoices([])
    const file = files[0]
    const invalid = files.length !== 1 ? 'Choose one file at a time.' : validateImportFile(file)
    setProblem(invalid ?? '')
    if (invalid) {
      setSource(null)
      return
    }
    const upload = { file, selection: previewSelection(file.name, previous, selection) }
    setSource(upload)
    const controller = new AbortController()
    current.current = controller
    try {
      const result = await previewImport(upload, controller.signal)
      if (controller.signal.aborted) return
      setSource({ file, selection: result.selection })
      setChoices(result.options)
      setPreview(result)
    } catch (cause) {
      if (controller.signal.aborted) return
      if (cause instanceof ImportApiError && cause.options?.length) setChoices(cause.options)
      setProblem(importError(cause))
    }
  }

  function clear() {
    current.current?.abort()
    setSource(null)
    setPreview(null)
    setChoices([])
    setProblem('')
  }

  return { source, preview, choices, problem, review, clear }
}

export function FileImportPage({ replaceId }: { replaceId: string | null }) {
  const input = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)
  const [saving, setSaving] = useState(false)
  const [replacement, setReplacement] = useState<Replacement | null>(null)
  const [loadError, setLoadError] = useState('')
  const [verified, setVerified] = useState(false)
  const { source, preview, choices, problem, review, clear } = useReview(replacement?.source)

  function headersVerified() {
    clear()
    setSaving(false)
    setReplacement(null)
    setVerified(true)
  }

  useEffect(() => {
    if (!replaceId) return
    let active = true
    void getDatasetSettings(replaceId).then(({ dataset }) => {
      if (!active) return
      if (!dataset.file_source || !dataset.can_manage_access) {
        setLoadError('Only a workspace admin can replace a file dataset.')
      } else {
        setReplacement({ id: dataset.id, source: dataset.file_source })
      }
    }).catch(cause => { if (active) setLoadError(importError(cause)) })
    return () => { active = false }
  }, [replaceId, verified])

  const back = replaceId ? routePath('datasetSettings', { datasetId: replaceId }) : routePath('datasetNew')
  return (
    <main className="h-full overflow-y-auto text-[length:var(--text-ui)] text-[var(--ink)]">
      <div className="mx-auto w-full max-w-5xl space-y-6 px-5 py-7 sm:px-9">
        <header className="space-y-2">
          <Link className="mb-2 inline-flex items-center gap-2 text-[var(--muted)] hover:underline" to={back}>
            <ArrowLeft aria-hidden size={15} /> {replaceId ? 'Dataset settings' : 'All data sources'}
          </Link>
          <h1 className="break-words text-[length:var(--text-page)] font-[var(--text-page-weight)] tracking-[var(--text-page-tracking)]">
            {replaceId ? `Replace file${replacement ? ' for ' + replacement.source.name : ''}` : 'Import a file'}
          </h1>
          <p className="max-w-3xl text-[var(--muted)]">
            Choose a file approved for this workspace. EtchBI uploads it for preview and saves the selected data only after you confirm.
          </p>
          {replacement && <p>Current snapshot · {fileOverview(replacement.source)}</p>}
          {replacement?.source.parser_version === 1 ? (
            <Banner>
              This snapshot predates header checks. Choose the original file and the same sheet or table first.
              If you no longer have it, <Link className="underline" to={fileImportPath()}>import a new dataset</Link>.
            </Banner>
          ) : verified && replacement ? (
            <p role="status">Original headings verified. Choose the replacement file.</p>
          ) : null}
        </header>

        {loadError ? <Banner variant="negative">{loadError}</Banner> : replaceId && !replacement ? (
          <p role="status">Loading the current snapshot…</p>
        ) : (
          <>
            <input ref={input} type="file" className="hidden" accept={FILE_ACCEPT} disabled={saving}
              aria-label="File to preview"
              onChange={event => {
                const field = event.currentTarget
                if (field.files?.length) void review(field.files)
                field.value = ''
              }} />
            <div
              onDragOver={event => { event.preventDefault(); if (!saving) setDragging(true) }}
              onDragLeave={() => setDragging(false)}
              onDrop={event => {
                event.preventDefault()
                setDragging(false)
                if (!saving) void review(event.dataTransfer.files)
              }}
              className={`flex flex-wrap items-center gap-4 border border-dashed px-5 ${source ? 'py-4' : 'py-9'} ${
                dragging ? 'border-[var(--ink)] bg-[var(--highlight)]' : 'border-[var(--rule)]'
              }`}
            >
              <FileUp aria-hidden size={24} strokeWidth={1.5} />
              <div className="min-w-0 flex-1 basis-48 space-y-1">
                <h2 className="break-words text-[length:var(--text-title)] font-bold">
                  {source?.file.name ?? 'Drop a file here'}
                </h2>
                <p className="text-[var(--muted)]">CSV, TSV, XLSX, digital PDF or .etchbi.json · Up to 10 MiB</p>
              </div>
              <Button disabled={saving} variant={source ? 'secondary' : 'default'} onClick={() => input.current?.click()}>
                {source ? 'Change file' : 'Choose file'}
              </Button>
            </div>
            {source && choices.length > 0 && (replacement || choices.length > 1) && (
              <div className="grid max-w-lg gap-1.5">
                <label className="font-semibold" htmlFor="file-selection">{selectionLabel(source.file.name)}</label>
                <Select id="file-selection" disabled={saving}
                  value={typeof source.selection === 'number' ? String(source.selection) : ''}
                  placeholder={`Choose a ${selectionLabel(source.file.name).toLowerCase()}`}
                  onValueChange={value => void review([source.file], Number(value))}
                  options={choices.map((label, index) => ({ label, value: String(index) }))} />
              </div>
            )}
            {problem ? <Banner variant="negative">{problem}</Banner>
              : source && !preview ? <p role="status">Reading the file…</p> : null}
            {source && preview && (
              <ImportReview key={preview.digest} file={source.file} preview={preview}
                replacement={replacement} saving={saving} onSaving={setSaving} onVerified={headersVerified} />
            )}
          </>
        )}

        {!replaceId && !source && (
          <aside className="space-y-2 border-t border-[var(--rule)] pt-5">
            <h2 className="font-bold">Working with restricted data?</h2>
            <p className="max-w-2xl text-[var(--muted)]">
              If local files are allowed, open an approved .etchbi.json export on your own device.
              The offline viewer includes a sample and instructions for your existing assistant.
              If exports are restricted, keep the analysis in the approved session.
            </p>
            <Button asChild variant="link" className="px-0">
              <OfflineViewerLink />
            </Button>
          </aside>
        )}
      </div>
    </main>
  )
}
