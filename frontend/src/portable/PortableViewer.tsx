import { useMemo, useRef, useState } from 'react'
import type { DragEvent } from 'react'
import { Button } from '@/components/ui/button'
import example from '../../../shared/portable-report/example.etchbi.json'
import { SESSION_PROMPT, EXPORT_PROMPT } from './portablePrompt'
import { readLocalFile } from './localFiles'
import { checkReport, parseReport } from './report'
import type { PortableReport } from './report'
import { ReportFilter } from './ReportFilter'
import { ReportView } from './ReportView'
import { activePeriod, dateColumns, selectRows, snapshotDate, snapshotLabel } from './viewData'
import type { Filter, Period } from './viewData'

const exampleReport = checkReport(example)

function Prompt() {
  const disclosure = useRef<HTMLDetailsElement>(null)
  const field = useRef<HTMLTextAreaElement>(null)
  const [status, setStatus] = useState('')
  const [exporting, setExporting] = useState(false)
  const prompt = exporting ? EXPORT_PROMPT : SESSION_PROMPT

  async function copy() {
    try {
      await navigator.clipboard.writeText(prompt)
      setStatus('Prompt copied.')
    } catch {
      if (disclosure.current) disclosure.current.open = true
      field.current?.focus()
      field.current?.select()
      setStatus('Prompt selected. Use your browser’s copy command.')
    }
  }

  return (
    <section id="prompts" className="prompt-section" aria-labelledby="prompt-heading">
      <div className="prompt-header">
        <div>
          <h2 id="prompt-heading">Report prompts</h2>
          <div className="actions" role="group" aria-label="Where to work">
            {[false, true].map((allow) => (
              <Button
                key={String(allow)}
                type="button"
                size="sm"
                variant={exporting === allow ? 'default' : 'secondary'}
                aria-pressed={exporting === allow}
                onClick={() => {
                  setExporting(allow)
                  setStatus('')
                }}
              >
                {allow ? 'Approved export' : 'In session only'}
              </Button>
            ))}
          </div>
          <p className="caption prompt-note">
            {exporting
              ? 'Use only when exporting aggregates is permitted. Add your question, dates, source and approved destination.'
              : 'Add your question and scope in your approved assistant. Keep results there if export is restricted or uncertain.'}
          </p>
        </div>
        <Button type="button" variant="secondary" onClick={copy}>
          Copy prompt
        </Button>
      </div>
      <p className="caption" role="status">
        {status}
      </p>
      <details ref={disclosure}>
        <summary>Read the prompt</summary>
        <textarea
          aria-label="Report prompt"
          className="input prompt-text"
          readOnly
          ref={field}
          value={prompt}
          rows={12}
        />
      </details>
    </section>
  )
}

function Snapshot({
  report,
  synthetic,
  heading,
}: {
  report: PortableReport
  synthetic: boolean
  heading: React.RefObject<HTMLHeadingElement>
}) {
  const dates = useMemo(() => dateColumns(report), [report])
  const [selection, setSelection] = useState<{
    filters: Filter[]
    period: Period | null
    revision: number
  }>({ filters: [], period: null, revision: 0 })
  const { rows, prior } = useMemo(
    () => selectRows(report, selection.filters, selection.period),
    [report, selection],
  )
  const filtered = selection.filters.length > 0 || activePeriod(selection.period)
  const definitions = Object.entries(report.definitions ?? {})

  return (
    <>
      <header className="report-header">
        <div>
          <p className="label">{synthetic ? 'Synthetic example' : 'Portable Report'}</p>
          <h1 tabIndex={-1} ref={heading}>
            {report.title}
          </h1>
          {report.summary !== undefined && (
            <div className="report-summary">
              {filtered && <p className="reading-scope">Summary for the unfiltered snapshot</p>}
              <p className="verbatim">{report.summary}</p>
            </div>
          )}
        </div>
        <dl className="report-meta">
          <div>
            <dt className="label">Snapshot date</dt>
            <dd>
              <time dateTime={report.as_of}>{snapshotDate(report.as_of)}</time>
            </dd>
            <dd className="caption">{snapshotLabel(report.as_of, new Date())} · Fixed snapshot</dd>
          </div>
          {report.source !== undefined && (
            <div>
              <dt className="label">Source</dt>
              <dd className="verbatim">{report.source}</dd>
            </div>
          )}
          {report.grain !== undefined && (
            <div>
              <dt className="label">Grain</dt>
              <dd className="verbatim">{report.grain}</dd>
            </div>
          )}
        </dl>
      </header>
      <ReportFilter
        report={report}
        filters={selection.filters}
        dates={dates}
        period={selection.period}
        rowCount={rows.length}
        onChange={(filters, period) =>
          setSelection(({ revision }) => ({ filters, period, revision: revision + 1 }))
        }
      />
      <div className="report-grid">
        {report.views.map((view, index) => (
          <ReportView
            key={index}
            view={view}
            columns={report.columns}
            rows={rows}
            prior={prior}
            filtered={filtered}
            revision={selection.revision}
          />
        ))}
      </div>
      {definitions.length > 0 && (
        <details className="definitions">
          <summary>Definitions</summary>
          <dl>
            {definitions.map(([name, definition]) => (
              <div key={name}>
                <dt className="verbatim">{name}</dt>
                <dd className="verbatim">{definition}</dd>
              </div>
            ))}
          </dl>
        </details>
      )}
    </>
  )
}

