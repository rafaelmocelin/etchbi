import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'

import { CapabilityProvider } from '@/lib/CapabilityContext'
import { authFetch } from '@/lib/auth'
import { FileImportPage } from '../FileImportPage'
import { FileSourceSettings } from '../FileSourceSettings'
import type { FileSource, ImportPreview } from '../importModel'

vi.mock('@/lib/auth', () => ({ authFetch: vi.fn(), getActiveWorkspaceId: () => 'ws' }))
const request = vi.mocked(authFetch)
const source: FileSource = {
  name: 'Items', format: 'csv', selection_label: null, row_count: 2, as_of: null,
  digest: 'before', imported_at: '2026-10-12T12:00:00Z',
}
const file = new File(['items'], 'Orders.csv')
const preview: ImportPreview = {
  digest: 'reviewed', format: 'csv', options: [], selection: 0, row_count: 2,
  columns: [{ name: 'site', data_type: 'text' }, { name: 'amount', source_name: 'Amount $', data_type: 'numeric' }],
  rows: [['Cedar', '4.05'], ['Harbor', '0.00']], warnings: [], report: null,
}

function Location() {
  const { pathname, search } = useLocation()
  return <p>{pathname + search}</p>
}

function show(replaceId: string | null = null) {
  render(
    <MemoryRouter initialEntries={['/datasets/new']}>
      <Routes>
        <Route path="/datasets/new" element={(
          <CapabilityProvider session={{ capabilities: ['manage_workspace'] }}>
            <FileImportPage replaceId={replaceId} />
          </CapabilityProvider>
        )} />
        <Route path="*" element={<Location />} />
      </Routes>
    </MemoryRouter>,
  )
}

function attach(selected: File = file) {
  fireEvent.change(screen.getByLabelText('File to preview'), { target: { files: [selected] } })
}

beforeEach(() => { request.mockReset() })

it('keeps the report choices usable on an installation with no model', async () => {
  const user = userEvent.setup()
  request.mockResolvedValueOnce(Response.json({ ...preview, model_setup: 'workspace' }))
  show()
  attach()
  expect(await screen.findByRole('link', { name: /Set up a model/ })).toHaveAttribute('href', '/workspace/settings')
  expect(screen.getByRole('button', { name: 'Create private report' })).toBeEnabled()
  await user.click(screen.getByRole('combobox', { name: 'Set up dataset' }))
  expect(screen.queryByRole('option', { name: 'Model-assisted setup' })).not.toBeInTheDocument()
  expect(screen.getByRole('option', { name: 'Report · Sum' })).toBeInTheDocument()
  expect(request).toHaveBeenCalledOnce()
})

it('uploads a bounded preview then sends the chosen report and exact approved bytes', async () => {
  const user = userEvent.setup()
  request.mockResolvedValueOnce(Response.json(preview)).mockResolvedValueOnce(Response.json({
    dataset_id: 'items', report_id: 'sales', configurator_state: 'ready', refresh_queued: 0,
  }))
  show()
  expect(screen.getByText('Download offline viewer')).toHaveAttribute('download', 'etchbi-report.html')
  attach()
  expect(await screen.findByText('Cedar')).toBeInTheDocument()
  expect(screen.getByRole('columnheader', { name: 'Amount $ amount · numeric' })).toBeInTheDocument()
  expect(request).toHaveBeenCalledOnce()
  await user.click(screen.getByRole('combobox', { name: 'Set up dataset' }))
  await user.click(screen.getByRole('option', { name: 'Report · Sum' }))
  const submit = screen.getByRole('button', { name: 'Create private report' })
  expect(submit).toBeDisabled()
  await user.click(screen.getByRole('combobox', { name: 'Measure' }))
  await user.click(screen.getByRole('option', { name: 'Amount $ (amount)' }))
  await user.click(screen.getByRole('combobox', { name: 'Group by' }))
  await user.click(screen.getByRole('option', { name: 'site' }))
  await user.click(submit)
  expect(await screen.findByText('/datasets/items/reports/sales?view=draft')).toBeInTheDocument()
  expect(request.mock.calls[0][0]).toBe('/api/workspaces/ws/imports/preview')
  expect(request.mock.calls[1][0]).toBe('/api/workspaces/ws/imports')
  const init = request.mock.calls[1][1]!
  expect(init.headers).toEqual({ 'X-EtchBI-Import': '1' })
  expect(Object.fromEntries(init.body as FormData)).toEqual({
    file, name: 'Orders', selection: '0', digest: 'reviewed', mode: 'ready',
    aggregate: 'sum', x: 'site', y: 'amount',
  })
})

