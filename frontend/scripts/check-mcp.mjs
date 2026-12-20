// Run after build:mcp. Pass a directory to keep synthetic screenshots outside Git.
import assert from 'node:assert/strict'
import { mkdir, readFile } from 'node:fs/promises'
import path from 'node:path'
import { gzipSync } from 'node:zlib'
import { chromium, expect } from '@playwright/test'
import { mountReport } from './journeys/mcpHost.mjs'

const html = await readFile(new URL('../dist/etchbi-mcp.html', import.meta.url), 'utf8')
const output = process.argv[2]
if (output) await mkdir(output, { recursive: true })
assert.doesNotMatch(html, /<script[^>]+src=|<link\s|Morning dispatch|northline-update/i)
assert.match(html, /connect-src 'none'/)

const dataset_id = '3264368f-b4ff-4219-90c7-5c26c76423b2'
const id = '6861d947-ca6e-49bf-894a-34e4aa7091e4'
const link = `https://etchbi.example/datasets/${dataset_id}/reports/${id}?view=published`
const rows = [
  { date: '2026-08-01', station: 'Cedar', parcels: 112, late: 7 },
  { date: '2026-08-01', station: 'River', parcels: 140, late: 6 },
  { date: '2026-08-01', station: 'Hill', parcels: 80, late: 0 },
  { date: '2026-08-02', station: 'Cedar', parcels: 110, late: 5 },
  { date: '2026-08-02', station: 'River', parcels: 152, late: 4 },
  { date: '2026-08-02', station: 'Hill', parcels: 56, late: 3 },
]
const grouped = [
  { station: 'River', parcels: '292' },
  { station: 'Cedar', parcels: '222' },
  { station: 'Hill', parcels: '136' },
]
function visual(n, title, rows, spec) {
  const visual_id = `2ba6d6d8-50b2-45c3-b2ac-37035b47ca4${n}`
  return {
    pin_id: visual_id,
    visual_id,
    title,
    status: 'current',
    rows,
    row_count: rows.length,
    rows_truncated: false,
    units: {},
    widget_spec: { version: 1, source_values: true, ...spec },
    refreshed_at: '2026-12-16T12:08:00+00:00',
    error: null,
    link: link + '&tile=' + visual_id,
  }
}
// The views returned by a file Report built with Sum parcels by station.
// SUM(bigint) is NUMERIC, serialized to a string in the raw rows.
const total = visual(1, 'Total parcels', [{ parcels: '650' }], {
  widget: 'single_number',
  eyebrow: 'Metric',
  label: 'Total parcels',
  value_key: 'parcels',
  format: 'number',
  value: '650',
})
const stations = visual(2, 'Total parcels by station', grouped, {
  widget: 'ranked_breakdown',
  eyebrow: 'Ranking',
  title: 'Total parcels by station',
  label_key: 'station',
  value_key: 'parcels',
  x_label: 'Parcels',
  value_format: 'number',
  items: grouped.map(({ station, parcels }) => ({ label: station, value: Number(parcels) })),
})
const detail = visual(3, 'Detail', rows, {
  widget: 'tabular',
  eyebrow: 'Table',
  title: 'Detail',
  rows,
  note: 'Up to 200 matching rows in file order, within a 1 MB preview.',
  columns: Object.entries(rows[0]).map(([key, value]) => ({ key, label: key, type: typeof value })),
})
const dispatch = {
  id,
  dataset_id,
  kind: 'report',
  title: 'Morning dispatch',
  version: 1,
  published_version_id: '4d5a11f8-cbac-4000-8e79-dcfed1509a38',
  refresh_status: 'refreshed',
  dataset: 'etchbi_files.dispatch',
  link,
  visuals: [total, stations, detail],
}
function result(report) {
  // Claude can alphabetize object keys between the server and the card.
  const sorted = JSON.stringify(report, (_, value) =>
    value && typeof value === 'object' && !Array.isArray(value)
      ? Object.fromEntries(
          Object.keys(value)
            .sort()
            .map((key) => [key, value[key]]),
        )
      : value,
  )
  return { content: [{ type: 'text', text: sorted }], structuredContent: JSON.parse(sorted) }
}

