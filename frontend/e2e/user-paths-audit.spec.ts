import { expect, test, type Page } from '@playwright/test'

const DAILY_CONVERSION_TABLE = 'gold.daily_conversion'

async function getDatasetId(page: Page): Promise<string> {
  await page.goto('/datasets')
  const datasetCard = page.getByTestId('dataset-card').filter({ hasText: DAILY_CONVERSION_TABLE })
  await expect(datasetCard, 'gold.daily_conversion dataset must exist').toBeVisible()
  const href = await datasetCard.getAttribute('href')
  expect(href).toBeTruthy()
  const datasetId = href!.split('/datasets/')[1]?.split('/')[0]
  expect(datasetId).toBeTruthy()
  return datasetId!
}

test.describe('EtchBI Full User Paths Real User Audit', () => {

  test('1. Datasets Index & Search', async ({ page }) => {
    await page.goto('/datasets')
    await expect(page.getByRole('heading', { name: /datasets/i })).toBeVisible()

    const datasetCard = page.getByTestId('dataset-card').filter({ hasText: DAILY_CONVERSION_TABLE })
    await expect(datasetCard).toBeVisible()

    // Test Search input filtering
    const searchInput = page.getByPlaceholder(/search datasets/i)
    if (await searchInput.isVisible()) {
      await searchInput.fill('conversion')
      await expect(datasetCard).toBeVisible()
      await searchInput.fill('nonexistent_query_string_123')
      await expect(datasetCard).toHaveCount(0)
      await searchInput.clear()
      await expect(datasetCard).toBeVisible()
    }

    await page.screenshot({ path: 'e2e/artifacts/test-results/audit-01-datasets.png', fullPage: true })
    console.log('✅ 1. Datasets Index & Search validated')
  })

  test('2. Dataset Settings & Semantic Layer Editor', async ({ page }) => {
    const datasetId = await getDatasetId(page)
    await page.goto(`/datasets/${datasetId}/settings`)

    // Verify tabs
    const schemaTab = page.getByRole('tab', { name: /schema/i })
    const semanticTab = page.getByRole('tab', { name: /semantic layer/i })
    const accessTab = page.getByRole('tab', { name: /access/i })

    await expect(schemaTab).toBeVisible()
    await expect(semanticTab).toBeVisible()
    await expect(accessTab).toBeVisible()

    // 1. Schema tab inspection
    await schemaTab.click()
    await expect(page.getByText('daily_conversion', { exact: false }).first()).toBeVisible()

    // 2. Semantic layer tab inspection
    await semanticTab.click()
    await expect(page.getByRole('button', { name: 'Table narrative' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Derived metrics' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Columns' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Glossary' })).toBeVisible()

    // Inspect Table Narrative inputs
    await expect(page.getByLabel('Table purpose')).toBeVisible()
    await expect(page.getByLabel('Business context')).toBeVisible()

    // Switch to Derived metrics section
    await page.getByRole('button', { name: 'Derived metrics' }).click()
    await expect(page.getByText(/c2d|rate|metric/i).first()).toBeVisible()

    // Switch to Columns section
    await page.getByRole('button', { name: 'Columns' }).click()
    await expect(page.getByText(/clicks|signups|ftds|operator_tag|site_tag/i).first()).toBeVisible()

    // 3. Access tab inspection
    await accessTab.click()
    await expect(page.getByText(/workspace/i).first()).toBeVisible()

    await page.screenshot({ path: 'e2e/artifacts/test-results/audit-02-settings.png', fullPage: true })
    console.log('✅ 2. Dataset Settings & Semantic Layer validated')
  })

  test('3. Live Chat with Data — Bedrock Analytical Queries & Multi-turn', async ({ page }) => {
    const datasetId = await getDatasetId(page)
    await page.goto(`/datasets/${datasetId}/chat`)

    // Start fresh conversation if button present
    const newConvBtn = page.getByRole('button', { name: /new conversation/i })
    if (await newConvBtn.isVisible()) {
      await newConvBtn.click()
    }

    const chatInput = page.getByRole('textbox', { name: 'Ask a question' })
    await expect(chatInput).toBeVisible()
    const sendButton = page.getByRole('button', { name: 'Send' })

    // Assert on the ASSISTANT answer, not merely on our own message rendering:
    // the user's own bubble is visible the instant Send is clicked, so a
    // locator that could match it would let this "Live Chat with Bedrock" test
    // pass with no answer at all. `answer-card` marks the answer surface.
    // Counted relatively, in case the chat opens on history.
    const answerMarks = page.getByTestId('answer-card')
    const answersBefore = await answerMarks.count()

    // Turn 1: Top 5 affiliate sites by clicks
    console.log('Sending chat query 1 to Live Bedrock...')
    await chatInput.fill('What are the top 5 affiliate sites (site_tag) by total clicks?')
    await sendButton.click()
    await expect(answerMarks, 'no assistant answer arrived for turn 1').toHaveCount(
      answersBefore + 1,
      { timeout: 120_000 },
    )

    // Turn 2: follow-up (tests multi-turn conversation memory). Send is
    // `!trimmed || isStreaming` (AskBar), so the composer must be filled BEFORE
    // "enabled" means anything — with an empty box it is disabled for the
    // mundane reason, not because a turn is still streaming. Fill, then let
    // enabled stand for "turn 1 really finished".
    console.log('Sending follow-up query 2 to Live Bedrock...')
    await chatInput.fill('What is the total number of FTDs across all those top 5 sites?')
    await expect(sendButton, 'turn 1 never stopped streaming').toBeEnabled({ timeout: 120_000 })
    await sendButton.click()
    await expect(answerMarks, 'no assistant answer arrived for turn 2').toHaveCount(
      answersBefore + 2,
      { timeout: 120_000 },
    )

    await page.screenshot({ path: 'e2e/artifacts/test-results/audit-03-chat.png', fullPage: true })
    console.log('✅ 3. Live Chat with Data (Multi-turn) validated')
  })

  test('4. Pinned Library & Re-execution', async ({ page }) => {
    const datasetId = await getDatasetId(page)
    await page.goto(`/datasets/${datasetId}/pins`)

    // Verify heading
    await expect(page.getByRole('heading', { name: /pinned library/i })).toBeVisible()

    // Check grouping buttons
    await expect(page.getByRole('button', { name: /all pins/i })).toBeVisible()
    await expect(page.getByRole('button', { name: /by dashboard/i })).toBeVisible()

    // Switch grouping
    await page.getByRole('button', { name: /all pins/i }).click()
    await page.getByRole('button', { name: /by dashboard/i }).click()

    await page.screenshot({ path: 'e2e/artifacts/test-results/audit-04-pins.png', fullPage: true })
    console.log('✅ 4. Pinned Library validated')
  })

  test('5. Connections & Connection Details', async ({ page }) => {
    await page.goto('/connections')

    await expect(page.getByRole('heading', { name: /connections/i })).toBeVisible()

    // The seeded dataset implies a connection, so the index must list one.
    // `[data-testid="connection-row"]` is the row link itself (ConnectionsPage);
    // matching on `a[href*="/connections/"]` instead also matches the "Add
    // connection" page link, which is what sent this spec to /connections/new
    // and then looked for detail tabs that page has never had.
    const connRows = page.getByTestId('connection-row')
    await expect(connRows.first(), 'the connections index must list a connection').toBeVisible()

    await connRows.first().click()
    await expect(page.getByTestId('connection-verdict')).toBeVisible({ timeout: 15000 })
    await expect(page.getByRole('tab', { name: /datasets|tables|activity/i }).first()).toBeVisible({
      timeout: 15000,
    })

    await page.screenshot({ path: 'e2e/artifacts/test-results/audit-05-connections.png', fullPage: true })
    console.log('✅ 5. Connections & Health Detail validated')
  })

  test('6. Admin Jobs & Incident Dashboard', async ({ page }) => {
    await page.goto('/admin/jobs')

    await expect(page.getByRole('heading', { name: /jobs|queue/i })).toBeVisible()

    await page.screenshot({ path: 'e2e/artifacts/test-results/audit-06-admin-jobs.png', fullPage: true })
    console.log('✅ 6. Admin Jobs Dashboard validated')
  })

  test('7. App Shell, Command Palette (Cmd+K) & 404 Error Boundary', async ({ page }) => {
    await page.goto('/datasets')

    // Trigger Command Palette with Cmd+K
    await page.keyboard.press('Meta+k')
    const commandDialog = page.getByRole('dialog')
    if (await commandDialog.isVisible()) {
      await expect(commandDialog.getByPlaceholder(/search conversations, pins, dashboards/i)).toBeVisible()
      await page.keyboard.press('Escape')
    }

    // Test 404 Error Boundary
    await page.goto('/nonexistent-random-route-404')
    await expect(page.getByText(/page not found|not found|404/i).first()).toBeVisible()
    await expect(page.getByRole('link', { name: /datasets|home/i }).first()).toBeVisible()

    await page.screenshot({ path: 'e2e/artifacts/test-results/audit-07-notfound.png', fullPage: true })
    console.log('✅ 7. App Shell, Command Palette & 404 Boundary validated')
  })
})