it('allows recovery from an invalid first sheet and does not send stale chart choices to setup', async () => {
  const user = userEvent.setup()
  const options = ['Empty', 'Items']
  request.mockResolvedValueOnce(Response.json({ detail: { message: 'Missing headings', options } }, { status: 422 }))
    .mockResolvedValueOnce(Response.json({ ...preview, options, selection: 1, warnings: ['Formula cells left empty.'] }))
    .mockResolvedValueOnce(Response.json({ dataset_id: 'd', report_id: null, configurator_state: 'pending' }))
  show()
  attach(new File(['data'], 'Items.xlsx'))
  expect(await screen.findByRole('alert')).toHaveTextContent('Missing headings')
  await user.click(screen.getByRole('combobox', { name: 'Worksheet' }))
  await user.click(screen.getByRole('option', { name: 'Items' }))
  expect(await screen.findByText('Formula cells left empty.')).toBeInTheDocument()
  await user.click(screen.getByRole('combobox', { name: 'Set up dataset' }))
  await user.click(screen.getByRole('option', { name: 'Model-assisted setup' }))
  expect(screen.getByText(/sends schema details/)).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Start setup' }))
  expect(await screen.findByText('/datasets/d/configure')).toBeInTheDocument()
  const form = request.mock.calls[2][1]!.body as FormData
  expect(form.get('selection')).toBe('1')
  expect(form.get('mode')).toBe('configure')
  expect(form.has('aggregate')).toBe(false)
})

it('discards out-of-order responses and removes approval when a subsequent file is invalid', async () => {
  let resolve!: (value: Response) => void
  const pending = new Promise<Response>(done => { resolve = done })
  request.mockReturnValueOnce(pending).mockResolvedValueOnce(Response.json(preview))
  show()
  attach(new File(['empty'], 'Old.csv'))
  attach()
  expect(await screen.findByText('Cedar')).toBeInTheDocument()
  expect(request.mock.calls[0][1]?.signal?.aborted).toBe(true)
  await act(async () => resolve(Response.json({ ...preview, rows: [['Stale', 1]] })))
  expect(screen.queryByText('Stale')).not.toBeInTheDocument()
  attach(new File(['data'], 'Items.xlsm'))
  expect(screen.getByRole('alert')).toHaveTextContent(/XLSX/)
  expect(screen.queryByLabelText('Dataset name')).not.toBeInTheDocument()
  expect(request).toHaveBeenCalledTimes(2)
})

it('requires a new review after a concurrent replacement and leaves a safe way back', async () => {
  request.mockResolvedValueOnce(Response.json({ id: 'd', can_manage_access: true, file_source: source }, { headers: { ETag: 'v1' } }))
    .mockResolvedValueOnce(Response.json(preview))
    .mockResolvedValueOnce(Response.json({ detail: 'Reload this dataset.' }, { status: 409 }))
  show('d')
  await screen.findByText('Choose file')
  attach()
  fireEvent.click(await screen.findByRole('button', { name: 'Replace rows' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Reload this dataset.')
  expect(request.mock.calls[2][1]?.method).toBe('PUT')
  const form = request.mock.calls[2][1]!.body as FormData
  expect(form.get('previous_digest')).toBe('before')
  expect(form.get('digest')).toBe('reviewed')
  expect(screen.getByRole('link', { name: 'Dataset settings' })).toHaveAttribute('href', '/datasets/d/settings')
})

it('requires explicit removal confirmation and retains the file on a conflict', async () => {
  request.mockResolvedValueOnce(Response.json({ detail: 'Remove saved work first.' }, { status: 409 }))
  const user = userEvent.setup()
  render(<MemoryRouter><FileSourceSettings file={source} datasetId="d" /></MemoryRouter>)
  expect(screen.getByRole('link', { name: 'Replace file' })).toHaveAttribute('href', '/datasets/new?source=file&replace=d')
  await user.click(screen.getByRole('button', { name: 'Remove dataset' }))
  expect(request).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'Delete permanently' }))
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Remove saved work first.'))
  expect(request).toHaveBeenCalledWith('/api/workspaces/ws/imports/d', {
    method: 'DELETE', headers: { 'X-EtchBI-Digest': 'before' },
  })
})


it('verifies an older export before allowing a replacement with the new digest', async () => {
  function settings(version: number, digest: string) {
    return Response.json({
      id: 'd', can_manage_access: true, file_source: { ...source, parser_version: version, digest },
    }, { headers: { ETag: 'v1' } })
  }
  request.mockResolvedValueOnce(settings(1, 'legacy'))
    .mockResolvedValueOnce(Response.json(preview))
    .mockResolvedValueOnce(Response.json({ dataset_id: 'd' }))
    .mockResolvedValueOnce(settings(2, 'verified'))
    .mockResolvedValueOnce(Response.json({ ...preview, digest: 'new' }))
    .mockResolvedValueOnce(Response.json({ dataset_id: 'd' }))
  show('d')
  await screen.findByText(/choose the original file/i)
  attach()
  fireEvent.click(await screen.findByRole('button', { name: 'Verify original file' }))
  await screen.findByText(/original headings verified/i)
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  expect((request.mock.calls[2][1]!.body as FormData).get('previous_digest')).toBe('legacy')
  attach(new File(['new rows'], 'Sales.csv'))
  fireEvent.click(await screen.findByRole('button', { name: 'Replace rows' }))
  await screen.findByText('/datasets/d/settings')
  expect((request.mock.calls[5][1]!.body as FormData).get('previous_digest')).toBe('verified')
})