async function host({ width, theme, links = true, error = false, refuseInit = false }) {
  const page = await browser.newPage({
    offline: true,
    hasTouch: true,
    isMobile: width < 500,
    viewport: { width, height: 900 },
    timezoneId: 'UTC',
    colorScheme: theme === 'dark' ? 'light' : 'dark',
  })
  page.on('request', (request) => errors.push('Request ' + request.url()))
  page.on('popup', () => errors.push('Unexpected popup'))
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('console', (entry) => {
    if (entry.type() === 'error' || entry.type() === 'debug')
      errors.push(entry.text().slice(0, 100))
  })
  await mountReport(page, { html, first: result(dispatch), theme, links, error, refuseInit })
  const ui = page.frameLocator('iframe')
  const button = (name) => ui.getByRole('button', { name })
  const notify = (name, params) =>
    page.evaluate(([name, params]) => window.notify(name, params), [name, params])
  const deliver = (report) => notify('tool-result', result(report))
  const screenshot = async (name) => {
    await expect
      .poll(() =>
        ui.locator('body').evaluate((body) => {
          const height = body.getBoundingClientRect().height
          return Math.abs(height - window.innerHeight)
        }),
      )
      .toBeLessThanOrEqual(1)
    expect(await ui.locator('html').evaluate((el) => el.scrollWidth)).toBe(
      page.viewportSize().width,
    )
    if (output) await page.locator('iframe').screenshot({ path: path.join(output, name + '.png') })
  }
  const messages = () => page.evaluate(() => window.messages)
  const finish = async () => {
    const sent = await messages()
    assert.deepEqual(
      sent.slice(0, 2).map((msg) => msg.method),
      refuseInit ? ['ui/initialize'] : ['ui/initialize', 'ui/notifications/initialized'],
    )
    assert.equal(sent[0].params.protocolVersion, '2026-01-26')
    assert.equal(sent[0].params.appInfo.name, 'EtchBI Report')
    assert.deepEqual(sent[0].params.appCapabilities, {})
    for (const msg of sent.slice(2)) {
      assert.ok(['ui/notifications/size-changed', 'ui/open-link'].includes(msg.method), msg.method)
      if (msg.method === 'ui/open-link') assert.deepEqual(msg.params, { url: link })
    }
    if (!refuseInit) {
      await page.evaluate(() =>
        window.send({ id: 'done', method: 'ui/resource-teardown', params: {} }),
      )
      await expect
        .poll(async () => (await messages()).find((message) => message.id === 'done'))
        .toEqual({ jsonrpc: '2.0', id: 'done', result: {} })
      await expect(ui.getByRole('main')).toHaveCount(0)
    }
    await page.close()
  }
  return { page, ui, button, notify, deliver, messages, screenshot, finish }
}

