#!/usr/bin/env node
/**
 * Capture every screen and state of the EtchBI app as PNG screenshots, so that a
 * later run can be compared against an earlier one (see compare-screens.mjs).
 *
 * Usage (the app must already be running; this script never starts servers):
 *
 *   pnpm --dir frontend screens:capture --out <dir> [--base-url http://localhost:5173]
 *                                       [--only <name-substring>] [--as admin|member]
 *
 *   --out        Output folder (required). Created if missing. Files are named
 *                <NN>-<screen-name>--desktop.png, plus manifest.json.
 *   --only       Capture screens matching any comma-separated name fragment. The manifest is
 *                merged with any existing one, so re-running a failed screen is safe.
 *   --as         admin (default: the bootstrap session the dev app signs in with) or
 *                member (a non-admin local user; see MEMBER_* below). Use a separate
 *                --out folder per role, for example <dir>/admin and <dir>/member.
 *   Captures only desktop at 1440x900.
 *
 * Read-only by design: it only navigates, opens dialogs, menus and popovers, and toggles
 * Arrange mode without saving. It never publishes, saves, deletes, renames, submits a
 * form or sends a chat message. A few states are faked at the network edge for display
 * only (degraded banner, drift banner, ended session, signed-out login); nothing is
 * written. Animations, transitions and carets are disabled and fonts are awaited before
 * every capture, so two runs of the same build are comparable.
 *
 * Fixtures: the screens use the local `gold.daily_kpis` dataset and its data. Override
 * ids with --dataset, --conversation, --error-conversation, --empty-dataset, --report.
 */
import { mkdirSync, readFileSync, writeFileSync, existsSync } from 'node:fs'
import { join, resolve } from 'node:path'

import { chromium } from '@playwright/test'

// ---------------------------------------------------------------- arguments

function parseArgs(argv) {
  const args = {}
  for (let i = 0; i < argv.length; i += 1) {
    const token = argv[i]
    if (!token.startsWith('--')) continue
    const key = token.slice(2)
    const next = argv[i + 1]
    if (next === undefined || next.startsWith('--')) args[key] = true
    else {
      args[key] = next
      i += 1
    }
  }
  return args
}

const args = parseArgs(process.argv.slice(2))
if (!args.out || args.out === true) {
  console.error('Missing --out <dir>. See the header of scripts/capture-screens.mjs.')
  process.exit(2)
}
const BASE_URL = String(args['base-url'] || 'http://localhost:5173').replace(/\/$/, '')
const OUT = resolve(String(args.out))
const ONLY = args.only && args.only !== true ? String(args.only).split(',').map((part) => part.trim()).filter(Boolean) : null
const ROLE = args.as === 'member' ? 'member' : 'admin'

if (args.viewport) {
  console.error('--viewport is no longer supported; captures are desktop-only (1440x900).')
  process.exit(2)
}
const VIEWPORT = { width: 1440, height: 900 }

// Local fixtures (the dev database). Overridable on the command line.
const DATASET = String(args.dataset || '56877037-634a-41f8-b54c-1c2f3211cf11') // gold.daily_kpis
const CONVERSATION = String(args.conversation || '535e2042-3d3f-46e0-b127-a8107361aabe')
const ERROR_CONVERSATION = String(
  args['error-conversation'] || '56953310-571e-46e6-a84d-549e8bcb31cc',
)
const EMPTY_DATASET = String(args['empty-dataset'] || '52e93639-b067-48fc-887c-ddc327203649') // order_refunds
const REPORT = String(args.report || '011d6ae8-78cb-4fd7-bced-9da3a4d2ed31')
const CONNECTION = String(args.connection || 'ce218cda-d054-4d2b-b8bb-961760949cd7')

