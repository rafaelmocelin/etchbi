import { mkdirSync } from 'node:fs'
import path from 'node:path'

import { expect, test as setup } from '@playwright/test'

import { MISSING_CREDENTIALS_MESSAGE, STORAGE_STATE, gateCredentials } from './gateEnv'

/**
 * BROWSER GATE — authentication (ADR 0008).
 *
 * EtchBI is invitation-only and every product surface is behind a session
 * cookie. Before this file existed the browser gate had **no sign-in step at
 * all**: it only ever "worked" because a developer's machine had the
 * `VITE_BOOTSTRAP_USER_ID` / `VITE_BOOTSTRAP_WORKSPACE_ID` escape hatch set in
 * a gitignored `frontend/.env.local`, which makes the app answer as a
 * full-capability admin with no login. With the hatch closed — and in CI,
 * where that file has never existed — every spec's first navigation rendered
 * the login page, and all nine specs died waiting out the same 30s
 * `expect` timeout on their first assertion (32.4s, 32.4s, 32.4s, …).
 *
 * So the gate signs in the way a user does: it fills the real login form and
 * saves the resulting session as Playwright `storageState`, which every spec
 * then starts from. Deliberately NOT an `authFetch`/API shortcut — the login
 * journey is part of what the gate is for, and a cookie minted by curl would
 * not prove the app can authenticate.
 *
 * If the credentials are absent, this fails **once**, loudly, naming the two
 * variables. Nine identical mystery timeouts is the failure mode this replaces.
 */
setup('sign in to the workspace under test', async ({ page }) => {
  const credentials = gateCredentials()
  expect(credentials, MISSING_CREDENTIALS_MESSAGE).not.toBeNull()

  await page.goto('/login')

  await page.getByLabel('Email').fill(credentials!.email)
  await page.getByLabel('Password').fill(credentials!.password)
  await page.getByRole('button', { name: 'Sign in' }).click()

  // The app shell only mounts once `/api/auth/session` resolves, so waiting on
  // it (rather than on a URL) is what actually proves the session took. A bad
  // password leaves the login form up with an inline error; assert against the
  // shell so that case fails here with the form's own message in the trace.
  await expect(
    page.getByRole('complementary', { name: 'Workspace sidebar' }),
    'Sign-in did not produce an authenticated app shell — check ETCHBI_E2E_EMAIL / ETCHBI_E2E_PASSWORD and that the account is a member of a workspace.',
  ).toBeVisible({ timeout: 30_000 })
  await expect(page.getByRole('heading', { name: 'Sign in' })).toHaveCount(0)

  // The gate drives /admin/jobs, so a member/viewer account would sail through
  // sign-in and then fail one spec for a reason that looks nothing like
  // "wrong account". The sidebar's Admin group is hidden for every role that
  // holds neither MANAGE_WORKSPACE nor MANAGE_DATASETS (Sidebar.tsx), so its
  // presence is the cheapest honest check that this account can do the job.
  await expect(
    page.getByRole('button', { name: 'Admin' }),
    'ETCHBI_E2E_EMAIL is signed in but is not a workspace admin — the gate drives /admin/jobs.',
  ).toBeVisible()

  mkdirSync(path.dirname(STORAGE_STATE), { recursive: true })
  await page.context().storageState({ path: STORAGE_STATE })
})