// The parent answers immediately, without a tool-input or a second fetch.
async function interaction() {
  const { page, ui, button, notify, deliver, messages, screenshot, finish } = await host({
    width: 720,
    theme: 'light',
  })
  await expect(ui.getByRole('heading', { name: 'Morning dispatch' })).toBeVisible()
  await expect(ui.getByText('650', { exact: true })).toBeVisible()
  const stationTab = ui.getByRole('tab', { name: 'Total parcels by station' })
  await expect(stationTab).toHaveAttribute('aria-selected', 'true')
  for (const label of ['River 292', 'Cedar 222', 'Hill 136']) {
    const target = button(label)
    await expect(target).toBeVisible()
    assert.ok((await target.boundingBox()).height >= 44)
  }
  await screenshot('desktop')
  await stationTab.focus()
  await page.keyboard.press('ArrowRight')
  const detailTab = ui.getByRole('tab', { name: 'Detail' })
  await expect(detailTab).toBeFocused()
  const detailTable = ui.getByRole('table', { name: 'Detail' })
  await expect(detailTable.getByRole('row')).toHaveCount(7)
  await expect(detailTable.getByRole('row', { name: '2026-08-02 Cedar 110 5' })).toBeVisible()
  await page.keyboard.press('ArrowLeft')
  await expect(stationTab).toBeFocused()
  await button('River 292').press('Enter')
  await expect(ui.getByRole('status')).toContainText('River')
  await expect(ui.getByRole('status')).toContainText('292')
  await button('River 292').press('Space')
  await expect(button('River 292')).toHaveAttribute('aria-pressed', 'false')
  await page.setViewportSize({ width: 390, height: 900 })
  await ui.getByRole('heading').tap()
  await screenshot('phone')
  await button('Cedar 222').tap()
  await expect(button('Cedar 222')).toHaveAttribute('aria-pressed', 'true')
  await expect(ui.getByRole('status')).toContainText('222')
  await screenshot('phone-inspect')
  await button('Show table').tap()
  await expect(ui.getByText('3 rows', { exact: true })).toBeVisible()
  const table = ui.getByRole('table', { name: 'Total parcels by station' })
  await expect(table.getByRole('row')).toHaveCount(4)
  await expect(table.getByRole('row', { name: 'Cedar 222' })).toHaveAttribute(
    'aria-current',
    'true',
  )
  await screenshot('phone-table')
  await button('Show chart').tap()
  await expect(button('Cedar 222')).toHaveAttribute('aria-pressed', 'true')
  await page.setViewportSize({ width: 320, height: 900 })
  // Check both halves of the host's source and origin check independently.
  await page.evaluate(() => {
    const frame = document.querySelector('iframe').contentWindow
    const data = { jsonrpc: '2.0', method: 'forged' }
    for (const sender of [
      { source: window, origin: 'null' },
      { source: frame, origin: 'https://other.example.test' },
    ]) {
      window.dispatchEvent(new MessageEvent('message', { ...sender, data }))
    }
  })
  expect((await messages()).some((msg) => msg.method === 'forged')).toBe(false)
  // A message from the frame itself must not replace the parent tool result.
  await ui.locator('body').evaluate(() => {
    const data = {
      jsonrpc: '2.0',
      method: 'ui/notifications/tool-result',
      params: { content: [], isError: true },
    }
    window.dispatchEvent(new MessageEvent('message', { data, source: window, origin: 'null' }))
  })
  const body = ui.locator('body')
  const light = await body.evaluate((el) => getComputedStyle(el).backgroundColor)
  await notify('host-context-changed', { theme: 'dark' })
  await expect(ui.locator('html')).toHaveAttribute('data-theme', 'dark')
  await expect(body).not.toHaveCSS('background-color', light)
  await expect(button('Cedar 222')).toHaveAttribute('aria-pressed', 'true')
  await ui.getByRole('heading').tap()
  await screenshot('narrow-dark')
  await detailTab.tap()
  await expect(detailTable.getByRole('row')).toHaveCount(7)
  await screenshot('narrow-detail')
  const opened = async () =>
    (await messages()).filter((msg) => msg.method === 'ui/open-link').length
  assert.equal(await opened(), 0)
  await button('Open in EtchBI').tap()
  await expect.poll(opened).toBe(1)
  await notify('tool-input', { arguments: { id } })
  await expect(ui.getByText(/Waiting for/)).toBeVisible()
  await expect(ui.getByRole('heading')).toHaveCount(0)
  await deliver(dispatch)
  await expect(button('Cedar 222')).toHaveAttribute('aria-pressed', 'false')
  await notify('tool-result', { ...result(dispatch), isError: true })
  await expect(ui.getByRole('status')).toContainText('unavailable')
  await expect(ui.getByText('650')).toHaveCount(0)
  await expect(button('Open in EtchBI')).toHaveCount(0)
  await screenshot('unavailable')
  await notify('tool-result', {
    content: [{ type: 'text', text: JSON.stringify(dispatch) }],
    _meta: { 'etchbi/visual': total },
  })
  await expect(ui.getByRole('heading')).toHaveCount(0)
  await deliver({ ...dispatch, kind: 'pin' })
  await expect(ui.getByRole('heading')).toHaveCount(0)
  await finish()
}