// Member session. The local API trusts the x-user-id / x-workspace-id headers that the
// dev frontend sends for its bootstrap admin; for --as member we send a different,
// existing non-admin user of the same workspace instead. Nothing is created or changed.
const MEMBER_USER_ID = String(args['member-user-id'] || '6c78e323-b4fc-4947-9f92-3937ee691382') // uxtest-member@etchbi.local
const MEMBER_WORKSPACE_ID = String(
  args['member-workspace-id'] || '11111111-1111-1111-1111-111111111111',
)
let MEMBER_DATASETS = null
if (ROLE === 'member') {
  const response = await fetch(`${BASE_URL}/api/workspaces/${MEMBER_WORKSPACE_ID}/datasets`, {
    headers: { 'x-user-id': MEMBER_USER_ID, 'x-workspace-id': MEMBER_WORKSPACE_ID },
  })
  if (!response.ok) throw new Error(`Member dataset preflight failed (${response.status}); refusing to infer access.`)
  MEMBER_DATASETS = await response.json()
  if (!Array.isArray(MEMBER_DATASETS)) throw new Error('Member dataset preflight returned an unexpected response.')
}
const MEMBER_HAS_DATASETS = (MEMBER_DATASETS?.length ?? 0) > 0
const MEMBER_HAS_FIXTURE_DATASET = MEMBER_DATASETS?.some((dataset) => dataset.id === DATASET) ?? false
const MEMBER_NO_DATASET = `Member preflight found ${MEMBER_DATASETS?.length ?? 0} assigned datasets; ${DATASET} is not among them. Dataset-fixture states are skipped without changing access or data.`

// ------------------------------------------------------------------ helpers

const FREEZE_CSS = `
*, *::before, *::after {
  animation: none !important;
  animation-delay: 0s !important;
  transition: none !important;
  transition-delay: 0s !important;
  scroll-behavior: auto !important;
  caret-color: transparent !important;
}
`

const MAX_HEIGHT = 3000
const wait = (ms) => new Promise((r) => setTimeout(r, ms))

/** Wait until the page has stopped loading: network idle, spinners gone, fonts ready. */
async function settle(page, extra = 400) {
  await page.waitForLoadState('domcontentloaded')
  await page.waitForLoadState('networkidle', { timeout: 4000 }).catch(() => {})
  await page
    .waitForFunction(
      () =>
        !document.querySelector(
          '[aria-busy="true"], [role="progressbar"], .animate-spin, [data-loading="true"]',
        ),
      null,
      { timeout: 8000 },
    )
    .catch(() => {})
  await page.evaluate(() => document.fonts.ready).catch(() => {})
  await wait(extra)
}

/** Navigate to a path and wait for a visible landmark. */
async function go(page, path, landmark) {
  await page.goto(`${BASE_URL}${path}`, { waitUntil: 'domcontentloaded' })
  await expectVisible(landmark)
  await settle(page)
}

async function expectVisible(locator, timeout = 20000) {
  await locator.first().waitFor({ state: 'visible', timeout })
}

const heading = (page, name) => page.getByRole('heading', { name, exact: false })
const button = (page, name, exact = false) => page.getByRole('button', { name, exact })

/** Click, then wait for the UI to settle. */
async function click(page, locator, { settleMs = 400 } = {}) {
  await locator.first().click({ timeout: 15000 })
  await settle(page, settleMs)
}

// ------------------------------------------------------------ report access

/** Open the configured report directly so later runs use the same fixture. */
async function openReport(page) {
  await go(page, `/datasets/${DATASET}/reports/${REPORT}`, page.getByTestId('dashboard-grid').or(page.locator('section[aria-label="Dashboard grid"]')))
  // Editable reports hand off asynchronously to their conversation workspace.
  // Do not click the transient standalone editor before that handoff finishes.
  if (ROLE === 'admin') await page.waitForURL(/\/conversations\/[^/?]+/, { timeout: 20000 })
  await expectVisible(page.getByTestId('dashboard-grid').or(page.locator('section[aria-label="Dashboard grid"]')))
  await settle(page, 800)
}

