import { test, expect } from './fixtures'
import { DATASET_ID } from './mock-api'
import { openDataset } from './navigation'

const created = '2026-01-01T00:00:00Z'

function keptAnswer(id: string, title: string, widget_spec: Record<string, unknown>, extra: Record<string, unknown> = {}) {
  return {
    id,
    workspace_id: 'ws-alpha',
    dataset_id: DATASET_ID,
    conversation_id: null,
    turn_id: null,
    origin: 'manual',
    title,
    original_question: `Question for ${title}?`,
    sql: 'SELECT 1',
    widget_spec,
    prose: null,
    widget_catalog_version: 'fixture-v1',
    skill_version: 'fixture-v1',
    time_reference_mode: 'absolute',
    last_refreshed_at: created,
    last_result_rows: null,
    last_refresh_error: null,
    refresh_paused: false,
    soft_deleted_at: null,
    created_at: created,
    created_by: 'fixture-author',
    dashboard_count: 0,
    verification_status: 'none',
    semantic_layer_version: 'fixture-v1',
    context_policy_version: 'fixture-v1',
    accepted_paraphrases: [],
    ...extra,
  }
}

test('Kept Answer previews expose values, preserve Reading Markdown, and skip thumbnail controls', async ({ page, ux }) => {
  ux.setActor({ role: 'member', workspace: 'alpha' })
  await openDataset(page, ux, { role: 'member', workspace: 'alpha' })

  const active = [
    keptAnswer('number', 'Revenue answer', {
      widget: 'single_number', version: 1, eyebrow: 'Revenue', label: 'Revenue',
      value: '$4.78M', value_key: 'revenue', format: 'currency',
      comparison: { direction: 'up', delta: '+$1.12M (+30.7%)', label: 'July', baseline_key: 'prior', baseline: 3_656_800 },
    }),
    keptAnswer('table', 'Table answer', {
      widget: 'tabular', version: 1, eyebrow: 'Orders', title: 'Orders by region',
      columns: [{ key: 'region', label: 'Region', type: 'string' }, { key: 'orders', label: 'Orders', type: 'number', format: 'number' }],
      rows: [{ region: 'North', orders: 1200 }],
    }),
    keptAnswer('trend', 'Trend answer', {
      widget: 'time_trend', version: 1, eyebrow: 'Orders', title: 'Daily orders',
      x_label: 'Date', y_label: 'Orders', x_key: 'date', y_format: 'number',
      series: { name: 'Current', value_key: 'orders', points: [{ x: '2026-07-01', y: 12 }, { x: '2026-07-02', y: 18 }] },
    }),
    keptAnswer('markdown', 'Markdown answer', {
      widget: 'prose', version: 1, markdown: 'See [the source](https://example.com).',
    }, { prose: '**Saved headline.**\n\nSaved explanation.' }),
  ]
  const archived = [keptAnswer('archived', 'Archived answer', {
    widget: 'single_number', version: 1, eyebrow: 'Orders', label: 'Orders', value: '17', value_key: 'orders', format: 'number',
  }, { archived_at: created })]

  await page.route(`**/api/workspaces/ws-alpha/kept-answers**`, async (route) => {
    const url = new URL(route.request().url())
    const pins = url.searchParams.get('include_archived') === 'true' ? archived : active
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        items: pins.map((pin) => ({ kind: 'visual', pin })),
        next_cursor: null,
        total_count: pins.length,
        limit: 50,
      }),
    })
  })
  await page.route('**/api/workspaces/ws-alpha/pins/*/versions', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify([]),
  }))
  await page.route('**/api/workspaces/ws-alpha/pins/*/dependencies', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify([]),
  }))
  await page.goto(`/datasets/${DATASET_ID}/kept-answers`)

  const numberData = page.getByRole('group', { name: 'Revenue answer result preview' })
  await expect(numberData).toContainText('$4.78M')
  await expect(numberData).toContainText('+$1.12M (+30.7%)')
  await expect(numberData).toContainText('July')
  await expect(numberData).toContainText('$3.66M')
  await expect(page.getByRole('group', { name: 'Table answer result preview' }).getByRole('table')).toBeVisible()
  await expect(page.getByRole('group', { name: 'Trend answer result preview' })).toContainText('Jul 1, 2026: 12')
  const groupedShelf = page.getByRole('region', { name: 'Not on any report' })
  await expect(groupedShelf).toContainText('+$1.12M (+30.7%)')
  await expect(groupedShelf.getByRole('group', { name: 'Table answer result preview' }).getByRole('table')).toBeVisible()

  for (const control of await page.locator('.pl-preview button, .pl-preview [tabindex]').all()) {
    const remainedFocusable = await control.evaluate((element) => {
      ;(element as HTMLElement).focus()
      return document.activeElement === element
    })
    expect(remainedFocusable).toBe(false)
  }

  // Active library cards are intentionally not bulk-selectable; exercise the
  // actual toolbar toggle before using the flat card's keyboard actions.
  const grouping = page.getByRole('group', { name: 'Group Kept Answers' })
  await grouping.getByRole('button', { name: 'All answers' }).click()
  await expect(page.getByRole('group', { name: 'Table answer result preview' }).getByRole('table')).toBeVisible()
  await expect(page.getByRole('group', { name: 'Trend answer result preview' })).toContainText('Jul 1, 2026: 12')

  await page.getByRole('button', { name: 'Actions for Markdown answer' }).focus()
  await page.keyboard.press('Enter')
  await page.getByRole('menuitem', { name: 'Inspect and use' }).focus()
  await page.keyboard.press('Enter')
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByRole('heading', { name: 'Markdown answer' })).toBeVisible()
  await expect(dialog.locator('strong')).toContainText('Saved headline.')
  await expect(dialog.getByText('Saved explanation.')).toBeVisible()
  await dialog.getByRole('tab', { name: 'SQL' }).focus()
  await page.keyboard.press('Enter')
  await expect(dialog.getByText('SELECT 1')).toBeVisible()
  await dialog.getByRole('button', { name: 'Close' }).focus()
  await page.keyboard.press('Enter')

  await page.getByRole('tab', { name: 'Archived' }).click()
  await expect(page.getByRole('group', { name: 'Archived answer result preview' })).toContainText('17')
})