export function PortableViewer() {
  const input = useRef<HTMLInputElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const generation = useRef(0)
  const dragDepth = useRef(0)
  const [dragging, setDragging] = useState(false)
  const [loaded, setLoaded] = useState<{
    report: PortableReport
    synthetic: boolean
    id: number
  } | null>(() =>
    new URLSearchParams(window.location.search).get('example') === '1' && exampleReport.value
      ? { report: exampleReport.value, synthetic: true, id: 0 }
      : null,
  )
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  function open(report: PortableReport, synthetic: boolean, id: number) {
    setLoaded({ report, synthetic, id })
    // Wait for React to commit the report before moving the keyboard position.
    requestAnimationFrame(() => {
      if (generation.current === id) heading.current?.focus()
    })
  }

  async function load(files: FileList) {
    if (files.length === 0) return
    const id = ++generation.current
    setError('')
    if (files.length !== 1) {
      setLoading(false)
      setError('Choose one file at a time.')
      return
    }
    setLoading(true)
    const result = await readLocalFile(files[0])
    if (generation.current !== id) return
    setLoading(false)
    if (result.error !== undefined) setError(result.error)
    else open(result.value, false, id)
  }

  function closeReport() {
    generation.current++
    setLoaded(null)
    setError('')
    setLoading(false)
    requestAnimationFrame(() => document.getElementById('welcome-heading')?.focus())
  }

  function showExample() {
    const id = ++generation.current
    setLoading(false)
    if (exampleReport.value) {
      setError('')
      open(exampleReport.value, true, id)
    } else {
      setError('The example could not be opened.')
    }
  }

  function fileDrag(event: DragEvent) {
    return event.dataTransfer.types.includes('Files')
  }

  return (
    <div
      className="viewer"
      onDragEnter={(event) => {
        if (!fileDrag(event)) return
        event.preventDefault()
        dragDepth.current++
        setDragging(true)
      }}
      onDragOver={(event) => {
        if (!fileDrag(event)) return
        event.preventDefault()
        event.dataTransfer.dropEffect = 'copy'
      }}
      onDragLeave={() => {
        dragDepth.current = Math.max(0, dragDepth.current - 1)
        if (!dragDepth.current) setDragging(false)
      }}
      onDrop={(event) => {
        if (!fileDrag(event)) return
        event.preventDefault()
        dragDepth.current = 0
        setDragging(false)
        if (event.dataTransfer.files.length) void load(event.dataTransfer.files)
        else setError('Choose a report or spreadsheet.')
      }}
    >
      {dragging && (
        <div className="drop-indicator" aria-hidden="true">
          Drop to open the report
        </div>
      )}
      <input
        ref={input}
        type="file"
        accept=".etchbi.json,.json,.csv,.tsv,.xlsx,application/json"
        hidden
        aria-label="Choose a Portable EtchBI Report"
        onChange={(event) => {
          if (event.currentTarget.files) void load(event.currentTarget.files)
          event.currentTarget.value = ''
        }}
      />
      <header className="masthead">
        <div className="masthead-inner">
          <div className="brand">
            <span className="brand-name">EtchBI</span>
            <span className="brand-section">Portable Report</span>
          </div>
          <nav className="actions" aria-label="Report actions">
            <Button asChild variant="ghost">
              <a href="#prompts">Report prompts</a>
            </Button>
            {loaded && (
              <>
                <Button type="button" variant="ghost" onClick={closeReport}>
                  Close report
                </Button>
                <Button type="button" onClick={() => input.current?.click()}>
                  Open report
                </Button>
              </>
            )}
          </nav>
        </div>
      </header>
      <main className="main">
        {loading && (
          <p className="notice caption" role="status">
            Opening report…
          </p>
        )}
        {error && (
          <p className="notice error" role="alert">
            {error}
          </p>
        )}
        <div aria-busy={loading}>
          {loaded ? (
            <Snapshot
              key={loaded.id}
              report={loaded.report}
              synthetic={loaded.synthetic}
              heading={heading}
            />
          ) : (
            <section className="welcome" aria-labelledby="welcome-heading">
              <h1 id="welcome-heading" tabIndex={-1}>
                Open a Portable Report
              </h1>
              <p className="welcome-intro">
                Explore a report snapshot in your browser. Filter the data, read the findings, and
                check the rows behind each chart.
              </p>
              <div className="actions welcome-actions">
                <Button type="button" onClick={() => input.current?.click()}>
                  Choose report file
                </Button>
                <Button type="button" variant="secondary" onClick={showExample}>
                  Try example
                </Button>
              </div>
              <p className="caption">
                Drop a report (.etchbi.json or .json), CSV, TSV or XLSX anywhere on this page, up to
                10 MiB. For Excel, the viewer reads the first visible sheet.
              </p>
              <details className="paste-report">
                <summary>Paste report JSON</summary>
                <p className="caption">
                  Only paste approved exports. Use Copy code in your chat. The viewer reads the JSON
                  locally.
                </p>
                <form
                  onSubmit={(event) => {
                    event.preventDefault()
                    const field = event.currentTarget.elements.namedItem(
                      'snapshot',
                    ) as HTMLTextAreaElement
                    const result = parseReport(field.value, { pasted: true })
                    const id = ++generation.current
                    setLoading(false)
                    if (result.error !== undefined) {
                      setError(result.error)
                      field.focus()
                    } else {
                      setError('')
                      open(result.value, false, id)
                    }
                  }}
                >
                  <textarea
                    name="snapshot"
                    rows={6}
                    className="input prompt-text"
                    spellCheck={false}
                    autoComplete="off"
                    aria-label="Report JSON"
                    required
                  />
                  <Button type="submit">Open pasted report</Button>
                </form>
              </details>
            </section>
          )}
        </div>
        <Prompt />
      </main>
      <footer className="footer">
        <div>
          Reports open offline. The viewer keeps the selected file in memory while the page is open.
        </div>
      </footer>
    </div>
  )
}