// ------------------------------------------------------------------ screens
//
// Each screen: { name, run(page, ctx), skip? }. `run` reaches the state; the harness then
// freezes animations and takes the screenshot. Order is the file number. Add new screens at
// the END so existing numbers stay stable between runs.

const screens = [
  {
    name: 'login',
    // The dev app is signed in through bootstrap headers; fake "no session" to see the form.
    run: async (page) => {
      await page.route('**/api/auth/session', (route) =>
        route.fulfill({
          status: 401,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'Not authenticated' }),
        }),
      )
      await go(page, '/login', page.getByRole('button', { name: /sign in|log in|continue/i }))
    },
  },
  {
    name: 'accept-invite',
    run: async (page) => {
      await page.route('**/api/auth/session', (route) =>
        route.fulfill({
          status: 401,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'Not authenticated' }),
        }),
      )
      await page.goto(`${BASE_URL}/accept-invite`, { waitUntil: 'domcontentloaded' })
      await expectVisible(page.locator('main, form, h1').first())
      await settle(page)
    },
  },
  {
    name: 'session-recovery',
    // Fake an ended session: the datasets request answers 401 with a typed code.
    run: async (page) => {
      await page.route(/\/api\/workspaces\/[^/]+\/datasets(\?.*)?$/, (route) =>
        route.request().method() === 'GET'
          ? route.fulfill({
              status: 401,
              contentType: 'application/json',
              body: JSON.stringify({ code: 'session_invalid', detail: 'Session ended' }),
            })
          : route.continue(),
      )
      await page.goto(`${BASE_URL}/datasets`, { waitUntil: 'domcontentloaded' })
      await expectVisible(heading(page, /session has ended/i))
      await settle(page)
    },
  },
  {
    name: ROLE === 'member' && !MEMBER_HAS_DATASETS ? 'datasets-list-empty-member' : 'datasets-list',
    run: async (page) => {
      if (ROLE === 'member' && !MEMBER_HAS_DATASETS) {
        await go(page, '/datasets', page.getByRole('heading', { name: 'Point EtchBI at a table' }))
      } else {
        await go(page, '/datasets', page.getByTestId('dataset-card'))
      }
    },
  },
  {
    name: 'datasets-list-sidebar-groups-open',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await go(page, '/datasets', page.getByTestId('dataset-card'))
      await openSidebarGroups(page)
    },
  },
  {
    name: 'datasets-cards-view',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await go(page, '/datasets', page.getByTestId('dataset-card'))
      await click(page, button(page, /Cards view/))
    },
  },
  {
    name: 'command-palette',
    run: async (page) => {
      await go(
        page,
        '/datasets',
        ROLE === 'member' && !MEMBER_HAS_DATASETS
          ? page.getByRole('heading', { name: 'Point EtchBI at a table' })
          : page.getByTestId('dataset-card'),
      )
      await page.keyboard.press('Control+k')
      await expectVisible(page.getByRole('dialog'))
      await settle(page)
    },
  },
  {
    name: 'dataset-switcher',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await go(page, `/datasets/${DATASET}/conversations/${CONVERSATION}`, page.getByTestId('answer-card'))
      await click(page, button(page, /Active dataset/))
      await expectVisible(page.getByRole('dialog').or(page.getByRole('listbox')).or(page.locator('[data-radix-popper-content-wrapper]')))
      await settle(page)
    },
  },
  {
    name: 'datasets-new',
    skip: ROLE === 'member' ? 'Dataset creation is not available to this member; an inaccessible route is not captured as the page target.' : null,
    run: async (page) => {
      await go(page, '/datasets/new', page.locator('h1, h2').first())
    },
  },
  {
    name: 'dataset-configure',
    skip: ROLE === 'member' ? 'Configurator access is not available to this member; an inaccessible route is not captured as the page target.' : null,
    run: async (page) => {
      await go(page, `/datasets/${DATASET}/configure`, page.locator('h1, h2').first())
    },
  },
  {
    name: 'connections',
    // Listing connections is read-only and VIEW_CONNECTIONS is granted to every role.
    run: async (page) => {
      await go(page, '/connections', heading(page, /connections/i))
    },
  },
  {
    name: 'connections-new',
    skip: ROLE === 'member' ? 'Connection management is admin-only; not captured as a member target.' : null,
    run: async (page) => {
      await go(page, '/connections/new', page.locator('h1, h2').first())
    },
  },
  {
    name: 'connection-detail',
    // Viewing a connection is read-only and VIEW_CONNECTIONS is granted to every role.
    run: async (page) => {
      await go(page, `/connections/${CONNECTION}`, page.locator('h1').first())
    },
  },
  {
    name: 'settings-schema',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await go(page, `/datasets/${DATASET}/settings`, page.getByRole('tab', { name: /Schema/ }))
      await click(page, page.getByRole('tab', { name: /Schema/ }))
    },
  },
  {
    name: 'settings-semantic-layer',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await go(page, `/datasets/${DATASET}/settings`, page.getByRole('tab', { name: /Semantic layer/ }))
      await click(page, page.getByRole('tab', { name: /Semantic layer/ }), { settleMs: 800 })
    },
  },
  {
    name: 'settings-access',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await go(page, `/datasets/${DATASET}/settings`, page.getByRole('tab', { name: /Access/ }))
      await click(page, page.getByRole('tab', { name: /Access/ }), { settleMs: 800 })
    },
  },
  {
    name: 'settings-drift-banner',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    // Display-only fake: the drift endpoint reports changed columns.
    run: async (page) => {
      await page.route(/\/api\/workspaces\/[^/]+\/datasets\/[^/]+\/drift(\?.*)?$/, (route) =>
        route.request().method() === 'GET'
          ? route.fulfill({
              status: 200,
              contentType: 'application/json',
              body: JSON.stringify({
                additive: ['new_channel', 'new_region_code'],
                modifying: ['revenue_usd'],
                destructive: ['legacy_flag'],
                checked_at: '2026-10-01T09:00:00Z',
              }),
            })
          : route.continue(),
      )
      await go(page, `/datasets/${DATASET}/settings`, page.getByRole('tab', { name: /Schema/ }))
      await expectVisible(page.getByText(/new_channel/))
      await settle(page)
    },
  },
  {
    name: 'chat-empty',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await go(page, `/datasets/${EMPTY_DATASET}/conversations`, page.locator('textarea, [contenteditable="true"]'))
    },
  },
  {
    name: 'chat-answer',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await go(page, `/datasets/${DATASET}/conversations/${CONVERSATION}`, page.getByTestId('answer-card'))
    },
  },
  {
    name: 'chat-work-steps-open',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await go(page, `/datasets/${DATASET}/conversations/${CONVERSATION}`, page.getByTestId('answer-card'))
      await click(page, page.getByTestId('agent-timeline-summary'))
    },
  },
  {
    name: 'chat-why-this-answer',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await go(page, `/datasets/${DATASET}/conversations/${CONVERSATION}`, page.getByTestId('answer-card'))
      await click(page, page.getByText('Why this answer?'))
    },
  },
  {
    name: 'chat-trace-open',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await go(page, `/datasets/${DATASET}/conversations/${CONVERSATION}`, page.getByTestId('answer-card'))
      await click(page, button(page, /View trace/), { settleMs: 800 })
      await expectVisible(page.getByRole('dialog'))
    },
  },
  {
    name: 'chat-error',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await go(page, `/datasets/${DATASET}/conversations/${ERROR_CONVERSATION}`, page.getByText(/couldn't finish this answer/i))
    },
  },
  {
    name: 'chat-degraded-banner',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    // Display-only fake: the health endpoint reports a degraded system.
    run: async (page) => {
      await page.route('**/health/degraded', (route) =>
        route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            degraded: true,
            reason: 'Answers are slower than usual. Please retry shortly.',
            failure_rate: { degraded: true, reason: null, attempt_count: 20, failure_count: 9 },
            authoring_pool: { degraded: false, availability: 'available', reason: null, pools: [] },
          }),
        }),
      )
      await go(page, `/datasets/${DATASET}/conversations/${CONVERSATION}`, page.getByTestId('answer-card'))
      await expectVisible(page.getByText(/slower than usual/))
      await settle(page)
    },
  },
  {
    name: 'chat-working',
    skip: 'Needs a live model turn (sends a chat message and calls the paid LLM).',
  },
  {
    name: 'kept-answers-list',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await go(page, `/datasets/${DATASET}/kept-answers`, heading(page, /Kept Answers/i))
      await page.getByText('Loading…', { exact: true }).waitFor({ state: 'hidden', timeout: 60000 })
      await settle(page, 800)
    },
  },
  {
    name: 'kept-answers-inspector',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await go(page, `/datasets/${DATASET}/kept-answers`, heading(page, /Kept Answers/i))
      await page.locator('button[aria-label^="Actions for"]').first().waitFor({ state: 'visible', timeout: 60000 })
      await click(page, page.locator('button[aria-label^="Actions for"]'))
      await click(page, page.getByRole('menuitem', { name: 'Inspect' }), { settleMs: 900 })
      await expectVisible(page.getByRole('dialog'))
    },
  },
  {
    name: 'reports-list',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await go(page, `/datasets/${DATASET}/reports`, page.getByTestId('dashboard-card'))
    },
  },
  {
    name: 'reports-empty',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await go(page, `/datasets/${EMPTY_DATASET}/reports`, heading(page, /Reports/))
      await settle(page, 600)
    },
  },
  {
    name: 'report-read',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await openReport(page)
    },
  },
  {
    name: 'report-arrange',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    // Toggles Arrange mode and leaves it without saving.
    run: async (page) => {
      await openReport(page)
      await click(page, button(page, /^Arrange$/), { settleMs: 800 })
    },
  },
  {
    name: 'report-filter-popover',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await openReport(page)
      await click(page, button(page, /Add filter/))
      await expectVisible(page.locator('[role="dialog"], [data-radix-popper-content-wrapper]'))
      await settle(page)
    },
  },
  {
    name: 'report-date-range',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await openReport(page)
      await click(page, page.getByTestId('period-chip'))
      await expectVisible(page.locator('[role="dialog"], [data-radix-popper-content-wrapper]'))
      await settle(page)
    },
  },
  {
    name: 'report-tile-menu',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await openReport(page)
      await click(page, button(page, /Tile options/))
      await expectVisible(page.getByRole('menu'))
      await settle(page)
    },
  },
  {
    name: 'report-publish-dialog',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    // Opens the dialog and stops: never confirms.
    run: async (page) => {
      await openReport(page)
      await click(page, button(page, /^Publish/), { settleMs: 800 })
      await expectVisible(page.getByRole('dialog'))
    },
  },
  {
    name: 'report-share-dialog',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await openReport(page)
      await click(page, button(page, /^Share/), { settleMs: 800 })
      await expectVisible(page.getByRole('dialog'))
      await page.getByText(/Loading workspace members/).waitFor({ state: 'hidden', timeout: 20000 })
    },
  },
  {
    name: 'report-shared-readonly',
    skip: 'Needs a share link, and creating one writes data (tokens are stored hashed, so existing ones cannot be reused).',
  },
  {
    name: 'workspace-settings',
    skip: ROLE === 'member' ? 'Workspace settings and invitations are not included in this member capture.' : null,
    run: async (page) => {
      await go(page, '/workspace/settings', page.getByText('Pending invites'))
      await settle(page, 600)
    },
  },
  {
    name: 'admin-jobs',
    skip: ROLE === 'member' ? 'Admin-only route is inaccessible to this member; no permission screen is recorded as the target.' : null,
    run: async (page) => {
      await go(page, '/admin/jobs', page.locator('h1').first())
      await settle(page, 600)
    },
  },
  {
    name: 'admin-versions',
    skip: ROLE === 'member' ? 'Admin-only route is inaccessible to this member; no permission screen is recorded as the target.' : null,
    run: async (page) => {
      await go(page, '/admin/versions', page.locator('h1').first())
      await settle(page, 600)
    },
  },
  {
    name: 'admin-widget-catalog',
    skip: ROLE === 'member' ? 'Admin-only route is inaccessible to this member; no permission screen is recorded as the target.' : null,
    run: async (page) => {
      await go(page, '/admin/widget-catalog', page.getByText('Revenue performance').first())
      await settle(page, 800)
    },
  },
  {
    name: 'health',
    run: async (page) => {
      await openShellHome(page)
      // Client-side routing avoids the development proxy's API /health endpoint.
      await page.evaluate(() => {
        window.history.pushState(window.history.state, '', '/health')
        window.dispatchEvent(new PopStateEvent('popstate'))
      })
      await expectVisible(page.getByRole('main', { name: 'Health page' }))
      await settle(page)
    },
  },
  {
    name: 'not-found',
    run: async (page) => {
      await go(page, '/this-page-does-not-exist', page.locator('h1, h2').first())
    },
  },
  {
    name: 'forbidden',
    // This is a permission state, distinct from the admin-only page target.
    skip: ROLE === 'admin' ? 'Only reachable as a member (run with --as member).' : null,
    run: async (page) => {
      await go(page, '/admin/jobs', page.getByRole('main', { name: 'Forbidden route' }))
      await expectVisible(page.getByRole('heading', { name: 'Not part of your role' }))
    },
  },
  {
    name: 'configurator-table-picker',
    skip: ROLE === 'member' ? 'Configurator table picker is admin-only in this workspace.' : null,
    // Query prefill enters step 2 and lists tables through GET requests only.
    run: async (page) => {
      await go(page, `/datasets/new?connection=${encodeURIComponent(CONNECTION)}`, page.locator('button[aria-label^="Select "]'))
      await expectVisible(page.getByText(/Select a table|Choose a table|available tables/i).or(page.locator('button[aria-label^="Select "]')))
      await settle(page, 500)
    },
  },
  {
    name: 'configurator-profile',
    skip: 'Requires continuing from the table picker, which starts a profiling job and persists a configurator session; not run in read-only capture.',
  },
  {
    name: 'configurator-clarify',
    skip: 'Requires a live profile and clarification interaction; reaching the completed state submits an answer or finalizes persisted configurator data.',
  },
  {
    name: 'shell-sidebar-collapsed',
    run: async (page) => {
      await openShellHome(page)
      await click(page, button(page, 'Collapse sidebar', true))
      await expectVisible(button(page, 'Expand sidebar', true))
    },
  },
  {
    name: 'shell-workspace-menu',
    run: async (page) => {
      await openShellHome(page)
      await click(page, button(page, 'Workspace menu', true))
      await expectVisible(page.getByRole('menu'))
    },
  },
  {
    name: 'shell-workspace-menu-collapsed',
    run: async (page) => {
      await openShellHome(page)
      await click(page, button(page, 'Collapse sidebar', true))
      await click(page, button(page, 'Workspace menu', true))
      await expectVisible(page.getByRole('menu'))
    },
  },
  {
    name: 'datasets-grouped-connections',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await go(page, '/datasets', page.getByTestId('dataset-card'))
      await page.getByLabel('Group datasets', { exact: true }).selectOption('connection')
      await expectVisible(page.getByTestId('dataset-group-header'))
      await settle(page)
    },
  },
  {
    name: 'datasets-grouped-status',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await go(page, '/datasets', page.getByTestId('dataset-card'))
      await page.getByLabel('Group datasets', { exact: true }).selectOption('status')
      await expectVisible(page.getByTestId('dataset-group-header'))
      await settle(page)
    },
  },
  {
    name: 'report-more-below-focus',
    skip: ROLE === 'member' && !MEMBER_HAS_FIXTURE_DATASET ? MEMBER_NO_DATASET : null,
    run: async (page) => {
      await openReport(page)
      const control = page.getByTestId('tile-more-below').first()
      await expectVisible(control)
      await control.focus()
      const visibleFocus = await control.evaluate((element) => {
        const style = getComputedStyle(element)
        const expectedWidth = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--focus-width'))
        return style.outlineStyle === 'solid' && parseFloat(style.outlineWidth) >= expectedWidth && expectedWidth > 0
      })
      if (!visibleFocus) throw new Error('More below has no visible keyboard focus outline')
    },
  },
]

