import { mkdirSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { expect, test } from './fixtures'
import {
  ACCEPTED_INVITATION_TOKEN,
  ALREADY_MEMBER_INVITATION_TOKEN,
  DASHBOARD_ID,
  DATASET_ID,
  EXPIRED_INVITATION_TOKEN,
  MATCHING_INVITATION_TOKEN,
  MISMATCHED_INVITATION_TOKEN,
  NEW_ACCOUNT_INVITATION_TOKEN,
  PUBLIC_SHARE_TOKEN,
  REVOKED_INVITATION_TOKEN,
  UX_WORKSPACES,
} from './mock-api'
import {
  activateDatasetCard,
  assertNoPageOverflow,
  dashboardPath,
  jobsMain,
  openShareDashboard,
  openCommandPalette,
  openDashboard,
  openDataset,
  openJobs,
  openWorkspace,
  searchCommandPalette,
  selectedPaletteOption,
  type FaultName,
} from './navigation'

const testDir = path.dirname(fileURLToPath(import.meta.url))
const repoDir = path.resolve(testDir, '../../..')
const reviewedEvidenceDir = path.join(repoDir, 'quality-reports/e2e-evidence/wave-2')

test.describe('UX remediation hermetic browser baseline', () => {
  test.afterEach(async ({ ux, capabilityMismatches }) => {
    expect(ux.getUnhandledRequests()).toEqual([])
    // UX-006 Slice D: no journey may issue a request for a Workspace capability
    // its own session says it lacks. See `fixtures.ts`.
    expect(capabilityMismatches).toEqual([])
  })

  test('an Admin can move between two disposable workspaces and open a dataset', async ({
    page,
    ux,
  }) => {
    await openWorkspace(page, ux, { role: 'admin', workspace: 'alpha' })

    await openDataset(page, ux, { role: 'admin', workspace: 'beta' })
    await expect(page.getByRole('banner', { name: 'Dataset header' })).toBeVisible()
  })

  test('the datasets surface has no page-level horizontal overflow', async ({ page, ux }) => {
    await openWorkspace(page, ux, { role: 'viewer', workspace: 'alpha' })
    await assertNoPageOverflow(page)
  })

  test('@visual representative datasets baseline', async ({ page, ux }) => {
    await openWorkspace(page, ux, { role: 'member', workspace: 'alpha' })
    await expect(page).toHaveScreenshot('datasets.png', { fullPage: true })
  })

  // The identity footer must sit at the BOTTOM of the sidebar for every role.
  // It used to, only by accident: the sole flex spacer in the column was the
  // Admin group's own wrapper, and that group is hidden for Member and Viewer
  // (neither holds MANAGE_WORKSPACE/MANAGE_DATASETS), so for them nothing grew
  // and the footer floated up under "Workspace" with dead space beneath it.
  // Only an admin ever saw it correct. Asserted as geometry rather than as a
  // style, because the bug was that a style existed on the wrong element.
  for (const role of ['viewer', 'member', 'admin'] as const) {
    test(`the sidebar identity footer stays pinned to the bottom for a ${role}`, async ({
      page,
      ux,
    }) => {
      await openWorkspace(page, ux, { role, workspace: 'alpha' })

      const sidebar = page.getByLabel('Workspace sidebar')
      await expect(sidebar).toBeVisible()
      const sidebarBox = await sidebar.boundingBox()
      const footerBox = await sidebar.locator('footer').boundingBox()
      expect(sidebarBox).not.toBeNull()
      expect(footerBox).not.toBeNull()

      // The footer's bottom edge meets the sidebar's own bottom edge. A 2px
      // tolerance absorbs sub-pixel layout rounding and nothing else — the
      // defect left a gap of hundreds of pixels.
      const gap =
        sidebarBox!.y + sidebarBox!.height - (footerBox!.y + footerBox!.height)
      expect(gap).toBeLessThanOrEqual(2)
    })
  }

  test('role fixtures expose distinct dashboard capabilities', async ({ page, ux }) => {
    await openDashboard(page, ux, { role: 'admin', workspace: 'alpha' })
    await expect(page.getByRole('button', { name: 'Refresh tiles' })).toBeVisible()
    ux.clearRequestLog()
    await page.getByRole('button', { name: 'Refresh tiles' }).click()
    await expect(page.getByText('Refreshing 1 tile…')).toBeVisible()
    expect(ux.getRequestPaths()).toContain(
      `POST /api/workspaces/${UX_WORKSPACES.alpha.id}/pins/pin-dashboard-fixture/refresh`,
    )
    await page.getByRole('button', { name: 'Edit', exact: true }).click()
    await expect(page.getByRole('button', { name: 'Share', exact: true })).toBeVisible()

    await openDashboard(page, ux, { role: 'member', workspace: 'alpha' })
    await expect(page.getByRole('button', { name: 'Refresh tiles' })).toBeVisible()
    await page.getByRole('button', { name: 'Edit', exact: true }).click()
    await expect(page.getByRole('button', { name: 'Share', exact: true })).toHaveCount(0)

    await openDashboard(page, ux, { role: 'viewer', workspace: 'alpha' })
    await expect(page.getByText('Read-only viewer')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Edit', exact: true })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Refresh tiles' })).toHaveCount(0)
  })

  test('@evidence an unknown authenticated path lands on Not Found, not a blank shell', async ({
    page,
    ux,
  }) => {
    // UX-007's original evidence was a LIVE navigation rendering an empty
    // AppShell, so it is proven by navigating rather than by unit assertion.
    ux.setActor({ role: 'member', workspace: 'alpha' })
    await page.goto('/datasets/does-not-exist/nonsense')

    await expect(page.getByRole('main', { name: 'Not found' })).toBeVisible()
    await expect(
      page.getByRole('heading', { name: "We couldn't find that page" }),
    ).toBeVisible()
    await expect(page.getByRole('link', { name: 'Go to Datasets' })).toHaveAttribute(
      'href',
      '/datasets',
    )
    // Unknown must stay distinct from forbidden.
    await expect(page.getByText('Not part of your role')).toHaveCount(0)

    if (process.env.ETCHBI_UX_EVIDENCE === '1') {
      mkdirSync(reviewedEvidenceDir, { recursive: true })
      await page.screenshot({
        path: path.join(reviewedEvidenceDir, 'ux-007-not-found-1440x900.png'),
        fullPage: false,
      })
    }
  })

  test('a bare dataset deep link resolves to a real destination', async ({ page, ux }) => {
    ux.setActor({ role: 'member', workspace: 'alpha' })
    await page.goto(`/datasets/${DATASET_ID}`)

    // Member holds chat_dataset and the fixture grants this Dataset's CHAT
    // grant, so Conversations is the primary destination.
    await expect(page).toHaveURL(new RegExp(`/datasets/${DATASET_ID}/conversations$`))
    await expect(page.getByRole('main', { name: 'Not found' })).toHaveCount(0)
  })

  test('a Member cannot mount operations diagnostics or their protected requests', async ({
    page,
    ux,
  }) => {
    ux.setActor({ role: 'member', workspace: 'alpha' })

    for (const route of ['/admin/jobs', '/admin/versions']) {
      ux.clearRequestLog()
      await page.goto(route)
      await expect(page.getByRole('main', { name: 'Forbidden route' })).toBeVisible()
      await expect(page.getByRole('heading', { name: 'Not part of your role' })).toBeVisible()
      expect(
        ux.getRequestPaths().some((requestPath) =>
          requestPath.includes('/admin/jobs') ||
          requestPath.includes('/admin/queue') ||
          requestPath.includes('/admin/versions'),
        ),
      ).toBe(false)
    }
  })

  // ── UX-007: generated links are proven by navigation ──────────────────────
  //
  // The program's principle 5 — "Generated links are tested by navigation.
  // String assertions are insufficient for a routing contract." — and UX-007's
  // own founding evidence: Jobs emitted `/pins?pin=…`, `/datasets/:id` and
  // `/dashboards/:id`, and live navigation rendered a blank AppShell. Every
  // journey below therefore CLICKS the link the page rendered and asserts the
  // DESTINATION PAGE'S OWN identity. A URL assertion alone would not have
  // caught the original defect — the URL was right and the page was empty —
  // so it is only ever the secondary check here.
  //
  // SCOPE NOTE 1, deliberately not papered over: `subjectDestination` routes a
  // `connection` subject too, but no job kind produces one — `_subject_ref`
  // (`backend/api/routes/admin.py`) maps every kind it knows to `pin`,
  // `dataset` or `dashboard`, and `connection` / `workspace` are declared on
  // `AdminJobSubject.type` without a producer. There is no Jobs `connection`
  // journey below because the server cannot serve that row; asserting it would
  // require a fixture the resolver forbids. That branch stays covered by
  // `src/features/jobs/__tests__/jobIndex.test.ts`.
  //
  // SCOPE NOTE 2: `subjectDestination` also gates
  // each destination through `isRoutePatternAllowed`, but `/admin/jobs` is
  // `view_operations` and every role holding it in the shipped matrix is an
  // Admin, who holds every capability. That gate is therefore NOT exercisable
  // from this page, and no Member-on-Jobs journey is faked to pretend it is —
  // it stays proven by the unit tests in
  // `src/features/jobs/__tests__/jobIndex.test.ts`. The command palette below
  // is where role variation is genuinely exercised, because a Viewer can
  // actually reach it.

  test('a Jobs dataset subject link opens that Dataset, not a blank shell', async ({
    page,
    ux,
  }) => {
    await openJobs(page, ux, { role: 'admin', workspace: 'alpha' })

    await jobsMain(page).getByRole('link', { name: 'fixture.alpha_orders' }).click()

    // The destination page's OWN identity. `/datasets/:datasetId` renders
    // nothing itself — it resolves to the actor's primary Dataset destination,
    // which for an Admin holding this Dataset's CHAT grant is Conversations.
    //
    // The active-dataset chip is the discriminating half: the Chat banner's
    // own text is the static string "Dataset chat" and never names a Dataset,
    // so it proves only the page TYPE. The chip names the entity the shell
    // actually resolved, which is what "reaches its intended entity" means.
    await expect(page.getByRole('banner', { name: 'Dataset header' })).toBeVisible()
    await expect(
      page.getByRole('button', { name: /active dataset: alpha_orders/i }),
    ).toBeVisible()
    await expect(page.getByRole('main', { name: 'Not found' })).toHaveCount(0)
    await expect(page).toHaveURL(new RegExp(`/datasets/${DATASET_ID}/conversations$`))
  })

  test('a Jobs dashboard subject link opens that dashboard', async ({ page, ux }) => {
    await openJobs(page, ux, { role: 'admin', workspace: 'alpha' })

    await jobsMain(page).getByRole('link', { name: 'Fixture dashboard' }).click()

    await expect(page.getByRole('heading', { name: 'Fixture dashboard' })).toBeVisible()
    await expect(page.getByText('Fixture dashboard summary.')).toBeVisible()
    await expect(page).toHaveURL(
      new RegExp(`/datasets/${DATASET_ID}/reports/${DASHBOARD_ID}$`),
    )
  })

  test('a Jobs pin subject link opens the Dataset pinned library, which is the whole contract', async ({
    page,
    ux,
  }) => {
    await openJobs(page, ux, { role: 'admin', workspace: 'alpha' })

    await jobsMain(page).getByRole('link', { name: 'Fixture summary' }).click()

    // Asserting what the contract IS, not what a reader might expect: a pin
    // subject resolves to the Dataset's Pins LIBRARY. An exact Pin detail
    // route does not exist — that is UX-026 — so a link to one would be
    // precisely the dead destination UX-007 exists to stop.
    await expect(page.getByRole('heading', { name: 'Kept Answers' })).toBeVisible()
    await expect(page.getByText('Fixture summary')).toBeVisible()
    await expect(page).toHaveURL(new RegExp(`/datasets/${DATASET_ID}/kept-answers$`))
  })

  test('a Jobs subject whose target was deleted offers no link at all', async ({
    page,
    ux,
  }) => {
    await openJobs(page, ux, { role: 'admin', workspace: 'alpha' })
    const main = jobsMain(page)

    // The row is present — a failure against a deleted target is still a
    // failure worth seeing — and its label is NOT a link. Both halves matter:
    // asserting only the absence would pass on a page that dropped the row.
    await expect(main.getByText('Deleted pin')).toBeVisible()
    await expect(main.getByRole('link', { name: 'Deleted pin' })).toHaveCount(0)
  })

  test('the command palette opens a pin result destination by keyboard', async ({
    page,
    ux,
  }) => {
    await openDataset(page, ux, { role: 'admin', workspace: 'alpha' })
    await openCommandPalette(page)

    // 'alpha_orders' matches the Dataset by name and the pin by its parent
    // Dataset, and `commandPaletteFilter` orders Pins before Datasets.
    await searchCommandPalette(page, 'alpha_orders', 2)
    await expect(selectedPaletteOption(page)).toHaveText(/Fixture summary/)

    await page.keyboard.press('Enter')

    await expect(page.getByRole('dialog', { name: 'Fixture summary' })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Fixture summary' })).toBeVisible()
    await expect(page).toHaveURL(new RegExp(`/datasets/${DATASET_ID}/kept-answers\\?q=Fixture%20summary&pin=`))
  })

  test('a reopened Report follows the edited period on first read and reset', async ({ page, ux }) => {
    ux.enableEditedPeriod()
    await openDashboard(page, ux, { role: 'viewer', workspace: 'alpha' })
    const period = page.getByTestId('period-chip')
    const july = page.getByText('North Hub signups 4,091.')
    const august = page.getByText('North Hub signups 4,989.')
    await expect(period).toContainText('Jul 2026')
    await expect(july).toBeVisible()
    await expect(august).toHaveCount(0)
    await period.click()
    await page.getByRole('button', { name: 'Custom', exact: true }).click()
    await page.getByLabel('Start date').fill('2026-08-01')
    await page.getByLabel('End date').fill('2026-08-31')
    await page.getByRole('button', { name: 'Apply', exact: true }).click()
    await expect(period).toContainText('Aug 2026')
    await expect(august).toBeVisible()
    await page.getByRole('button', { name: 'Use the report’s period' }).click()
    await expect(period).toContainText('Jul 2026')
    await expect(july).toBeVisible()
    await page.reload()
    await expect(period).toContainText('Jul 2026')
    await expect(july).toBeVisible()
    await expect(august).toHaveCount(0)
  })

  test('an editable report opens its canonical Conversation and Dataset artifact menu', async ({ page, ux }) => {
    ux.enableCanonicalReportJourney()
    ux.setActor({ role: 'admin', workspace: 'alpha' })
    await page.goto(dashboardPath())

    await expect(page).toHaveURL(new RegExp(`/datasets/${DATASET_ID}/conversations/conversation-alpha$`))
    await expect(page.getByRole('textbox', { name: 'Ask a question' })).toBeVisible()
    await page.getByRole('button', { name: 'Add a Kept Answer or open a report' }).click()
    const picker = page.getByRole('dialog', { name: 'Use an artifact' })
    await expect(picker.getByRole('button', { name: /Fixture summary/ })).toBeVisible()
    await picker.getByRole('button', { name: 'Reports' }).click()
    await expect(picker.getByRole('button', { name: 'Fixture dashboard' })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(picker).toHaveCount(0)
  })

  test('the canonical Conversation picker stays keyboard reachable at compact width and 200% zoom', async ({ page, ux }) => {
    ux.enableCanonicalReportJourney()
    ux.setActor({ role: 'admin', workspace: 'alpha' })
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await page.setViewportSize({ width: 1024, height: 768 })
    await page.goto(dashboardPath())
    await expect(page).toHaveURL(new RegExp(`/datasets/${DATASET_ID}/conversations/conversation-alpha$`))
    await assertNoPageOverflow(page)

    await page.setViewportSize({ width: 512, height: 384 })
    await page.getByRole('button', { name: 'Add a Kept Answer or open a report' }).focus()
    await page.keyboard.press('Enter')
    const picker = page.getByRole('dialog', { name: 'Use an artifact' })
    const search = picker.getByRole('textbox', { name: 'Search artifacts' })
    await expect(search).toBeVisible()
    // Visible is not yet interactive. Radix mounts a modal dialog's content,
    // then registers its dismissable layer one effect cycle later; until then
    // the content inherits `pointer-events: none` from the body and a document
    // Escape handler ignores the key. `auto` is the dialog accepting input,
    // which is the state a person reaches before they can press Escape.
    await expect(picker).toHaveCSS('pointer-events', 'auto')
    await search.focus()
    await search.press('Escape')
    await expect(picker).toHaveCount(0)
    await expect(page.getByRole('textbox', { name: 'Ask a question' })).toBeVisible()
  })

  test('the command palette opens a dataset result destination by keyboard', async ({
    page,
    ux,
  }) => {
    await openDataset(page, ux, { role: 'admin', workspace: 'alpha' })
    await openCommandPalette(page)

    await searchCommandPalette(page, 'alpha_orders', 2)
    await page.keyboard.press('ArrowDown')
    // ANCHORED on purpose. A palette option renders `label` then
    // `parentDatasetName` in adjacent spans with no separator
    // (`CommandPalette.tsx`), so the PIN option's text is
    // "Fixture summaryalpha_orders" and the DATASET option's is
    // "alpha_ordersalpha warehouse". An unanchored /alpha_orders/ matches
    // BOTH — the pin's parent Dataset name is this Dataset's `table_name` —
    // and Pins sort before Datasets, so it would still pass if ArrowDown had
    // moved nothing. Only the start anchor tells the two apart.
    await expect(selectedPaletteOption(page)).toHaveText(/^alpha_orders/)

    await page.keyboard.press('Enter')

    // As above: the chip, not the banner, is what names the destination.
    await expect(page.getByRole('banner', { name: 'Dataset header' })).toBeVisible()
    await expect(
      page.getByRole('button', { name: /active dataset: alpha_orders/i }),
    ).toBeVisible()
    await expect(page.getByRole('main', { name: 'Not found' })).toHaveCount(0)
    await expect(page).toHaveURL(new RegExp(`/datasets/${DATASET_ID}/conversations$`))
  })

  test('the command palette never offers a result the role cannot reach', async ({
    page,
    ux,
  }) => {
    // The positive half comes first ON PURPOSE. A Viewer assertion alone would
    // pass on a palette that offered nothing to anyone.
    await openDataset(page, ux, { role: 'admin', workspace: 'alpha' })
    await openCommandPalette(page)
    await searchCommandPalette(page, 'alpha_orders', 2)
    await expect(
      page.getByRole('option', { name: /Fixture summary/ }),
    ).toBeVisible()
    await page.keyboard.press('Escape')

    // A Viewer holds neither `pin_create` (so Pins are not listed, let alone
    // linked) nor `chat_dataset` (so the same Dataset result resolves to a
    // destination the role can actually open).
    ux.setActor({ role: 'viewer', workspace: 'alpha' })
    await page.goto(`/datasets/${DATASET_ID}/reports`)
    // Navigation can finish before session hydration mounts the shell shortcut.
    await expect(page.getByRole('heading', { name: 'Reports', exact: true })).toBeVisible()
    await openCommandPalette(page)
    await searchCommandPalette(page, 'alpha_orders', 1)
    await expect(page.getByRole('option', { name: /Fixture summary/ })).toHaveCount(0)
    await expect(selectedPaletteOption(page)).toHaveText(/alpha_orders/)

    await page.keyboard.press('Enter')

    await expect(page.getByRole('heading', { name: 'Reports', exact: true })).toBeVisible()
    await expect(page).toHaveURL(new RegExp(`/datasets/${DATASET_ID}/reports$`))
    await expect(page.getByRole('main', { name: 'Forbidden route' })).toHaveCount(0)
  })

  test('@evidence a Member without this dataset chat grant reads without a composer', async ({
    page,
    ux,
  }) => {
    // The Member holds the `chat_dataset` capability — the route resolves —
    // but not this Dataset's own CHAT grant, which every write on the page
    // needs. Listing its conversations needs only the VIEW grant, so the read
    // is legitimate and must survive.
    // Named rather than "any textbox": the redesigned chat sidebar carries a
    // conversation search, so a bare `getByRole('textbox')` matches two
    // elements and asserts something this test never meant. What is gated is
    // the *composer*, and searching the history you are allowed to read is not.
    const composer = page.getByRole('textbox', { name: 'Ask a question' })
    const conversationSearch = page.getByRole('textbox', {
      name: 'Search conversations',
    })

    ux.setActor({ role: 'member', workspace: 'alpha' })
    await page.goto(`/datasets/${DATASET_ID}/conversations`)
    await expect(composer).toBeVisible()

    ux.setActor({ role: 'member', workspace: 'alpha', datasetChatGrant: false })
    ux.clearRequestLog()
    await page.goto(`/datasets/${DATASET_ID}/conversations`)

    await expect(
      page.getByText(/read this dataset's conversations/i),
    ).toBeVisible()
    await expect(composer).toHaveCount(0)
    // The read the server grants is preserved, search included — withholding it
    // would deny a capability this member actually holds.
    await expect(conversationSearch).toBeVisible()
    await expect(page.getByRole('button', { name: /new conversation/i })).toHaveCount(0)
    await expect(
      page.getByRole('button', { name: /how many orders are in this fixture/i }),
    ).toHaveCount(0)
    await expect(
      page.getByRole('link', { name: /open this dataset's reports/i }),
    ).toHaveAttribute('href', `/datasets/${DATASET_ID}/reports`)

    // Never reaches a write endpoint, and the forbidden route state is NOT
    // what is being shown — the read the server grants is preserved.
    expect(
      ux.getRequestPaths().some((requestPath) =>
        requestPath.startsWith('POST') &&
        (requestPath.includes('/conversations') || requestPath.includes('/messages')),
      ),
    ).toBe(false)
    await expect(page.getByRole('main', { name: 'Forbidden route' })).toHaveCount(0)

    if (process.env.ETCHBI_UX_EVIDENCE === '1') {
      mkdirSync(reviewedEvidenceDir, { recursive: true })
      await page.screenshot({
        path: path.join(reviewedEvidenceDir, 'ux-006-chat-without-dataset-grant-1440x900.png'),
        fullPage: false,
      })
    }
  })

  test('@evidence a Viewer connections index is read-only with no management affordance', async ({
    page,
    ux,
  }) => {
    // Every role holds `view_connections`, so this page is genuinely reachable
    // for a Viewer — the whole point of the gate is that reaching it must not
    // advertise the `manage_connections` operations behind it.
    ux.setActor({ role: 'admin', workspace: 'alpha' })
    await page.goto('/connections')
    await expect(page.getByRole('link', { name: 'Add connection' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Test all' })).toBeVisible()

    ux.setActor({ role: 'viewer', workspace: 'alpha' })
    ux.clearRequestLog()
    await page.goto('/connections')

    await expect(page.getByRole('link', { name: 'alpha warehouse' })).toBeVisible()
    for (const name of [
      'Add connection',
      'Test all',
      'Test alpha warehouse',
      'Update credentials for alpha warehouse',
      'Remove alpha warehouse',
      'New dataset on alpha warehouse',
    ]) {
      await expect(page.getByRole('button', { name, exact: true })).toHaveCount(0)
      await expect(page.getByRole('link', { name, exact: true })).toHaveCount(0)
    }

    // The read-only keyboard map must not reach a privileged endpoint either.
    await page.keyboard.press('ArrowDown')
    await page.keyboard.press('t')
    await page.keyboard.press('Delete')
    await expect(page.getByRole('dialog')).toHaveCount(0)
    expect(
      ux.getRequestPaths().some((requestPath) =>
        requestPath.includes('/connections/') || requestPath.includes('privilege-snippet'),
      ),
    ).toBe(false)

    if (process.env.ETCHBI_UX_EVIDENCE === '1') {
      mkdirSync(reviewedEvidenceDir, { recursive: true })
      await page.screenshot({
        path: path.join(reviewedEvidenceDir, 'ux-006-viewer-connections-index-1440x900.png'),
        fullPage: false,
      })
    }
  })

  test('@evidence a Viewer dashboard list stays read-only when it is empty', async ({ page, ux }) => {
    ux.setActor({ role: 'viewer', workspace: 'alpha' })
    await page.goto(`/datasets/${DATASET_ID}/reports`)

    await expect(page.getByRole('heading', { name: 'Reports', exact: true })).toBeVisible()
    await expect(
      page.getByText('Reports shared with this Dataset will appear here.'),
    ).toBeVisible()
    await expect(page.getByRole('button', { name: /build with ai/i })).toHaveCount(0)
    await expect(page.getByRole('button', { name: /new dashboard/i })).toHaveCount(0)

    if (process.env.ETCHBI_UX_EVIDENCE === '1') {
      mkdirSync(reviewedEvidenceDir, { recursive: true })
      await page.screenshot({
        path: path.join(reviewedEvidenceDir, 'ux-006-viewer-dashboard-list-1440x900.png'),
        fullPage: false,
      })
    }
  })

  test('a forbidden Dataset dashboard list offers named recovery', async ({ page, ux }) => {
    ux.setActor({ role: 'viewer', workspace: 'alpha' })
    ux.setFault({
      kind: 'forbidden',
      path: `/datasets/${DATASET_ID}/dashboards`,
      times: Infinity,
    })
    await page.goto(`/datasets/${DATASET_ID}/reports`)

    await expect(
      page.getByRole('heading', {
        name: "You don't have access to this Dataset's reports.",
      }),
    ).toBeVisible()
    await expect(page.getByRole('link', { name: 'Back to datasets' })).toHaveAttribute(
      'href',
      '/datasets',
    )
    await expect(page.getByText('Could not load reports.')).toHaveCount(0)
  })

  test('forbidden dataset access shows a named recovery state in the UI', async ({ page, ux }) => {
    // A MEMBER, deliberately — this test is about a SERVER 403 on the dataset
    // producing a named page-level recovery state, and the role was always
    // incidental to that. Since UX-006 Slice B, a Viewer cannot reach
    // `/datasets/:id/chat` at all: they lack `chat_dataset`, so the route is
    // denied client-side and the forbidden-route screen renders before any
    // request is made — that gap is now closed (UX-006 Slice C item 1): the
    // dataset row's primary destination is capability-derived, so a Viewer's
    // card no longer targets Chat at all, it targets Dashboards instead.
    // That is why this remains a Member journey: the preceding test now owns
    // the Viewer's named Dashboard-list 403 recovery, while this one proves
    // the distinct Chat/Dataset-detail recovery copy reached by Admin/Member.
    await openWorkspace(page, ux, { role: 'member', workspace: 'alpha' })
    ux.setFault({ kind: 'forbidden', path: '/datasets/dataset-fixture', times: Infinity })
    await activateDatasetCard(page)

    await expect(page.getByRole('heading', { name: "You don't have access to this dataset." })).toBeVisible()
    await expect(page.getByText('Ask an admin for access.')).toBeVisible()
  })

  test('a direct forbidden dashboard route offers named access recovery', async ({ page, ux }) => {
    ux.setActor({ role: 'viewer', workspace: 'alpha' })
    ux.setFault({ kind: 'forbidden', path: '/dashboards/dashboard-fixture', times: 4 })
    await page.goto(dashboardPath())

    await expect(page.getByLabel('Dashboard access denied')).toBeVisible()
    await expect(page.getByText("You don't have access to this report.")).toBeVisible()
    await expect(
      page.getByText('Ask a report manager to change its visibility or share it with you.'),
    ).toBeVisible()
    await expect(page.getByRole('link', { name: 'Back to datasets' })).toHaveAttribute(
      'href',
      '/datasets',
    )
  })

  test('a retryable server failure is visible on the real datasets surface', async ({ page, ux }) => {
    ux.setActor({ role: 'member', workspace: 'alpha' })
    ux.setFault({ kind: 'server-error', path: '/datasets', times: Infinity })
    await page.goto('/datasets')

    await expect(page.getByRole('alert')).toHaveText('Could not load datasets.')
  })

  test('a signed-out share link goes to sign-in and requests nothing about the report', async ({
    page,
    ux,
  }) => {
    // ADR 0011 (amended 2026-10-01): a share link opens only for a signed-in
    // member. Without a session the viewer lands on sign-in — never on a
    // report — and the app does not even ask the API for it.
    ux.clearFault()
    ux.setActor({ role: 'anonymous-share-viewer', workspace: 'alpha' })
    ux.clearRequestLog()
    await page.goto(dashboardPath(PUBLIC_SHARE_TOKEN))

    await expect(page.getByRole('main', { name: 'Login page' })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Public fixture dashboard' })).toHaveCount(0)
    expect(ux.getRequestPaths().some((requestPath) => requestPath.includes('/dashboards/'))).toBe(
      false,
    )
  })

  test('a signed-in member opens a share link read-only inside the workspace shell', async ({
    page,
    ux,
  }) => {
    await openShareDashboard(page, ux, { role: 'admin', workspace: 'alpha' })

    // Consumption-only even for an admin: the token grants viewing, so the
    // ambient edit/refresh capabilities never turn a shared view into an
    // editing surface.
    await expect(page.getByLabel('Workspace sidebar')).toBeVisible()
    await expect(page.getByText('Read-only viewer')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Edit', exact: true })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Refresh tiles' })).toHaveCount(0)
  })

  test('@evidence a share link member can use its declared filter with no denial', async ({
    page,
    ux,
  }) => {
    // UX-005's central promise: a share is not just a first paint. The
    // controls it declares have to work under the token (and the member's
    // session).
    await openShareDashboard(page, ux, { role: 'member', workspace: 'alpha' })
    ux.clearRequestLog()

    await expect(page.getByText('Fixture dashboard summary.')).toBeVisible()

    await page.getByRole('button', { name: 'Filter by region' }).click()
    const popover = page.getByRole('dialog', { name: 'Filter popover' })
    await expect(popover).toBeVisible()
    await popover.getByRole('group', { name: 'Filter values' }).getByText('EMEA').click()
    await popover.getByRole('button', { name: /apply/i }).click()

    await expect(page.getByText('Fixture dashboard summary for EMEA.')).toBeVisible()

    // The derived reads went out under the token, and nothing was denied.
    const paths = ux.getRequestPaths()
    expect(paths.some((requestPath) => requestPath.includes('/filter-values'))).toBe(true)
    expect(paths.some((requestPath) => requestPath.includes('/data'))).toBe(true)
    expect(ux.getDeniedRequests()).toEqual([])

    if (process.env.ETCHBI_UX_EVIDENCE === '1') {
      mkdirSync(reviewedEvidenceDir, { recursive: true })
      await page.screenshot({
        path: path.join(reviewedEvidenceDir, 'ux-005-anonymous-share-filtered-1440x900.png'),
        fullPage: false,
      })
    }
  })

  test('no forbidden control is reachable by keyboard on a share link', async ({ page, ux }) => {
    // Absence from the accessibility tree is the assertion that matters — an
    // author can hide a control visually and still leave it tabbable.
    await openShareDashboard(page, ux, { role: 'admin', workspace: 'alpha' })

    const reachable: string[] = []
    for (let index = 0; index < 40; index += 1) {
      await page.keyboard.press('Tab')
      const label = await page.evaluate(() => {
        const active = document.activeElement
        if (!active || active === document.body) return null
        // The workspace sidebar is navigation, not report controls.
        if (active.closest('[aria-label="Workspace sidebar"]')) return null
        return (active.getAttribute('aria-label') ?? active.textContent ?? '').trim()
      })
      if (label) reachable.push(label.toLowerCase())
    }

    // Non-vacuous: tabbing really did reach the report's own controls.
    expect(reachable.some((label) => label.includes('filter by region'))).toBe(true)

    for (const forbidden of ['edit', 'refresh', 'share', 'delete', 'open in chat', 'trace']) {
      expect(
        reachable.some((label) => label.includes(forbidden)),
        `"${forbidden}" was keyboard-reachable on a share link: ${reachable.join(' | ')}`,
      ).toBe(false)
    }
  })

  test('@evidence a revoked share link names its terminal state and leads back to datasets', async ({
    page,
    ux,
  }) => {
    // A signed-in member; the server answers a revoked/expired/unknown token
    // (or a non-member) with one non-enumerating 404.
    ux.clearFault()
    ux.setActor({ role: 'member', workspace: 'alpha' })
    await page.goto(dashboardPath('revoked-share-fixture'))

    await expect(
      page.getByRole('heading', { name: 'This shared link is no longer available' }),
    ).toBeVisible()
    await expect(page.getByRole('link', { name: 'Back to Datasets' })).toHaveAttribute(
      'href',
      '/datasets',
    )
    await expect(page.getByText('Could not load dashboard.')).toHaveCount(0)
    await expect(page.getByText('Read-only viewer')).toHaveCount(0)
    await expect(page.getByRole('heading', { name: 'Public fixture dashboard' })).toHaveCount(0)

    if (process.env.ETCHBI_UX_EVIDENCE === '1') {
      mkdirSync(reviewedEvidenceDir, { recursive: true })
      await page.screenshot({
        path: path.join(reviewedEvidenceDir, 'ux-005-revoked-share-link-1440x900.png'),
        fullPage: false,
      })
    }
  })

  test('a signed-in session cannot elevate a share link into editing', async ({ page, ux }) => {
    // The ambient authenticated Workspace is deliberately different from the
    // token's. The token, not the session or legacy path Workspace, owns
    // resolution of the Report; the session only decides who may see it.
    ux.clearFault()
    ux.setActor({ role: 'admin', workspace: 'beta' })
    await page.goto(
      `/datasets/${DATASET_ID}/reports/${DASHBOARD_ID}?share_token=${PUBLIC_SHARE_TOKEN}`,
    )

    await expect(page.getByRole('heading', { name: 'Public fixture dashboard' })).toBeVisible()
    await expect(page.getByText('Read-only viewer')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Edit', exact: true })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Refresh tiles' })).toHaveCount(0)
    await expect(page.getByRole('button', { name: /share/i })).toHaveCount(0)
    // Nothing about the share read was denied.
    expect(ux.getDeniedRequests()).toEqual([])
  })

  test('a share token resolves its owning Workspace globally, binds the dashboard, and never replaces a session', async ({ page, ux }) => {
    ux.setActor({ role: 'member', workspace: 'beta' })
    await page.goto('/datasets')
    await expect(page.getByLabel('Workspace sidebar')).toBeVisible()

    const responses = await page.evaluate(async ({ dashboardId, shareToken, alphaWorkspaceId, betaWorkspaceId }) => {
      const request = async (workspaceId: string, requestedDashboardId: string, token: string) => {
        const response = await fetch(
          `/api/workspaces/${workspaceId}/dashboards/${requestedDashboardId}?share_token=${token}`,
        )
        return { status: response.status, body: await response.json() }
      }

      return Promise.all([
        request(alphaWorkspaceId, dashboardId, shareToken),
        request(betaWorkspaceId, dashboardId, shareToken),
        request(alphaWorkspaceId, 'dashboard-other', shareToken),
        request(alphaWorkspaceId, dashboardId, 'share-other'),
      ])
    }, {
      dashboardId: DASHBOARD_ID,
      shareToken: PUBLIC_SHARE_TOKEN,
      alphaWorkspaceId: UX_WORKSPACES.alpha.id,
      betaWorkspaceId: UX_WORKSPACES.beta.id,
    })

    expect(responses[0]).toMatchObject({
      status: 200,
      body: { id: DASHBOARD_ID, workspace_id: UX_WORKSPACES.alpha.id },
    })
    expect(responses[1]).toMatchObject({
      status: 200,
      body: { id: DASHBOARD_ID, workspace_id: UX_WORKSPACES.alpha.id },
    })
    expect(responses[2]).toMatchObject({ status: 404 })
    expect(responses[3]).toMatchObject({ status: 404 })

    // Signed out, the same valid token is still refused: a share link is not a
    // credential (ADR 0011, amended 2026-10-01).
    ux.setActor({ role: 'anonymous-share-viewer', workspace: 'beta' })
    const signedOut = await page.evaluate(async ({ workspaceId, dashboardId, token }) => {
      const response = await fetch(
        `/api/workspaces/${workspaceId}/dashboards/${dashboardId}?share_token=${token}`,
      )
      return response.status
    }, {
      workspaceId: UX_WORKSPACES.alpha.id,
      dashboardId: DASHBOARD_ID,
      token: PUBLIC_SHARE_TOKEN,
    })
    expect(signedOut).toBe(401)
  })

  test('@evidence login requires a Workspace choice and preserves the protected destination', async ({
    page,
    ux,
  }) => {
    ux.setActor({ role: 'anonymous-share-viewer', workspace: 'alpha' })
    await page.goto(`/datasets/${DATASET_ID}/conversations#semantic`)

    await expect(page.getByRole('main', { name: 'Login page' })).toBeVisible()
    await page.getByLabel('Email').fill('member@ux-remediation.invalid')
    await page.getByLabel('Password').fill('correct-password')
    await page.getByRole('button', { name: 'Sign in' }).click()

    await expect(page.getByRole('heading', { name: 'Choose a workspace' })).toBeVisible()
    await expect(page.getByRole('button', { name: /alpha workspace/i })).toBeVisible()
    await expect(page.getByRole('button', { name: /beta workspace/i })).toBeVisible()

    if (process.env.ETCHBI_UX_EVIDENCE === '1') {
      mkdirSync(reviewedEvidenceDir, { recursive: true })
      await page.screenshot({
        path: path.join(reviewedEvidenceDir, 'ux-004-login-workspace-choice-1440x900.png'),
        fullPage: false,
      })
    }

    ux.clearRequestLog()
    await page.getByRole('button', { name: /beta workspace/i }).click()

    await expect(page).toHaveURL(new RegExp(`/datasets/${DATASET_ID}/conversations#semantic$`))
    await expect(page.getByRole('button', { name: /workspace menu/i })).toContainText(
      'Beta Workspace',
    )
    await expect(
      page.getByRole('button', { name: /active dataset: beta_orders/i }),
    ).toBeVisible()
    expect(
      ux.getRequestPaths().filter((requestPath) =>
        requestPath.includes(`/api/workspaces/${UX_WORKSPACES.alpha.id}/`),
      ),
    ).toEqual([])
  })

  test('@evidence a signed-in matching account accepts an invitation into its Workspace without retaining the token', async ({
    page,
    ux,
  }) => {
    await openWorkspace(page, ux, { role: 'member', workspace: 'alpha' })
    await page.goto(`/accept-invite?token=${MATCHING_INVITATION_TOKEN}`)

    await expect(page.getByRole('heading', { name: 'Accept invitation' })).toBeVisible()
    await expect(page.getByText(/join beta workspace as member with member@ux-remediation\.invalid/i)).toBeVisible()
    await expect(
      page.getByText('You’re signed in as member@ux-remediation.invalid.'),
    ).toBeVisible()
    const acceptButton = page.getByRole('button', { name: 'Join Beta Workspace' })
    await expect(acceptButton).toBeVisible()

    if (process.env.ETCHBI_UX_EVIDENCE === '1') {
      mkdirSync(reviewedEvidenceDir, { recursive: true })
      await page.screenshot({
        path: path.join(reviewedEvidenceDir, 'ux-004-signed-in-invitation-1440x900.png'),
        fullPage: false,
      })
    }

    ux.clearRequestLog()
    await acceptButton.click()

    await expect(page).toHaveURL(/\/datasets$/)
    await expect(page.getByRole('button', { name: /workspace menu/i })).toContainText(
      'Beta Workspace',
    )
    await expect(page.getByTestId('dataset-card').filter({ hasText: 'beta_orders' })).toBeVisible()
    expect(ux.getRequestPaths()).toContain('POST /api/auth/invitations/accept-authenticated')
    expect(
      ux.getRequestPaths().filter((requestPath) =>
        requestPath.includes(`/api/workspaces/${UX_WORKSPACES.alpha.id}/`),
      ),
    ).toEqual([])

    await page.goBack()
    await expect(page).not.toHaveURL(/accept-invite|token=/)
  })

  test('@evidence invitation acceptance recovers when the successful response body is unreadable', async ({
    page,
    ux,
  }) => {
    await openWorkspace(page, ux, { role: 'member', workspace: 'alpha' })
    await page.goto(`/accept-invite?token=${MATCHING_INVITATION_TOKEN}`)

    ux.setFault({
      kind: 'unreadable-success',
      path: '/invitations/accept-authenticated',
      times: 1,
    })
    ux.clearRequestLog()
    await page.getByRole('button', { name: 'Join Beta Workspace' }).click()

    await expect(page).toHaveURL(/\/datasets$/)
    await expect(page.getByRole('button', { name: /workspace menu/i })).toContainText(
      'Beta Workspace',
    )
    await expect(page.getByTestId('dataset-card').filter({ hasText: 'beta_orders' })).toBeVisible()
    await expect(page.getByTestId('dataset-card').filter({ hasText: 'alpha_orders' })).toHaveCount(0)
    await expect(page.getByRole('alert')).toHaveCount(0)
    const requestPaths = ux.getRequestPaths()
    const acceptRequest = 'POST /api/auth/invitations/accept-authenticated'
    expect(requestPaths.filter((requestPath) => requestPath === acceptRequest)).toHaveLength(1)
    // A routine session check can land before the click; what matters is that the
    // session is re-read after the invitation is accepted.
    expect(requestPaths.lastIndexOf('GET /api/auth/session')).toBeGreaterThan(
      requestPaths.indexOf(acceptRequest),
    )
    expect(
      requestPaths.filter((requestPath) =>
        requestPath.includes(`/api/workspaces/${UX_WORKSPACES.alpha.id}/`),
      ),
    ).toEqual([])

    await page.goBack()
    await expect(page).not.toHaveURL(/accept-invite|token=/)
  })

  test('@evidence a signed-out new account accepts an invitation and enters only the invited Workspace', async ({
    page,
    ux,
  }) => {
    ux.setActor({ role: 'anonymous-share-viewer', workspace: 'alpha' })
    await page.goto(`/accept-invite?token=${NEW_ACCOUNT_INVITATION_TOKEN}`)

    await expect(page.getByText(
      'Join Beta Workspace as member with new-user@ux-remediation.invalid.',
    )).toBeVisible()
    await expect(page.getByLabel('Invitation email')).toHaveValue(
      'new-user@ux-remediation.invalid',
    )
    await expect(page.getByText(/invitation expires .*2099/i)).toBeVisible()

    if (process.env.ETCHBI_UX_EVIDENCE === '1') {
      mkdirSync(reviewedEvidenceDir, { recursive: true })
      await page.screenshot({
        path: path.join(
          reviewedEvidenceDir,
          'ux-004-signed-out-new-account-invitation-1440x900.png',
        ),
        fullPage: false,
      })
    }

    await page.getByLabel('Display name').fill('New Invitee')
    await page.getByLabel('Password').fill('correct-password')

    ux.clearRequestLog()
    await page.getByRole('button', { name: 'Create account and join workspace' }).click()

    await expect(page).toHaveURL(/\/datasets$/)
    await expect(page.getByRole('button', { name: /workspace menu/i })).toContainText(
      'Beta Workspace',
    )
    await expect(page.getByTestId('dataset-card').filter({ hasText: 'beta_orders' })).toBeVisible()
    expect(ux.getRequestPaths()).toContain('POST /api/auth/invitations/accept')
    expect(
      ux.getRequestPaths().filter((requestPath) =>
        requestPath.includes(`/api/workspaces/${UX_WORKSPACES.alpha.id}/`),
      ),
    ).toEqual([])

    await page.goBack()
    await expect(page).not.toHaveURL(/accept-invite|token=/)
  })

  test('a signed-out existing account signs in through the invitation and activates its Workspace', async ({
    page,
    ux,
  }) => {
    ux.setActor({ role: 'anonymous-share-viewer', workspace: 'alpha' })
    await page.goto('/login')
    await page.goto(`/accept-invite?token=${MISMATCHED_INVITATION_TOKEN}`)

    await expect(page.getByLabel('Invitation email')).toHaveValue(
      'invitee@ux-remediation.invalid',
    )
    await expect(page.getByLabel('Display name')).toHaveCount(0)
    await page.getByLabel('Password').fill('correct-password')

    ux.clearRequestLog()
    await page.getByRole('button', { name: 'Sign in and join workspace' }).click()

    await expect(page).toHaveURL(/\/datasets$/)
    await expect(page.getByRole('button', { name: /workspace menu/i })).toContainText(
      'Beta Workspace',
    )
    await expect(page.getByTestId('dataset-card').filter({ hasText: 'beta_orders' })).toBeVisible()
    expect(ux.getRequestPaths()).toContain('POST /api/auth/invitations/accept')
    expect(
      ux.getRequestPaths().filter((requestPath) =>
        requestPath.includes(`/api/workspaces/${UX_WORKSPACES.alpha.id}/`),
      ),
    ).toEqual([])
    await expect(
      page.evaluate(() => fetch('/api/auth/session').then((response) => response.json())),
    ).resolves.toMatchObject({
      user_email: 'invitee@ux-remediation.invalid',
      workspace_id: UX_WORKSPACES.beta.id,
    })

    await page.goBack()
    await expect(page).not.toHaveURL(/accept-invite|token=/)
  })

  test('a signed-in mismatched account cannot consume the invitation and can sign out to recover', async ({
    page,
    ux,
  }) => {
    await openWorkspace(page, ux, { role: 'member', workspace: 'alpha' })
    ux.clearRequestLog()
    await page.goto(`/accept-invite?token=${MISMATCHED_INVITATION_TOKEN}`)

    await expect(page.getByRole('alert')).toHaveText(
      'You’re signed in as member@ux-remediation.invalid, but this invitation is for invitee@ux-remediation.invalid.',
    )
    await expect(page.getByRole('button', { name: /join beta workspace/i })).toHaveCount(0)
    expect(ux.getRequestPaths()).not.toContain(
      'POST /api/auth/invitations/accept-authenticated',
    )

    const logoutResponse = page.waitForResponse(
      (response) =>
        response.url().endsWith('/api/auth/logout')
        && response.request().method() === 'POST',
    )
    await page.getByRole('button', { name: 'Sign out and use invited account' }).click()
    expect((await logoutResponse).status()).toBe(204)
    expect(ux.getRequestPaths()).toContain('POST /api/auth/logout')
    await expect(page.getByLabel('Invitation email')).toHaveValue(
      'invitee@ux-remediation.invalid',
    )
    await expect(page).toHaveURL(
      new RegExp(`/accept-invite\\?token=${MISMATCHED_INVITATION_TOKEN}$`),
    )
    await expect(
      page.evaluate(() => fetch('/api/auth/session').then((response) => response.status)),
    ).resolves.toBe(401)
  })

  test('an already-member invitation switches to the named Workspace instead of dead-ending', async ({
    page,
    ux,
  }) => {
    await openWorkspace(page, ux, { role: 'member', workspace: 'alpha' })
    await page.goto(`/accept-invite?token=${ALREADY_MEMBER_INVITATION_TOKEN}`)

    await page.getByRole('button', { name: 'Join Beta Workspace' }).click()
    await expect(page.getByText(
      'You’re already a member of Beta Workspace. There is nothing left to accept.',
    )).toBeVisible()

    ux.clearRequestLog()
    await page.getByRole('button', { name: 'Switch to Beta Workspace' }).click()

    await expect(page).toHaveURL(/\/datasets$/)
    await expect(page.getByRole('button', { name: /workspace menu/i })).toContainText(
      'Beta Workspace',
    )
    await expect(page.getByTestId('dataset-card').filter({ hasText: 'beta_orders' })).toBeVisible()
    expect(ux.getRequestPaths()).toContain('POST /api/auth/switch-workspace')
    expect(
      ux.getRequestPaths().filter((requestPath) =>
        requestPath.includes(`/api/workspaces/${UX_WORKSPACES.alpha.id}/`),
      ),
    ).toEqual([])
  })

  test('@evidence terminal invitation links use stable copy and leave through a token-free recovery route', async ({
    page,
    ux,
  }) => {
    ux.setActor({ role: 'anonymous-share-viewer', workspace: 'alpha' })
    await page.goto('/login')
    const terminalStates = [
      [EXPIRED_INVITATION_TOKEN, 'This invitation has expired.'],
      [REVOKED_INVITATION_TOKEN, 'This invitation has been revoked.'],
      [ACCEPTED_INVITATION_TOKEN, 'This invitation has already been accepted.'],
      ['invite-invalid-fixture', 'This invitation link is not valid.'],
    ] as const

    for (const [token, message] of terminalStates) {
      await page.goto(`/accept-invite?token=${token}`)

      await expect(page.getByRole('alert')).toHaveText(message)
      await expect(page.getByText('Ask a Workspace admin for a new invitation.')).toBeVisible()

      if (
        token === EXPIRED_INVITATION_TOKEN
        && process.env.ETCHBI_UX_EVIDENCE === '1'
      ) {
        mkdirSync(reviewedEvidenceDir, { recursive: true })
        await page.screenshot({
          path: path.join(reviewedEvidenceDir, 'ux-004-terminal-invitation-1440x900.png'),
          fullPage: false,
        })
      }

      await page.getByRole('button', { name: 'Go to sign in' }).click()
      await expect(page).toHaveURL('/login')
      await expect(page).not.toHaveURL(/accept-invite|token=/)
      await page.goBack()
      await expect(page).toHaveURL('/login')
      await expect(page).not.toHaveURL(/accept-invite|token=/)
    }
  })

  // UX-004: the account-area Workspace switcher, driven through the real
  // Sidebar footer rather than a handcrafted deep link — this is exactly the
  // app-shell routing surface the hermetic browser gate exists to catch a
  // regression in.
  test('@evidence switching Workspace from the account menu updates identity and the kept destination, with no stale requests', async ({
    page,
    ux,
  }) => {
    await openWorkspace(page, ux, { role: 'admin', workspace: 'alpha' })
    const menuButton = page.getByRole('button', { name: /workspace menu/i })
    await expect(menuButton).toContainText('Alpha Workspace')

    await menuButton.click()
    const betaItem = page.getByRole('menuitem', { name: /beta workspace/i })
    await expect(betaItem).toBeVisible()
    ux.clearRequestLog()
    await betaItem.click()

    // /datasets carries no Workspace-scoped entity id, so it is kept as the
    // destination — the dataset list underneath it remounts against the NEW
    // Workspace rather than staying on Alpha's stale card.
    await expect(page).toHaveURL(/\/datasets$/)
    await expect(menuButton).toContainText('Beta Workspace')
    await expect(menuButton).toBeFocused()
    await expect(page.getByTestId('dataset-card').filter({ hasText: 'beta_orders' })).toBeVisible()
    await expect(page.getByTestId('dataset-card').filter({ hasText: 'alpha_orders' })).toHaveCount(0)
    expect(
      ux.getRequestPaths().filter((path) => path.includes(`/api/workspaces/${UX_WORKSPACES.alpha.id}/`)),
    ).toEqual([])

    if (process.env.ETCHBI_UX_EVIDENCE === '1') {
      mkdirSync(reviewedEvidenceDir, { recursive: true })
      await page.screenshot({
        path: path.join(reviewedEvidenceDir, 'ux-004-workspace-switched-1440x900.png'),
        fullPage: false,
      })
    }

    // Round-trip back — names never show stale cross-Workspace data either
    // direction.
    await menuButton.click()
    const alphaItem = page.getByRole('menuitem', { name: /alpha workspace/i })
    await expect(alphaItem).toBeVisible()
    ux.clearRequestLog()
    await alphaItem.click()
    await expect(menuButton).toContainText('Alpha Workspace')
    await expect(menuButton).toBeFocused()
    await expect(page.getByTestId('dataset-card').filter({ hasText: 'alpha_orders' })).toBeVisible()
    expect(
      ux.getRequestPaths().filter((path) => path.includes(`/api/workspaces/${UX_WORKSPACES.beta.id}/`)),
    ).toEqual([])
  })

  test('@evidence a Workspace switch recovers when the successful response body is unreadable', async ({
    page,
    ux,
  }) => {
    await openWorkspace(page, ux, { role: 'admin', workspace: 'alpha' })
    const menuButton = page.getByRole('button', { name: /workspace menu/i })

    await menuButton.click()
    ux.setFault({
      kind: 'unreadable-success',
      path: '/switch-workspace',
      times: 1,
    })
    ux.clearRequestLog()
    await page.getByRole('menuitem', { name: /beta workspace/i }).click()

    await expect(page).toHaveURL(/\/datasets$/)
    await expect(menuButton).toContainText('Beta Workspace')
    await expect(page.getByTestId('dataset-card').filter({ hasText: 'beta_orders' })).toBeVisible()
    await expect(page.getByTestId('dataset-card').filter({ hasText: 'alpha_orders' })).toHaveCount(0)
    await expect(page.getByRole('alert')).toHaveCount(0)
    const requestPaths = ux.getRequestPaths()
    const switchRequest = 'POST /api/auth/switch-workspace'
    expect(requestPaths.filter((requestPath) => requestPath === switchRequest)).toHaveLength(1)
    expect(requestPaths.indexOf('GET /api/auth/session')).toBeGreaterThan(
      requestPaths.indexOf(switchRequest),
    )
    expect(
      requestPaths.filter((requestPath) =>
        requestPath.includes(`/api/workspaces/${UX_WORKSPACES.alpha.id}/`),
      ),
    ).toEqual([])
  })

  test('@evidence switching Workspace during Chat streaming aborts the old stream before target content renders', async ({
    page,
    ux,
  }) => {
    await openDataset(page, ux, { role: 'admin', workspace: 'alpha' })
    let signalStreamStarted: () => void = () => {}
    const streamStarted = new Promise<void>((resolve) => {
      signalStreamStarted = resolve
    })
    await page.route(
      new RegExp(
        `/api/workspaces/${UX_WORKSPACES.alpha.id}/conversations/[^/]+/messages$`,
      ),
      async () => {
        signalStreamStarted()
        await new Promise<void>(() => {})
      },
      { times: 1 },
    )

    let signalTargetValidationStarted: () => void = () => {}
    const targetValidationStarted = new Promise<void>((resolve) => {
      signalTargetValidationStarted = resolve
    })
    let releaseTargetValidation: () => void = () => {}
    const targetValidationRelease = new Promise<void>((resolve) => {
      releaseTargetValidation = resolve
    })
    await page.route(
      new RegExp(
        `/api/workspaces/${UX_WORKSPACES.beta.id}/datasets/${DATASET_ID}$`,
      ),
      async (route) => {
        signalTargetValidationStarted()
        await targetValidationRelease
        await route.fallback()
      },
      { times: 1 },
    )
    ux.clearRequestLog()

    const streamAborted = page.waitForEvent(
      'requestfailed',
      (request) =>
        request.method() === 'POST'
        && request.url().includes(`/api/workspaces/${UX_WORKSPACES.alpha.id}/`)
        && request.url().endsWith('/messages'),
    )
    await page.getByRole('textbox', { name: 'Ask a question' }).fill('Keep this in Alpha')
    await page.getByRole('button', { name: 'Send' }).click()
    await streamStarted
    await expect(page.getByRole('button', { name: 'Send' })).toBeDisabled()
    // Scoped to the transcript: the redesigned sidebar titles a conversation
    // from its first message, so this text now legitimately appears twice on
    // the page. What this test is about is the *thread* content surviving —
    // and later disappearing — across the Workspace switch.
    const sentMessage = page
      .getByTestId('chat-thread')
      .getByText('Keep this in Alpha')
    await expect(sentMessage).toBeVisible()

    const menuButton = page.getByRole('button', { name: /workspace menu/i })
    await menuButton.click()
    await page.getByRole('menuitem', { name: /beta workspace/i }).click()

    await targetValidationStarted
    const failedRequest = await streamAborted
    expect(failedRequest.failure()?.errorText).toContain('ERR_ABORTED')
    await expect(menuButton).toContainText('Alpha Workspace')
    await expect(sentMessage).toBeVisible()
    await expect(page.getByRole('alert')).toHaveCount(0)

    releaseTargetValidation()
    await expect(menuButton).toContainText('Beta Workspace')
    // The thread id is Workspace-scoped. After switch, land on this Dataset's
    // conversations collection in the target Workspace, not the foreign id.
    await expect(page).toHaveURL(new RegExp(`/datasets/${DATASET_ID}/conversations$`))
    await expect(
      page.getByRole('button', { name: /active dataset: beta_orders/i }),
    ).toBeVisible()
    await expect(sentMessage).toHaveCount(0)

    const requestPaths = ux.getRequestPaths()
    const switchIndex = requestPaths.indexOf('POST /api/auth/switch-workspace')
    expect(switchIndex).toBeGreaterThan(-1)
    expect(
      requestPaths.slice(switchIndex + 1).filter((requestPath) =>
        requestPath.includes(`/api/workspaces/${UX_WORKSPACES.alpha.id}/`),
      ),
    ).toEqual([])
  })

  test('@evidence cancelling a Workspace switch keeps unsaved Dashboard edits in place', async ({
    page,
    ux,
  }) => {
    await openDashboard(page, ux, { role: 'admin', workspace: 'alpha' })
    await page.getByRole('button', { name: 'Edit', exact: true }).click()
    const titleInput = page.getByTestId('dashboard-title-input')
    await titleInput.fill('Draft Alpha dashboard')
    await expect(page.getByText('Unsaved changes')).toBeVisible()

    ux.clearRequestLog()
    const menuButton = page.getByRole('button', { name: /workspace menu/i })
    await menuButton.click()
    await page.getByRole('menuitem', { name: /beta workspace/i }).click()

    await expect(
      page.getByRole('heading', { name: 'Discard unsaved report changes?' }),
    ).toBeVisible()
    await expect(
      page.getByText(
        /unsaved title, filter, and layout changes.*switch to beta workspace/i,
      ),
    ).toBeVisible()

    const keepEditingButton = page.getByRole('button', { name: 'Keep editing' })
    const discardButton = page.getByRole('button', { name: 'Discard and switch' })
    const closeButton = page.getByRole('button', { name: 'Close' })
    await expect(keepEditingButton).toBeFocused()
    await page.keyboard.press('Tab')
    await expect(discardButton).toBeFocused()
    await page.keyboard.press('Tab')
    await expect(closeButton).toBeFocused()
    await page.keyboard.press('Tab')
    await expect(keepEditingButton).toBeFocused()

    if (process.env.ETCHBI_UX_EVIDENCE === '1') {
      mkdirSync(reviewedEvidenceDir, { recursive: true })
      await page.screenshot({
        path: path.join(
          reviewedEvidenceDir,
          'ux-004-dashboard-dirty-workspace-switch-1440x900.png',
        ),
        fullPage: false,
      })
    }

    await keepEditingButton.click()

    await expect(menuButton).toContainText('Alpha Workspace')
    await expect(menuButton).toBeFocused()
    await expect(page).toHaveURL(new RegExp(`/datasets/${DATASET_ID}/reports/${DASHBOARD_ID}$`))
    await expect(titleInput).toHaveValue('Draft Alpha dashboard')
    await expect(page.getByText('Unsaved changes')).toBeVisible()
    expect(ux.getRequestPaths()).not.toContain('POST /api/auth/switch-workspace')
  })

  test('@evidence the dirty Workspace confirmation reflows at 200% and honors reduced motion', async ({
    page,
    ux,
  }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await openDashboard(page, ux, { role: 'admin', workspace: 'alpha' })
    await page.getByRole('button', { name: 'Edit', exact: true }).click()
    await page.getByTestId('dashboard-title-input').fill('Draft Alpha dashboard')

    await page.getByRole('button', { name: /workspace menu/i }).click()
    await page.getByRole('menuitem', { name: /beta workspace/i }).click()
    await page.setViewportSize({ width: 720, height: 450 })

    const dialog = page.getByRole('dialog', {
      name: 'Discard unsaved report changes?',
    })
    await expect(dialog).toBeVisible()
    await expect(dialog).toHaveCSS('animation-name', 'none')
    await assertNoPageOverflow(page)

    const dialogBox = await dialog.boundingBox()
    expect(dialogBox).not.toBeNull()
    expect(dialogBox!.x).toBeGreaterThanOrEqual(0)
    expect(dialogBox!.y).toBeGreaterThanOrEqual(0)
    expect(dialogBox!.x + dialogBox!.width).toBeLessThanOrEqual(720)
    expect(dialogBox!.y + dialogBox!.height).toBeLessThanOrEqual(450)

    if (process.env.ETCHBI_UX_EVIDENCE === '1') {
      mkdirSync(reviewedEvidenceDir, { recursive: true })
      await page.screenshot({
        path: path.join(
          reviewedEvidenceDir,
          'ux-004-dashboard-dirty-workspace-switch-200-percent.png',
        ),
        fullPage: false,
      })
    }
  })

  test('@evidence discarding unsaved Dashboard edits switches into a clean target Workspace', async ({
    page,
    ux,
  }) => {
    await openDashboard(page, ux, { role: 'admin', workspace: 'alpha' })
    await page.getByRole('button', { name: 'Edit', exact: true }).click()
    await page.getByTestId('dashboard-title-input').fill('Draft Alpha dashboard')
    await expect(page.getByText('Unsaved changes')).toBeVisible()

    ux.clearRequestLog()
    const menuButton = page.getByRole('button', { name: /workspace menu/i })
    await menuButton.click()
    await page.getByRole('menuitem', { name: /beta workspace/i }).click()
    await page.getByRole('button', { name: 'Discard and switch' }).click()

    await expect(menuButton).toContainText('Beta Workspace')
    await expect(page).toHaveURL(new RegExp(`/datasets/${DATASET_ID}/reports/${DASHBOARD_ID}$`))
    await expect(page.getByRole('heading', { name: 'Fixture dashboard' })).toBeVisible()
    await expect(page.getByText('Draft Alpha dashboard')).toHaveCount(0)
    await expect(page.getByText('Unsaved changes')).toHaveCount(0)
    await expect(menuButton).toBeFocused()

    const requestPaths = ux.getRequestPaths()
    expect(
      requestPaths.filter((requestPath) =>
        requestPath === 'POST /api/auth/switch-workspace',
      ),
    ).toHaveLength(1)
    const switchIndex = requestPaths.indexOf('POST /api/auth/switch-workspace')
    expect(
      requestPaths.slice(switchIndex + 1).filter((requestPath) =>
        requestPath.includes(`/api/workspaces/${UX_WORKSPACES.alpha.id}/`),
      ),
    ).toEqual([])
  })

  test('a successful dirty switch focuses the target menu after falling back to Datasets', async ({
    page,
    ux,
  }) => {
    await openDashboard(page, ux, { role: 'admin', workspace: 'alpha' })
    await page.getByRole('button', { name: 'Edit', exact: true }).click()
    await page.getByTestId('dashboard-title-input').fill('Draft Alpha dashboard')
    ux.setFault({ kind: 'not-found', path: '/dashboards/dashboard-fixture', times: 1 })

    const menuButton = page.getByRole('button', { name: /workspace menu/i })
    await menuButton.click()
    await page.getByRole('menuitem', { name: /beta workspace/i }).click()
    await page.getByRole('button', { name: 'Discard and switch' }).click()

    await expect(page).toHaveURL(/\/datasets$/)
    await expect(menuButton).toContainText('Beta Workspace')
    await expect(page.getByTestId('dataset-card').filter({ hasText: 'beta_orders' })).toBeVisible()
    await expect(menuButton).toBeFocused()

    // A single destination check may look up the old Report. The failed
    // check must never cause its page and related lists to mount in Beta.
    const target = `/api/workspaces/${UX_WORKSPACES.beta.id}`
    expect(
      ux.getRequestPaths().filter((path) =>
        path.includes(`${target}/datasets/${DATASET_ID}`) ||
        path.includes(`${target}/dashboards/${DASHBOARD_ID}`),
      ),
    ).toEqual([`GET ${target}/dashboards/${DASHBOARD_ID}`])
  })

  test('a rejected guarded Workspace switch preserves the unsaved Dashboard draft', async ({
    page,
    ux,
  }) => {
    await openDashboard(page, ux, { role: 'admin', workspace: 'alpha' })
    await page.getByRole('button', { name: 'Edit', exact: true }).click()
    const titleInput = page.getByTestId('dashboard-title-input')
    await titleInput.fill('Draft Alpha dashboard')

    ux.setFault({ kind: 'forbidden', path: '/switch-workspace', times: 1 })
    const menuButton = page.getByRole('button', { name: /workspace menu/i })
    await menuButton.click()
    await page.getByRole('menuitem', { name: /beta workspace/i }).click()
    await page.getByRole('button', { name: 'Discard and switch' }).click()

    await expect(page.getByRole('alert')).toBeVisible()
    await expect(
      page.getByRole('heading', { name: 'Discard unsaved report changes?' }),
    ).toHaveCount(0)
    await expect(menuButton).toContainText('Alpha Workspace')
    await expect(titleInput).toHaveValue('Draft Alpha dashboard')
    await expect(page.getByText('Unsaved changes')).toBeVisible()
  })

  test('@evidence a rejected Workspace switch leaves the shell exactly in place with a visible message', async ({
    page,
    ux,
  }) => {
    await openWorkspace(page, ux, { role: 'admin', workspace: 'alpha' })
    const menuButton = page.getByRole('button', { name: /workspace menu/i })

    ux.setFault({ kind: 'forbidden', path: '/switch-workspace', times: 1 })
    await menuButton.click()
    await page.getByRole('menuitem', { name: /beta workspace/i }).click()

    // Not a sign-out, not a blank shell: the caller's own Workspace and
    // page are untouched, with a visible recovery message.
    await expect(page.getByRole('alert')).toBeVisible()
    await expect(menuButton).toContainText('Alpha Workspace')
    await expect(page).toHaveURL(/\/datasets$/)
    await expect(page.getByTestId('dataset-card').filter({ hasText: 'alpha_orders' })).toBeVisible()

    if (process.env.ETCHBI_UX_EVIDENCE === '1') {
      mkdirSync(reviewedEvidenceDir, { recursive: true })
      await page.screenshot({
        path: path.join(reviewedEvidenceDir, 'ux-004-workspace-switch-rejected-1440x900.png'),
        fullPage: false,
      })
    }
  })

  test('fault injector makes network failures deterministic', async ({ page, ux }) => {
    await openWorkspace(page, ux, { role: 'admin', workspace: 'alpha' })

    const httpFaults: ReadonlyArray<[FaultName, number]> = [
      ['unauthorized', 401],
      ['forbidden', 403],
      ['not-found', 404],
      ['conflict', 409],
      ['rate-limited', 429],
      ['server-error', 500],
    ]

    for (const [kind, expectedStatus] of httpFaults) {
      ux.setFault({ kind, path: '/datasets' })
      await expect(page.evaluate(() => fetch('/api/workspaces/ws-alpha/datasets').then((r) => r.status)))
        .resolves.toBe(expectedStatus)
      ux.clearFault()
    }

    ux.setFault({ kind: 'slow', path: '/datasets', delayMs: 120 })
    const elapsed = await page.evaluate(async () => {
      const started = performance.now()
      await fetch('/api/workspaces/ws-alpha/datasets')
      return performance.now() - started
    })
    expect(elapsed).toBeGreaterThanOrEqual(100)
    ux.clearFault()

    for (const kind of ['offline', 'interrupted-sse'] as const) {
      ux.setFault({ kind, path: kind === 'offline' ? '/datasets' : '/messages' })
      await expect(
        page.evaluate((requestPath) => fetch(requestPath).then(() => 'fulfilled', () => 'rejected'),
          kind === 'offline'
            ? '/api/workspaces/ws-alpha/datasets'
            : '/api/workspaces/ws-alpha/conversations/conversation-alpha/messages',
        ),
      ).resolves.toBe('rejected')
      ux.clearFault()
    }
  })
})