async function trend() {
  const { ui, button, deliver, screenshot, finish } = await host({ width: 390, theme: 'light' })
  const daily = visual(
    4,
    'Daily parcels',
    [
      { date: '2026-08-01', parcels: '100' },
      { date: '2026-08-02', parcels: null },
      { date: '2026-08-03', parcels: '250' },
      { date: '2026-08-04', parcels: '300' },
    ],
    { widget: 'time_trend', x_key: 'date', series: { name: 'Parcels', value_key: 'parcels' } },
  )
  const late = visual(5, 'Late parcels', [{ late: 25, previous: 30 }], {
    widget: 'single_number',
    value_key: 'late',
    good_direction: 'down',
    comparison: { baseline_key: 'previous', delta: '-5', label: 'vs last week' },
  })
  await expect(button('Cedar 222')).toBeVisible()
  await deliver({ ...dispatch, visuals: [total, daily, late, detail] })
  await expect(ui.getByRole('tab')).toHaveCount(2)
  await expect(ui.getByText('-5 vs last week')).toBeVisible()
  await expect(ui.locator('svg.trend polyline')).toBeVisible()
  await button('2026-08-01 100').tap()
  await expect(ui.getByRole('status')).toContainText('2026-08-01')
  await button('2026-08-03 250').press('Enter')
  await expect(ui.getByRole('status')).toContainText('2026-08-03')
  await expect(ui.getByRole('status')).toContainText('250')
  await screenshot('trend')
  await button('Show table').tap()
  await expect(ui.getByRole('row')).toHaveCount(5)
  await expect(ui.getByRole('row', { name: '2026-08-03 250' })).toHaveAttribute(
    'aria-current',
    'true',
  )
  await button('Show chart').tap()
  await expect(button('2026-08-03 250')).toHaveAttribute('aria-pressed', 'true')
  await deliver({ ...dispatch, visuals: [total, late] })
  await expect(ui.getByRole('tablist')).toHaveCount(0)
  await expect(ui.getByText(/no views/)).toHaveCount(0)
  await expect(ui.getByText('650')).toBeVisible()
  await screenshot('metrics')
  await finish()
}

async function interrupted() {
  const { ui, deliver, notify, screenshot, finish } = await host({
    width: 360,
    theme: 'dark',
    links: false,
  })
  await expect(ui.getByText(/Use the Report link/)).toBeVisible()
  await expect(ui.getByRole('button', { name: 'Open in EtchBI' })).toHaveCount(0)
  const unavailable = (view, status) => ({
    ...view,
    status,
    rows: null,
    widget_spec: null,
    row_count: null,
    refreshed_at: null,
  })
  await deliver({
    ...dispatch,
    refresh_status: 'failed',
    visuals: [total, unavailable(stations, 'failed'), unavailable(detail, 'not_refreshed')],
  })
  await expect(ui.getByText('650')).toBeVisible()
  await expect(ui.getByText(/failed to refresh/)).toBeVisible()
  await screenshot('partial')
  await ui.getByRole('tab', { name: /Detail/ }).tap()
  await expect(ui.getByText(/refresh stopped/)).toBeVisible()
  await deliver({
    ...dispatch,
    refresh_status: 'superseded',
    visuals: [unavailable(total, 'superseded')],
  })
  await expect(ui.getByText(/newer publication/)).toBeVisible()
  await expect(ui.getByText('650')).toHaveCount(0)
  await deliver({
    ...dispatch,
    visuals: [{ ...total, status: 'empty', rows: [], row_count: 0, widget_spec: null }],
  })
  await expect(ui.getByText(/No rows matched/)).toBeVisible()
  await deliver({ ...dispatch, visuals: [] })
  await expect(ui.getByText(/no views/)).toBeVisible()
  await notify('tool-cancelled', {})
  await expect(ui.getByRole('status')).toContainText('cancelled')
  await finish()
}

