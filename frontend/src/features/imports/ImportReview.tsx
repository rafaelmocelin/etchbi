import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'

import { ModelSetupHint } from '@/components/ModelSetupHint'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from '@/components/ui/table'
import { routePath } from '@/lib/routePolicy'
import { createImport, replaceImport } from './api'
import {
  defaultDatasetName, importDestination, importError, previewCellText, previewSummary,
  quickReportChoice, reportChoices, type FileSource, type ImportPreview, type PortableReport,
} from './importModel'

export interface Replacement {
  id: string
  source: FileSource
}

interface ReviewProps {
  preview: ImportPreview
  file: File
  replacement: Replacement | null
  saving: boolean
  onSaving: (busy: boolean) => void
  onVerified: () => void
}

function DataPreview({ preview }: { preview: ImportPreview }) {
  return (
    <section aria-label="Review the data" className="min-w-0 space-y-3">
      {preview.warnings.map(warning => <Banner key={warning}>{warning}</Banner>)}
      <p className="text-sm text-[var(--muted)]" role="status">{previewSummary(preview)}</p>
      <Table aria-label="File preview" className="border-y border-[var(--rule)]">
        <TableHeader>
          <TableRow>
            {preview.columns.map(({ name, source_name, data_type }) => (
              <TableHead className="whitespace-nowrap py-2" key={name}>
                <span className="block max-w-xs truncate font-semibold text-[var(--ink)]" title={source_name ?? name}>
                  {source_name ?? name}
                </span>{' '}
                <span className="block text-xs font-normal text-[var(--muted)]">
                  {source_name && `${name} · `}{data_type}
                </span>
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {preview.rows.map((row, index) => (
            <TableRow key={index}>
              {row.map((cell, column) => (
                <TableCell className="max-w-xs truncate py-2" key={column} title={previewCellText(cell)}>
                  {previewCellText(cell)}
                </TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </section>
  )
}

function ReportPreview({ report }: { report: PortableReport }) {
  return (
    <section aria-label="Report preview" className="space-y-2 break-words">
      <h2 className="text-[length:var(--text-title)] font-bold">{report.title}</h2>
      <p className="text-[var(--muted)]">As of {report.as_of}{report.source && ` · ${report.source}`}</p>
      {report.grain && <p>{report.grain}</p>}
      {report.summary && <p className="whitespace-pre-wrap">{report.summary}</p>}
      <details>
        <summary className="cursor-pointer font-semibold">{report.views.length} views and {Object.keys(report.definitions).length} definitions</summary>
        <ul className="my-3 space-y-1">
          {report.views.map((view, index) => (
            <li key={index}>{view.title} <span className="text-[var(--muted)]">· {view.type}</span></li>
          ))}
        </ul>
        <dl className="space-y-2">
          {Object.entries(report.definitions).map(([term, meaning]) => (
            <div key={term}><dt className="font-semibold">{term}</dt><dd>{meaning}</dd></div>
          ))}
        </dl>
      </details>
    </section>
  )
}

export function ImportReview({ preview, file, replacement, saving, onSaving, onVerified }: ReviewProps) {
  const navigate = useNavigate()
  const [error, setError] = useState('')
  const [name, setName] = useState(() => defaultDatasetName(file.name, preview.report))
  const [configure, setConfigure] = useState(false)
  const [aggregate, setAggregate] = useState('count')
  const [measure, setMeasure] = useState('')
  const [denominator, setDenominator] = useState('')
  const [group, setGroup] = useState('')
  const manual = !replacement && !preview.report
  const choices = reportChoices(preview.columns, aggregate, measure, denominator)
  const quickReport = manual && !configure ? quickReportChoice(aggregate, group, measure, denominator) : null
  const createReport = Boolean(quickReport || preview.report || (manual && !configure && aggregate))
  const missingChoice = manual && !configure && Boolean(aggregate) && !quickReport
  const verifyHeaders = replacement?.source.parser_version === 1
  const submitLabel = verifyHeaders ? 'Verify original file' : replacement ? 'Replace rows' : configure ? 'Start setup'
    : createReport ? 'Create private report' : 'Create dataset'

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (saving || missingChoice) return
    onSaving(true)
    setError('')
    const upload = { file, digest: preview.digest, selection: preview.selection }
    try {
      if (replacement) {
        await replaceImport({ ...upload, datasetId: replacement.id, previousDigest: replacement.source.digest })
        if (verifyHeaders) {
          onVerified()
          return
        }
        await navigate(routePath('datasetSettings', { datasetId: replacement.id }), { replace: true })
      } else {
        const result = await createImport({
          ...upload, name: name.trim(), mode: configure ? 'configure' : 'ready', quickReport,
        })
        await navigate(importDestination(result), { replace: true })
      }
    } catch (cause) {
      setError(importError(cause))
      onSaving(false)
    }
  }

  return (
    <form className="min-w-0 space-y-6" onSubmit={submit}>
      <DataPreview preview={preview} />
      {!replacement && preview.report && <ReportPreview report={preview.report} />}
      {verifyHeaders ? (
        <p>Verification checks the original column headings. Your data, definitions and reports stay unchanged.</p>
      ) : replacement ? (
        <div className="space-y-2">
          <h2 className="font-semibold">Replace all rows in {replacement.source.name}</h2>
          <p>The original column headings, order and types must match. Existing definitions, reports and access stay in place.
            Check saved date ranges and readings after replacement.</p>
        </div>
      ) : (
        <fieldset disabled={saving} className="min-w-0 space-y-4">
          <label htmlFor="file-dataset-name" className="block max-w-lg space-y-1.5">
            <span className="font-semibold">Dataset name</span>
            <Input id="file-dataset-name" required maxLength={240} value={name} onChange={event => setName(event.target.value)} />
          </label>
          {manual && (
            <div className={choices.rate ? 'grid gap-4 sm:grid-cols-2 lg:grid-cols-4' : 'grid gap-4 sm:grid-cols-3'}>
              <div className="grid min-w-0 gap-1.5">
                <label htmlFor="file-aggregate" className="font-semibold">Set up dataset</label>
                <Select id="file-aggregate" value={configure ? 'configure' : aggregate}
                  options={preview.model_setup ? choices.aggregateOptions
                    : [...choices.aggregateOptions, { value: 'configure', label: 'Model-assisted setup' }]}
                  disabled={saving}
                  onValueChange={value => {
                    setConfigure(value === 'configure')
                    if (value !== 'configure') setAggregate(value)
                    setGroup('')
                    setDenominator('')
                  }} />
              </div>
              {!configure && choices.needsMeasure && (
                <div className="grid min-w-0 gap-1.5">
                  <label htmlFor="file-measure" className="font-semibold">
                    {choices.rate ? 'Numerator' : 'Measure'}
                  </label>
                  <Select id="file-measure" value={measure} options={choices.measureOptions}
                    placeholder="Choose a number" disabled={saving}
                    onValueChange={value => {
                      setMeasure(value)
                      if (group === value) setGroup('')
                      if (denominator === value) setDenominator('')
                    }} />
                </div>
              )}
              {!configure && choices.rate && (
                <div className="grid min-w-0 gap-1.5">
                  <label htmlFor="file-denominator" className="font-semibold">Denominator</label>
                  <Select id="file-denominator" value={denominator} options={choices.denominatorOptions}
                    placeholder="Choose a number" disabled={saving}
                    onValueChange={value => {
                      setDenominator(value)
                      if (group === value) setGroup('')
                    }} />
                </div>
              )}
              {!configure && aggregate && (
                <div className="grid min-w-0 gap-1.5">
                  <label htmlFor="file-group" className="font-semibold">Group by</label>
                  <Select id="file-group" value={group} options={choices.groupOptions}
                    disabled={saving} onValueChange={setGroup} />
                </div>
              )}
            </div>
          )}
          {manual && !configure && choices.rate && (
            <p className="max-w-3xl text-[var(--muted)]">
              The rate shows the numerator total divided by the denominator total as a percentage.
              Filters recalculate both totals. A zero denominator leaves the rate blank.
            </p>
          )}
          <p className="max-w-3xl text-[var(--muted)]">
            {configure ? 'The Configurator sends schema details, sample values and your replies to the workspace model to build definitions.'
              : createReport
                ? 'Saves this dataset and opens a private report. Detail previews show up to 200 rows, 20,000 cells or 1 MB, whichever comes first. No model call.'
                : 'Saves a dataset with editable column definitions. No model call.'}
          </p>
          {preview.model_setup && (
            <p className="max-w-3xl text-[var(--muted)]">
              You can view, filter and refresh reports without a model. Chat and assisted setup need one.{' '}
              <ModelSetupHint setup={preview.model_setup} />
            </p>
          )}
        </fieldset>
      )}
      {error && <Banner variant="negative">{error}</Banner>}
      <div className="flex flex-wrap items-center gap-4 border-t border-[var(--rule)] pt-4">
        <Button type="submit" disabled={saving || missingChoice || (!replacement && !name.trim())}>
          {saving ? 'Saving…' : submitLabel}
        </Button>
        <p className="text-[length:var(--text-small)] text-[var(--muted)]">Only the selected data is stored. Refreshes use these rows until you replace the file.</p>
      </div>
    </form>
  )
}