async function openShellHome(page) {
  await go(page, '/datasets', ROLE === 'member' && !MEMBER_HAS_DATASETS
    ? heading(page, 'Point EtchBI at a table')
    : page.getByTestId('dataset-card'))
}

async function openSidebarGroups(page) {
  for (const name of ['Workspace', 'Admin']) {
    const trigger = page.getByRole('button', { name, exact: true })
    if (await trigger.count()) await trigger.first().click().catch(() => {})
  }
  await settle(page)
}

// -------------------------------------------------------------------- driver

function pad(n) {
  return String(n + 1).padStart(2, '0')
}

async function newContext(browser) {
  const context = await browser.newContext({ viewport: VIEWPORT, deviceScaleFactor: 1, locale: 'en-US', timezoneId: 'UTC' })
  await context.addInitScript(() => {
    const install = () => {
      if (document.getElementById('__capture_freeze')) return
      const style = document.createElement('style')
      style.id = '__capture_freeze'
      style.textContent = window.__FREEZE_CSS__
      document.documentElement.appendChild(style)
    }
    install()
    document.addEventListener('DOMContentLoaded', install)
  })
  await context.addInitScript((css) => {
    window.__FREEZE_CSS__ = css
  }, FREEZE_CSS)
  if (ROLE === 'member') {
    await context.route('**/api/**', (route) =>
      route.continue({
        headers: {
          ...route.request().headers(),
          'x-user-id': MEMBER_USER_ID,
          'x-workspace-id': MEMBER_WORKSPACE_ID,
        },
      }),
    )
  }
  return context
}

