// Run after build:portable. This journey uses a real file without a web server or login.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { chromium, expect } from '@playwright/test'

const kit = process.argv[2] && pathToFileURL(path.resolve(process.argv[2]) + path.sep)
const fixtures = new URL('../../shared/portable-report/', import.meta.url)
const file = new URL('etchbi-report.html', kit || new URL('../dist/', import.meta.url))
const sample = new URL('example.etchbi.json', kit || fixtures)
const report = JSON.parse(await readFile(sample, 'utf8'))
const browser = await chromium.launch({ channel: process.env.ETCHBI_BROWSER_CHANNEL || undefined })
try {
  const page = await browser.newPage({ offline: true })
  const errors = []
  page.on('request', (request) => {
    if (request.url() !== file.href) errors.push(request.url())
  })
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('console', (entry) => {
    if (entry.type() === 'error') errors.push(entry.text())
  })
  const button = (name) => page.getByRole('button', { name, exact: true })
  const upload = page.locator('input[type=file]')
  await page.goto(file.href)
  await button('Try example').click()
  await expect(page.getByRole('heading', { name: report.title })).toBeVisible()
  await expect(page.getByText('20,932', { exact: true })).toBeVisible()
  const rate = page.getByRole('region', { name: 'Click-through rate', exact: true })
  await expect(rate).toContainText('2.8%')
  await button('Next').click()
  await expect(page.getByText('21–40 of 56')).toBeVisible()
  await page.getByRole('combobox', { name: 'Value' }).click()
  await page.getByRole('option', { name: 'Cedar' }).click()
  await expect(page.getByText('14 of 56 rows')).toBeVisible()
  await expect(page.getByRole('region', { name: 'Search clicks', exact: true })).toContainText(
    '8,644',
  )
  await expect(rate).toContainText('3.13%')
  await expect(page.getByText('Summary for the unfiltered snapshot')).toBeVisible()
  await button('Clear all').click()
  await expect(page.getByText('1–20 of 56')).toBeVisible()
  await expect(rate).toContainText('2.8%')
  await page.getByText('Definitions', { exact: true }).click()
  await expect(page.getByText(report.definitions.day)).toBeVisible()
  await button('Close report').click()
  await expect(page.getByText(report.summary)).toHaveCount(0)
  await upload.setInputFiles(fileURLToPath(new URL('categories.etchbi.json', fixtures)))
  const total = page.getByRole('region', { name: 'Total units', exact: true })
  for (const [name, amount] of [['"A "', 10], ['A', 20], ['Empty text', 30], ['Missing', 40], ['"Missing"', 50]]) {
    await page.getByRole('combobox', { name: 'Value' }).click()
    await page.getByRole('option', { name, exact: true }).click()
    await expect(total).toContainText(String(amount))
    await expect(page.getByRole('cell', { name, exact: true })).toBeVisible()
  }
  await button('Close report').click()
  await upload.setInputFiles(fileURLToPath(sample))
  await expect(page.getByRole('heading', { name: report.title })).toBeVisible()
  await upload.setInputFiles({
    name: 'bad.etchbi.json',
    mimeType: 'application/json',
    buffer: Buffer.from('{'),
  })
  await expect(page.getByRole('alert')).toContainText('invalid JSON')
  await button('Close report').click()
  await page.getByText('Paste report JSON').click()
  const paste = page.getByLabel('Report JSON', { exact: true })
  await paste.fill('{“version”:1}')
  await button('Open pasted report').click()
  await expect(page.getByRole('alert')).toContainText('straight quotes')
  await expect(paste).toBeFocused()
  const text = '<img src="https://example.invalid" onerror="alert(0)">'
  await paste.fill(['```json', JSON.stringify({ ...report, summary: text }), '```'].join('\n'))
  await button('Open pasted report').click()
  await expect(page.getByText(text, { exact: true })).toBeVisible()
  await expect(page.locator('img')).toHaveCount(0)
  await page.getByText('Read the prompt').click()
  const prompt = page.getByLabel('Report prompt', { exact: true })
  await expect(prompt).toHaveValue(/Stay in this session/)
  await button('Approved export').click()
  await expect(prompt).toHaveValue(/\.etchbi\.json/)
  await button('Copy prompt').click()
  await expect(page.getByText(/Prompt (copied|selected)/)).toBeVisible()
  await page.setViewportSize({ width: 375, height: 780 })
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 375)
  await page.emulateMedia({ media: 'print' })
  await expect(page.getByRole('heading', { name: report.title })).toBeVisible()
  await expect(button('Copy prompt')).toBeHidden()
  await page.emulateMedia({ media: 'screen' })
  await page.evaluate(() => {
    const dataTransfer = new DataTransfer()
    const csv = [
      'Day,Site,Region,Units',
      '2024-02-22,Café,West,10',
      '2024-02-29,Café,West,15',
      '2024-02-29,Café,East,42',
      '2024-02-29,Harbor,West,55',
    ].join('\r\n')
    dataTransfer.items.add(new File([csv], 'orders.csv', { type: 'text/csv' }))
    document.querySelector('main').dispatchEvent(new DragEvent('drop', { bubbles: true, dataTransfer }))
  })
  await expect(page.getByRole('heading', { name: 'Local file · orders.csv' })).toBeVisible()
  async function choose(name, option) {
    await page.getByRole('combobox', { name, exact: true }).click()
    await page.getByRole('option', { name: option, exact: true }).click()
  }
  await choose('Value', 'Café')
  await choose('Filter by', 'Region')
  await choose('Value', 'West')
  await choose('Period', 'Last 7 days')
  await expect(page.getByText('1 of 4 rows')).toBeVisible()
  await expect(page.getByText('+5 (+50.0%) vs prior period 10')).toBeVisible()
  for (const width of [390, 1280]) {
    await page.setViewportSize({ width, height: 800 })
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width)
    await expect(button('Remove Site filter')).toBeVisible()
    await expect(button('Remove Region filter')).toBeVisible()
  }
  await page.emulateMedia({ media: 'print' })
  await expect(page.getByRole('combobox')).toHaveCount(0)
  await expect(button('Clear all')).toBeHidden()
  await expect(page.getByText('Site = Café')).toBeVisible()
  await expect(page.getByText(/2024-02-23 – 2024-02-29/)).toBeVisible()
  assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0)
  assert.deepEqual(errors, [])
  console.log('Offline Report passed. No external requests, page errors or browser storage.')
} finally {
  await browser.close()
}
