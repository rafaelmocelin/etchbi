import userEvent from '@testing-library/user-event'
import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import example from '../../../../shared/portable-report/example.etchbi.json'
import { PortableViewer } from '../PortableViewer'

const originalUrl = window.location.href
afterEach(() => {
  window.history.replaceState(null, '', originalUrl)
})

it('opens the bundled example once and lets the reader close and reopen it', () => {
  window.history.replaceState(null, '', '?example=1')
  render(<PortableViewer />)
  expect(screen.getByRole('heading', { name: example.title })).toBeVisible()
  expect(screen.getByText('Synthetic example')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Close report' }))
  fireEvent.click(screen.getByRole('button', { name: 'Try example' }))
  expect(screen.getByRole('heading', { name: example.title })).toBeVisible()
})

it.each(['', '?example=0', '?example=true'])('keeps the welcome screen for "%s"', (search) => {
  window.history.replaceState(null, '', '/etchbi-report.html' + search)
  render(<PortableViewer />)
  expect(screen.getByRole('button', { name: 'Try example' })).toBeVisible()
})

it('combines, removes and clears filters and opens a local CSV', async () => {
  const user = userEvent.setup()
  window.history.replaceState(null, '', '?example=1')
  render(<PortableViewer />)
  async function choose(name: string, option: string) {
    await user.click(screen.getByRole('combobox', { name }))
    await user.click(screen.getByRole('option', { name: option }))
  }
  await choose('Value', 'Cedar')
  await choose('Period', 'Last 7 days')
  expect(screen.getByText('7 of 56 rows')).toBeVisible()
  expect(screen.getAllByText(/vs prior period/).length).toBeGreaterThan(0)
  await choose('Filter by', 'Day')
  await choose('Value', '2026-11-29')
  expect(screen.getByText('1 of 56 rows')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Remove Site filter' }))
  expect(screen.getByText('4 of 56 rows')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Clear all' }))
  expect(screen.getByText('56 rows')).toBeVisible()
  expect(screen.queryByText(/vs prior period/)).toBeNull()
  const file = new File([], 'orders.csv')
  Object.defineProperty(file, 'arrayBuffer', {
    value: async () => new TextEncoder().encode('region,units\nWest,52').buffer,
  })
  await user.upload(screen.getByLabelText('Choose a Portable EtchBI Report'), file)
  expect(await screen.findByRole('heading', { name: 'Local file · orders.csv' })).toBeVisible()
  expect(screen.getByText(/Numbers stay in this browser/)).toBeVisible()
})