it('describes the filtered rate and submits the reviewed numerator and denominator', async () => {
  const user = userEvent.setup()
  const traffic = {
    ...preview,
    columns: ['site', 'clicks', 'views'].map(name => ({
      name, data_type: name === 'site' ? 'text' : 'bigint',
    })),
    rows: [['Small', 1, 2], ['Large', 9, 98]],
  }
  request.mockResolvedValueOnce(Response.json(traffic)).mockResolvedValueOnce(Response.json({
    dataset_id: 'items', report_id: 'traffic', configurator_state: 'ready', refresh_queued: 0,
  }))
  show()
  attach()
  async function select(name: string, option: string) {
    await user.click(await screen.findByRole('combobox', { name }))
    await user.click(screen.getByRole('option', { name: option }))
  }
  await select('Set up dataset', 'Report · Rate')
  const submit = screen.getByRole('button', { name: 'Create private report' })
  await select('Numerator', 'clicks')
  expect(submit).toBeDisabled()
  await select('Denominator', 'views')
  await select('Group by', 'site')
  expect(screen.getByText(/zero denominator/i)).toBeVisible()
  await select('Numerator', 'views')
  expect(submit).toBeDisabled()
  await select('Numerator', 'clicks')
  await select('Denominator', 'views')
  await user.click(submit)
  expect(await screen.findByText('/datasets/items/reports/traffic?view=draft')).toBeInTheDocument()
  expect(Object.fromEntries(request.mock.calls[1][1]!.body as FormData)).toMatchObject({
    aggregate: 'ratio', x: 'site', y: 'clicks', denominator: 'views',
  })
})

function replacementWorkbook() {
  request.mockResolvedValueOnce(Response.json({
    id: 'd', can_manage_access: true,
    file_source: { ...source, format: 'xlsx', selection_label: 'Sales ledger' },
  }, { headers: { ETag: 'v1' } }))
}

it('previews by saved worksheet name once and submits only its reviewed numeric index', async () => {
  replacementWorkbook()
  request.mockResolvedValueOnce(Response.json({
    ...preview, format: 'xlsx', options: ['Archive', 'Sales ledger'], selection: 1,
  })).mockResolvedValueOnce(Response.json({
    dataset_id: 'd', report_id: null, configurator_state: 'ready', refresh_queued: 1,
  }))
  show('d')
  await screen.findByText('Choose file')
  attach(new File(['bytes'], 'Next.XLSX'))
  const replace = await screen.findByRole('button', { name: 'Replace rows' })
  expect(request).toHaveBeenCalledTimes(2)
  const before = request.mock.calls[1][1]!.body as FormData
  expect(before.get('selection_label')).toBe('Sales ledger')
  expect(before.has('selection')).toBe(false)
  expect(screen.getByRole('combobox', { name: 'Worksheet' })).toHaveTextContent('Sales ledger')
  fireEvent.click(replace)
  await waitFor(() => expect(request).toHaveBeenCalledTimes(3))
  const save = request.mock.calls[2][1]!.body as FormData
  expect(save.get('selection')).toBe('1')
  expect(save.has('selection_label')).toBe(false)
  expect(save.get('digest')).toBe('reviewed')
})

it('allows a deliberate switch when the saved worksheet is missing, even with one option', async () => {
  const user = userEvent.setup()
  const options = ['New ledger']
  replacementWorkbook()
  request.mockResolvedValueOnce(Response.json({
    detail: { message: 'Choose a worksheet.', options },
  }, { status: 422 })).mockResolvedValueOnce(Response.json({ ...preview, format: 'xlsx', options }))
  show('d')
  await screen.findByText('Choose file')
  attach(new File(['bytes'], 'Latest.xlsx'))
  expect(await screen.findByRole('alert')).toHaveTextContent('Choose a worksheet.')
  expect(screen.queryByRole('button', { name: 'Replace rows' })).toBeNull()
  const select = screen.getByRole('combobox', { name: 'Worksheet' })
  expect(select).not.toHaveTextContent('New ledger')
  await user.click(select)
  await user.click(screen.getByRole('option', { name: 'New ledger' }))
  expect(await screen.findByRole('button', { name: 'Replace rows' })).toBeEnabled()
  const explicit = request.mock.calls[2][1]!.body as FormData
  expect(explicit.get('selection')).toBe('0')
  expect(explicit.has('selection_label')).toBe(false)
})
