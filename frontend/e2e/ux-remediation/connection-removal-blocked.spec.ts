import { mkdirSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { expect, test } from './fixtures'
import { UX_WORKSPACES } from './mock-api'

/**
 * UX-001 milestone evidence: the reworked Connection removal dialog in its
 * BLOCKED state.
 *
 * Deleting a Connection cascades (`datasets.connection_id` is
 * `ON DELETE CASCADE`, and Datasets cascade to Conversations/Pins/
 * Dashboards). The old dialog claimed only Datasets were deleted and that
 * Pins/Dashboards would merely "stop refreshing" — false. The backend now
 * blocks the delete with a 409 whenever dependents exist, and the dialog
 * fetches the same read-only `removal-impact` shape up front so it renders
 * the blocked state (not a raw "Request failed with status 409") the first
 * time it opens.
 *
 * This spec exercises the real `RemoveConnectionDialog` component through
 * the real `ConnectionsPage` — only the two connections endpoints it calls
 * are mocked (list + removal-impact), following the same route-interception
 * pattern as `mock-api.ts`. Nothing here touches a real backend or Bedrock.
 */

const testDir = path.dirname(fileURLToPath(import.meta.url))
const repoDir = path.resolve(testDir, '../../..')
const reviewedEvidenceDir = path.join(repoDir, 'quality-reports/e2e-evidence/wave-1')

const CONNECTION_ID = 'connection-blocked-fixture'
const CONNECTION_NAME = 'Blocked warehouse'

const CONNECTION_SUMMARY = {
  id: CONNECTION_ID,
  workspace_id: UX_WORKSPACES.alpha.id,
  name: CONNECTION_NAME,
  host: 'blocked.internal',
  port: 5432,
  database_name: 'blocked_db',
  username: 'etchbi_ro',
  is_sample: false,
  dataset_count: 3,
  dashboard_count: 2,
  last_query_at: '2026-08-01T12:00:00Z',
  health: 'ok',
  latency_ms: 42,
  checked_at: '2026-08-06T00:00:00Z',
  server_version: 'PostgreSQL 16.2',
  error_detail: null,
}

// Five distinct, clearly-nonzero counts so the screenshot shows the full
// dependent vocabulary (dataset/conversation/pin/dashboard/active-job), not
// just a couple of rows that happen to collide in value.
const REMOVAL_IMPACT = {
  connection_id: CONNECTION_ID,
  dataset_count: 3,
  conversation_count: 12,
  pin_count: 7,
  dashboard_count: 2,
  active_job_count: 4,
  has_dependents: true,
}

test.describe('UX-001 connection removal — blocked state', () => {
  test('@evidence renders the real dependent counts and blocks the destructive action', async ({
    page,
    ux,
  }) => {
    ux.setActor({ role: 'admin', workspace: 'alpha' })

    // Registered after the `ux` fixture's own /api catch-all, so these two
    // more specific routes are tried first (Playwright runs page.route
    // handlers in reverse registration order); anything else still falls
    // through to the shared mock, keeping `ux.getUnhandledRequests()`
    // meaningful.
    await page.route(/\/api\/workspaces\/[^/]+\/connections$/, async (route) => {
      if (route.request().method() !== 'GET') {
        await route.fallback()
        return
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([CONNECTION_SUMMARY]),
      })
    })

    await page.route(
      new RegExp(`/connections/${CONNECTION_ID}/removal-impact$`),
      async (route) => {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify(REMOVAL_IMPACT),
        })
      },
    )

    await page.goto('/connections')
    await expect(page.getByRole('main', { name: 'Connections page' })).toBeVisible()
    await expect(
      page.getByTestId('connection-row').filter({ hasText: CONNECTION_NAME }),
    ).toBeVisible()

    await page.getByRole('button', { name: `Remove ${CONNECTION_NAME}` }).click()

    const dialog = page.getByRole('dialog')
    await expect(dialog.getByRole('heading', { name: `Can't remove ${CONNECTION_NAME}` })).toBeVisible()

    const blocked = page.getByTestId('connection-removal-blocked')
    await expect(blocked).toBeVisible()

    // The real, server-derived counts rendered — not placeholder or stale
    // text. Order mirrors the backend's `ConnectionRemovalImpact.as_payload()`.
    await expect(blocked).toContainText('3 datasets')
    await expect(blocked).toContainText('12 conversations')
    await expect(blocked).toContainText('7 pins')
    await expect(blocked).toContainText('2 dashboards')
    await expect(blocked).toContainText('4 active jobs')
    await expect(blocked).toContainText('left without a target')
    await expect(dialog).toContainText('Decommission unavailable')

    // Proof this is the verified blocked state, not a swallowed failure: no
    // raw HTTP error text anywhere, no alert, and no working destructive
    // confirm control of any kind (single or bulk phrasing).
    await expect(page.getByText('Request failed with status 409')).toHaveCount(0)
    await expect(page.getByRole('alert')).toHaveCount(0)
    await expect(dialog.getByRole('button', { name: 'Remove connection' })).toHaveCount(0)
    await expect(dialog.getByRole('button', { name: /^Remove \d+ connections?$/ })).toHaveCount(0)
    await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeEnabled()

    expect(ux.getUnhandledRequests()).toEqual([])

    // Evidence promotion is deliberate and separate from a routine test run:
    // only ETCHBI_UX_EVIDENCE=1 writes into the committed evidence directory,
    // matching the e2e:ux:api:evidence convention. A normal run asserts and
    // leaves the committed PNG untouched.
    if (process.env.ETCHBI_UX_EVIDENCE === '1') {
      mkdirSync(reviewedEvidenceDir, { recursive: true })
      await page.screenshot({
        path: path.join(reviewedEvidenceDir, 'ux-001-removal-blocked-1440x900.png'),
        fullPage: false,
      })
    }
  })
})