async function captureOne(browser, screen, index) {
  const file = `${pad(index)}-${screen.name}--desktop.png`
  const context = await newContext(browser)
  const page = await context.newPage()
  try {
    await screen.run(page)
    // Dataset detail and its permissions can settle after the Answer itself.
    // Dataset-scoped routes always wait for the expanded chip or collapsed rail.
    if (/\/datasets\/[0-9a-f-]{36}(?:\/|$)/i.test(new URL(page.url()).pathname)) {
      await page.waitForFunction(() => {
        if (document.querySelector('button[aria-label="Expand sidebar"]')) return true
        const chip = document.querySelector('button[aria-label^="Active dataset:"]')
        const name = chip?.getAttribute('aria-label')
          ?.replace(/^Active dataset: /, '').replace(/\. Click to switch\.$/, '')
        return Boolean(name && name !== '…')
      }, null, { timeout: 20000 })
      // A conversation's Schema label is rendered only after its own dataset
      // read answers, including the permissions that expose Answer actions.
      // Standalone settings/report dialogs intentionally have no chat header.
      if (/\/conversations(?:\/|$)/.test(new URL(page.url()).pathname)) {
        await page.locator('[aria-label="Dataset header"]')
          .getByText(/^Schema /).waitFor({ state: 'visible', timeout: 20000 })
      }
      await settle(page)
    }
    await page.addStyleTag({ content: FREEZE_CSS })
    await page.evaluate(() => document.fonts.ready)
    await page.evaluate(() => window.scrollTo(0, 0))
    await wait(150)
    // Pages with hundreds of cards can report a huge, mostly empty scroll height; past
    // MAX_HEIGHT we capture just the viewport so files stay reviewable and comparable.
    const height = await page.evaluate(() => document.documentElement.scrollHeight)
    await page.screenshot({ path: join(OUT, file), fullPage: height <= MAX_HEIGHT })
    return { file, status: 'ok' }
  } catch (error) {
    const message = String(error?.message || error).split('\n')[0].slice(0, 300)
    await page
      .screenshot({ path: join(OUT, `_failed-${file}`), fullPage: false })
      .catch(() => {})
    return { file, status: 'failed', error: message }
  } finally {
    await context.close()
  }
}

