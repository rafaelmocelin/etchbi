import { authFetch, getActiveWorkspaceId } from '@/lib/auth'
import type { ImportMode, ImportPreview, ImportResult, QuickReport, SourceSelection } from './importModel'

export class ImportApiError extends Error {
  readonly status: number
  readonly options?: string[]

  constructor(message: string, status: number, options?: string[]) {
    super(message)
    this.status = status
    this.options = options
    this.name = 'ImportApiError'
  }
}

interface ReviewedUpload extends SourceSelection {
  selection: number
  digest: string
}

interface NewImport extends ReviewedUpload {
  name: string
  mode: ImportMode
  quickReport: QuickReport | null
}

interface ReplacementImport extends ReviewedUpload {
  datasetId: string
  previousDigest: string
}

function importsPath(datasetId?: string): string {
  const base = `/api/workspaces/${encodeURIComponent(getActiveWorkspaceId())}/imports`
  return datasetId ? `${base}/${encodeURIComponent(datasetId)}` : base
}

function uploadForm(upload: SourceSelection | ReviewedUpload): FormData {
  const body = new FormData()
  body.set('file', upload.file)
  if (typeof upload.selection === 'string') body.set('selection_label', upload.selection)
  else body.set('selection', String(upload.selection))
  if ('digest' in upload) body.set('digest', upload.digest)
  return body
}

async function checkResponse(response: Response): Promise<void> {
  if (response.ok) return

  const body = await response.json().catch(() => null) as { detail?: unknown } | null
  const detail = body?.detail
  if (typeof detail === 'string') throw new ImportApiError(detail, response.status)
  if (detail && typeof detail === 'object' && 'message' in detail && typeof detail.message === 'string') {
    const options = 'options' in detail && Array.isArray(detail.options)
      && detail.options.every((option: unknown) => typeof option === 'string')
      ? detail.options as string[]
      : undefined
    throw new ImportApiError(detail.message, response.status, options)
  }

  throw new ImportApiError(`The request failed (HTTP ${response.status}).`, response.status)
}

export async function previewImport(upload: SourceSelection, signal?: AbortSignal): Promise<ImportPreview> {
  const response = await authFetch(`${importsPath()}/preview`, {
    method: 'POST',
    headers: { 'X-EtchBI-Import': '1' },
    body: uploadForm(upload),
    signal,
  })
  await checkResponse(response)
  return response.json()
}

export async function createImport(upload: NewImport): Promise<ImportResult> {
  const body = uploadForm(upload)
  body.set('name', upload.name)
  body.set('mode', upload.mode)
  const report = upload.mode === 'ready' ? upload.quickReport : null
  if (report) {
    body.set('aggregate', report.aggregate)
    if (report.x) body.set('x', report.x)
    if (report.y) body.set('y', report.y)
    if (report.denominator) body.set('denominator', report.denominator)
  }
  const response = await authFetch(importsPath(), {
    method: 'POST', headers: { 'X-EtchBI-Import': '1' }, body,
  })
  await checkResponse(response)
  return response.json()
}

export async function replaceImport(upload: ReplacementImport): Promise<ImportResult> {
  const body = uploadForm(upload)
  body.set('previous_digest', upload.previousDigest)
  const response = await authFetch(importsPath(upload.datasetId), {
    method: 'PUT', headers: { 'X-EtchBI-Import': '1' }, body,
  })
  await checkResponse(response)
  return response.json()
}

export async function removeImport(datasetId: string, digest: string): Promise<void> {
  const response = await authFetch(importsPath(datasetId), {
    method: 'DELETE',
    headers: { 'X-EtchBI-Digest': digest },
  })
  await checkResponse(response)
}
