import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { ReportCard } from '../ReportCard'
import { readReport } from '../report'

const link = 'https://example.org/datasets/d1/reports/r1?view=published'
const data = {
  kind: 'report',
  title: 'Outbound volume',
  version: 2,
  id: 'r1',
  dataset_id: 'd1',
  link,
  refresh_status: 'failed',
  visuals: [
    {
      title: 'Units shipped',
      status: 'current',
      rows: [{ shipped: '4102' }],
      widget_spec: { widget: 'single_number', value_key: 'shipped', value: 'old number' },
    },
    {
      title: 'Units by hub',
      status: 'current',
      rows: [
        { hub: 'West', shipped: '1700', late: 5 },
        { hub: 'East', shipped: '2402', late: 2 },
      ],
      widget_spec: { widget: 'ranked_breakdown', label_key: 'hub', value_key: 'shipped' },
    },
    { title: 'Drivers', status: 'failed', rows: null, widget_spec: null },
    { title: 'Routes', status: 'not_refreshed', rows: null, widget_spec: null },
  ],
}

it('shows the current figures and allows keyboard inspection, table reading and view changes', async () => {
  const user = userEvent.setup()
  render(<ReportCard report={readReport(data)!} />)
  expect(screen.getByRole('heading', { name: data.title })).toBeVisible()
  expect(screen.getByText('4,102')).toBeVisible()
  expect(screen.queryByText('old number')).toBeNull()
  expect(screen.getByText(/Some views could not refresh/)).toBeVisible()
  const hub = screen.getByRole('button', { name: /West.*1,700/ })
  hub.focus()
  await user.keyboard('{Enter}')
  expect(hub).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByText('Late')).toBeVisible()
  expect(screen.getByText('5')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Show table' }))
  expect(screen.getByText('2 rows')).toBeVisible()
  const table = within(screen.getByRole('table', { name: 'Units by hub' }))
  expect(table.getByRole('row', { name: 'West 1,700 5' })).toHaveAttribute('aria-current', 'true')
  expect(table.getByRole('row', { name: 'East 2,402 2' })).toBeVisible()
  screen.getByRole('tab', { name: 'Units by hub' }).focus()
  await user.keyboard('{ArrowRight}')
  expect(await screen.findByText(/This view failed to refresh/)).toBeVisible()
  expect(screen.queryByRole('table')).toBeNull()
  await user.keyboard('{ArrowRight}')
  expect(await screen.findByText(/The refresh stopped/)).toBeVisible()
})

it('requests only the Report link on explicit activation and handles a host refusal', async () => {
  const user = userEvent.setup()
  const open = vi.fn().mockResolvedValue(false)
  render(<ReportCard report={readReport(data)!} openLink={open} />)
  expect(open).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'Open in EtchBI' }))
  expect(open).toHaveBeenCalledExactlyOnceWith(link)
  expect(screen.getByText(/Use the Report link/)).toBeVisible()
  expect(screen.queryByRole('link')).toBeNull()
})

it('keeps an empty report legible and inert if the host has no link support', () => {
  render(<ReportCard report={readReport({ ...data, visuals: [], refresh_status: 'refreshed' })!} />)
  expect(screen.getByText(/no views/)).toBeVisible()
  expect(screen.queryByRole('button')).toBeNull()
  expect(screen.getByText(/Use the Report link/)).toBeVisible()
})