async function main() {
  mkdirSync(OUT, { recursive: true })
  const manifestPath = join(OUT, 'manifest.json')
  const previous = existsSync(manifestPath) ? JSON.parse(readFileSync(manifestPath, 'utf8')) : null
  if (previous && (previous.role !== ROLE || previous.baseUrl !== BASE_URL)) {
    throw new Error(`Refusing to merge incompatible manifest (existing role/baseUrl: ${previous.role}/${previous.baseUrl}; requested: ${ROLE}/${BASE_URL}). Use a separate output directory.`)
  }
  const byName = new Map((previous?.screens ?? []).map((s) => [s.name, s]))
  // Retain desktop evidence only; mobile files may remain as ignored legacy artifacts.
  for (const [name, entry] of byName) {
    const desktop = entry.viewports?.desktop
    entry.viewports = desktop ? { desktop } : {}
    entry.files = desktop?.status === 'ok' && desktop.file ? [desktop.file] : []
    if (desktop) {
      entry.status = desktop.status
      entry.error = desktop.error ?? null
    }
    byName.set(name, entry)
  }

  const saveManifest = () => {
    const screensInOrder = screens.map((s) => byName.get(s.name)).filter(Boolean)
    const manifest = {
      baseUrl: BASE_URL,
      role: ROLE,
      capturedAt: new Date().toISOString(),
      viewports: { desktop: VIEWPORT },
      screens: screensInOrder,
    }
    writeFileSync(manifestPath, `${JSON.stringify(manifest, null, 2)}\n`)
  }

  const started = Date.now()
  const browser = await chromium.launch()
  try {
    for (const [index, screen] of screens.entries()) {
      if (ONLY && !ONLY.some((fragment) => screen.name.includes(fragment))) continue
      const entry = { index: index + 1, name: screen.name, role: ROLE, files: [], status: 'ok', error: null, viewports: {} }
      if (screen.skip) {
        entry.status = 'skipped'
        entry.error = screen.skip
        console.log(`[skip] ${pad(index)} ${screen.name}: ${screen.skip}`)
      } else {
        const t0 = Date.now()
        const result = await captureOne(browser, screen, index)
        entry.viewports.desktop = { file: result.file, status: result.status, error: result.error ?? null }
        if (result.status === 'ok') entry.files.push(result.file)
        else {
          entry.status = 'failed'
          entry.error = result.error
        }
        console.log(`[${result.status}] ${pad(index)} ${screen.name} (desktop, ${((Date.now() - t0) / 1000).toFixed(1)}s)${result.error ? ` ${result.error}` : ''}`)
      }
      byName.set(screen.name, entry)
      saveManifest()
    }
  } finally {
    await browser.close()
  }

  const ordered = screens.map((s) => byName.get(s.name)).filter(Boolean)
  saveManifest()
  const count = (status) => ordered.filter((s) => s.status === status).length
  console.log(
    `\nDone in ${((Date.now() - started) / 1000).toFixed(0)}s: ${count('ok')} ok, ${count('failed')} failed, ${count('skipped')} skipped. Manifest: ${manifestPath}`,
  )
  if (count('failed') > 0) process.exitCode = 1
}

await main()