async function cutAndUnsafe() {
  const { ui, button, deliver, screenshot, finish } = await host({ width: 320, error: true })
  await expect(ui.locator('html')).toHaveAttribute('data-theme', 'dark')
  await button('Open in EtchBI').click()
  await expect(ui.getByText(/Use the Report link/)).toBeVisible()
  const title = '<img src="https://example.invalid/feed"> ' + 'Long'.repeat(15)
  await deliver({ ...dispatch, title, link: 'javascript:alert(1)' })
  await expect(ui.getByRole('heading', { name: title })).toBeVisible()
  await expect(ui.locator('img, a')).toHaveCount(0)
  await expect(button('Open in EtchBI')).toHaveCount(0)
  await screenshot('literal-title')
  const many = Array.from({ length: 200 }, (_, i) => ({
    station: 'Station ' + (i + 1),
    parcels: 200 - i,
  }))
  await deliver({
    ...dispatch,
    link: link.replace('https://', 'https://someone@'),
    visuals: [
      {
        ...stations,
        rows: many,
        row_count: 201,
        rows_truncated: true,
        widget_spec: { ...stations.widget_spec, items: [{ label: 'Outside the cut', value: 999 }] },
      },
    ],
  })
  await expect(ui.getByText(/200 of 201/)).toBeVisible()
  await expect(button('Open in EtchBI')).toHaveCount(0)
  await screenshot('cut')
  await button('Show table').click()
  await expect(ui.getByRole('row')).toHaveCount(201)
  await expect(ui.getByText('Outside the cut')).toHaveCount(0)
  await expect(ui.getByRole('row', { name: 'Station 200 1' })).toHaveCount(1)
  const wide = visual(
    4,
    'Daily dispatch',
    [
      {
        date: '2026-08-02',
        warehouse: 'North depot',
        scanned: 15822,
        returned: 770,
        cost_per_order: '250.18',
        total_shipments: 1268555,
        dispatched_at: '2026-08-02T12:08:00Z',
        note: 'Packed by the warehouse team',
      },
    ],
    { widget: 'tabular' },
  )
  await deliver({ ...dispatch, visuals: [wide] })
  const scroll = ui.getByRole('region', { name: 'Daily dispatch' })
  const date = scroll.getByRole('cell', { name: '2026-08-02', exact: true })
  await expect(date).toBeVisible()
  assert.equal(
    await date.evaluate((cell) => {
      const range = document.createRange()
      range.selectNodeContents(cell)
      return range.getClientRects().length
    }),
    1,
  )
  await screenshot('wide-table')
  await scroll.press('ArrowRight')
  await expect.poll(() => scroll.evaluate((el) => el.scrollLeft)).toBeGreaterThan(0)
  await finish()
}

const errors = []
const browser = await chromium.launch({ headless: true })
try {
  await interaction()
  await trend()
  await interrupted()
  await cutAndUnsafe()
  const { ui, finish } = await host({ width: 390, refuseInit: true })
  await expect(ui.getByRole('status')).toContainText('Open the Report link')
  await finish()
  assert.deepEqual(errors, [])
  console.log(
    `Chromium ${browser.version()} passed the offline MCP Report checks. HTML ${Buffer.byteLength(html)} bytes, gzip ${gzipSync(html).length} bytes.`,
  )
  if (output) console.log('Screenshots in ' + output)
} finally {
  await browser.close()
}
