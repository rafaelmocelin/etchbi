import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'

import * as api from '../../api'
import { ShareDialog } from '../ShareDialog'

vi.mock('../../api', async (importOriginal) => ({
  ...await importOriginal<typeof api>(),
  getDashboardShares: vi.fn(),
  createDashboardShareLink: vi.fn(),
  grantDashboardViewer: vi.fn(),
  updateDashboardVisibility: vi.fn(),
}))

const report: api.HydratedDashboard = {
  id: 'orders', workspace_id: 'team', dataset_id: 'sales', title: 'Orders',
  visibility: 'private', layout: [], version: 4, soft_deleted_at: null,
  created_at: '2026-12-01T00:00:00Z', created_by: 'author', published_version: 1,
}
const link = { id: 'one', created_at: report.created_at, expires_at: null, share_url: null }
const viewer: api.DashboardShareViewer = {
  id: 'sam', display_name: 'Sam', email: 'sam@example.test', role: 'viewer',
  has_dataset_access: true, has_viewer_grant: false,
}

function pending<T>() {
  let resolve!: (result: T) => void
  let reject!: (error: Error) => void
  const promise = new Promise<T>((ok, fail) => { resolve = ok; reject = fail })
  return { promise, resolve, reject }
}

function setup() {
  const onOpenChange = vi.fn()
  const onUpdated = vi.fn()
  const show = (open: boolean, dashboard = report) => (
    <ShareDialog open={open} workspaceId={dashboard.workspace_id} dashboard={dashboard}
      onOpenChange={onOpenChange} onUpdated={onUpdated} />
  )
  const { rerender } = render(show(true))
  const user = userEvent.setup()
  async function reopen(dashboard = report) {
    await user.keyboard('{Escape}')
    expect(onOpenChange).toHaveBeenCalledWith(false)
    rerender(show(false))
    onOpenChange.mockClear()
    rerender(show(true, dashboard))
  }
  return { user, reopen, onOpenChange, onUpdated, rerender: (r: api.HydratedDashboard) => rerender(show(true, r)) }
}

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(api.getDashboardShares).mockResolvedValue({ viewers: [viewer], links: [] })
})

it('shows the live link once, without replaying the one-time URL from a dismissed dialog', async () => {
  const request = pending<api.DashboardShareLink>()
  vi.mocked(api.createDashboardShareLink).mockReturnValue(request.promise)
  const { user, reopen } = setup()
  await user.click(await screen.findByRole('button', { name: 'Create link' }))
  vi.mocked(api.getDashboardShares).mockResolvedValue({ viewers: [viewer], links: [link] })
  await reopen()
  await act(async () => request.resolve({ ...link, share_url: 'https://example.test/one' }))
  await screen.findByText(/One active workspace link/)
  expect(screen.getAllByRole('button', { name: 'Revoke' })).toHaveLength(1)
  expect(screen.queryByRole('button', { name: 'Copy link' })).toBeNull()
  expect(screen.queryByLabelText(/^Share URL/)).toBeNull()
})

it('reads the current audience after the previous grant settles, without a stale receipt', async () => {
  const request = pending<api.DashboardShareViewer>()
  vi.mocked(api.grantDashboardViewer).mockReturnValue(request.promise)
  const { user, reopen } = setup()
  await user.click(await screen.findByRole('button', { name: 'Grant view' }))
  await reopen()
  expect(screen.queryByText('No direct access.')).toBeNull()
  vi.mocked(api.getDashboardShares).mockResolvedValue({
    viewers: [{ ...viewer, has_viewer_grant: true }], links: [],
  })
  await act(async () => request.resolve({ ...viewer, has_viewer_grant: true }))
  expect(await screen.findByText('Can read by name.')).toBeVisible()
  expect(screen.queryByText(/Added a named grant/)).toBeNull()
})

it('keeps an earlier visibility save from closing or updating another Report', async () => {
  const request = pending<api.HydratedDashboard>()
  vi.mocked(api.updateDashboardVisibility).mockReturnValue(request.promise)
  const { user, reopen, onOpenChange, onUpdated } = setup()
  await user.click(await screen.findByRole('radio', { name: /Dataset members/ }))
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  await reopen({ ...report, id: 'refunds', title: 'Refunds' })
  await screen.findByText('No direct access.')
  await act(async () => request.resolve({ ...report, visibility: 'dataset', version: 5 }))
  expect(onUpdated).not.toHaveBeenCalled()
  expect(onOpenChange).not.toHaveBeenCalled()
  expect(screen.getByRole('radio', { name: /Private/ })).toBeChecked()
})

it('preserves an already issued link while unrelated Report details change', async () => {
  vi.mocked(api.createDashboardShareLink).mockResolvedValue({
    ...link, share_url: 'https://example.test/one',
  })
  const { user, rerender } = setup()
  await user.click(await screen.findByRole('button', { name: 'Create link' }))
  await screen.findByLabelText('Share URL one')
  vi.mocked(api.getDashboardShares).mockResolvedValue({ viewers: [viewer], links: [link] })
  await act(async () => rerender({ ...report, title: 'Order totals' }))
  expect(screen.getByLabelText('Share URL one')).toHaveValue('https://example.test/one')
})

it('reloads the audience without a stale error after a dismissed write fails', async () => {
  const request = pending<api.DashboardShareViewer>()
  vi.mocked(api.grantDashboardViewer).mockReturnValue(request.promise)
  const { user, reopen } = setup()
  await user.click(await screen.findByRole('button', { name: 'Grant view' }))
  await reopen()
  await act(async () => request.reject(new Error('offline')))
  expect(await screen.findByRole('button', { name: 'Grant view' })).toBeEnabled()
  expect(screen.queryByRole('alert')).toBeNull()
})

it.each([4, 6])('applies a dismissed visibility save only if the Report is still current (v%i)', async (version) => {
  const request = pending<api.HydratedDashboard>()
  vi.mocked(api.updateDashboardVisibility).mockReturnValue(request.promise)
  const { user, reopen, onOpenChange, onUpdated } = setup()
  await user.click(await screen.findByRole('radio', { name: /Dataset members/ }))
  await user.click(screen.getByRole('button', { name: 'Save changes' }))
  await reopen({ ...report, version })
  const saved = { ...report, visibility: 'dataset' as const, version: 5 }
  await act(async () => request.resolve(saved))
  if (version < saved.version) expect(onUpdated).toHaveBeenCalledWith(saved)
  else expect(onUpdated).not.toHaveBeenCalled()
  expect(onOpenChange).not.toHaveBeenCalled()
  expect(await screen.findByRole('button', { name: 'Done' })).toBeEnabled()
})

it('discards a staged audience change without suggesting a saved grant can be cancelled', async () => {
  vi.mocked(api.grantDashboardViewer).mockResolvedValue({ ...viewer, has_viewer_grant: true })
  const { user, onOpenChange } = setup()
  await user.click(await screen.findByRole('button', { name: 'Grant view' }))
  await user.click(screen.getByRole('radio', { name: /Dataset members/ }))
  await user.click(screen.getByRole('button', { name: 'Discard audience change' }))
  expect(screen.getByRole('radio', { name: /Private/ })).toBeChecked()
  expect(screen.getByText('Can read by name.')).toBeVisible()
  expect(api.updateDashboardVisibility).not.toHaveBeenCalled()
  expect(screen.queryByRole('button', { name: 'Cancel' })).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Done' }))
  expect(onOpenChange).toHaveBeenCalledWith(false)
})
