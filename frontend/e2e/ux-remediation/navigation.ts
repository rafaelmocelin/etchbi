import { expect, type Page } from '@playwright/test'

import {
  DASHBOARD_ID,
  DATASET_ID,
  PUBLIC_SHARE_TOKEN,
  type Actor,
  type FaultName,
  type Role,
  type UxRemediationApi,
} from './mock-api'

export type { FaultName }

/**
 * An actor that has a session — i.e. anything but the token-only anonymous
 * share viewer, which cannot reach an authenticated route at all.
 *
 * Written as an intersection rather than `Exclude<Actor, { role: '…' }>`,
 * which reads like it narrows but does NOT: `Actor` is a single interface, not
 * a union, so the conditional never distributes and `Exclude` hands `Actor`
 * straight back. The intersection narrows the `role` property itself, which is
 * where the union actually lives, so passing an anonymous actor is a compile
 * error.
 */
type SignedInActor = Actor & { role: Exclude<Role, 'anonymous-share-viewer'> }

/** Set the disposable session before visiting a route. */
export async function openWorkspace(
  page: Page,
  ux: UxRemediationApi,
  actor: Actor,
): Promise<void> {
  ux.clearFault()
  ux.setActor(actor)
  await page.goto('/datasets')
  await expect(page.getByRole('main', { name: 'Datasets page' })).toBeVisible()
  await expect(
    page.getByTestId('dataset-card').filter({ hasText: `${actor.workspace}_orders` }),
  ).toBeVisible()
}

export function dashboardPath(shareToken?: string): string {
  const search = shareToken ? `?share_token=${encodeURIComponent(shareToken)}` : ''
  return `/datasets/${DATASET_ID}/reports/${DASHBOARD_ID}${search}`
}

export async function openDashboard(
  page: Page,
  ux: UxRemediationApi,
  actor: SignedInActor,
): Promise<void> {
  ux.clearFault()
  ux.setActor(actor)
  await page.goto(dashboardPath())
  await expect(page.getByRole('heading', { name: 'Fixture dashboard' })).toBeVisible()
}

/**
 * A share link opens only for a signed-in member (ADR 0011, amended
 * 2026-10-01): the token resolves the Report, the session decides who may see it.
 */
export async function openShareDashboard(
  page: Page,
  ux: UxRemediationApi,
  actor: SignedInActor,
): Promise<void> {
  ux.clearFault()
  ux.setActor(actor)
  await page.goto(dashboardPath(PUBLIC_SHARE_TOKEN))
  await expect(page.getByRole('heading', { name: 'Public fixture dashboard' })).toBeVisible()
}

/**
 * UX-007: open the operations Jobs page as an operator. Nothing here builds a
 * subject destination — the point of the journeys that use this is to click
 * whatever the page itself rendered.
 */
export async function openJobs(
  page: Page,
  ux: UxRemediationApi,
  actor: SignedInActor,
): Promise<void> {
  ux.clearFault()
  ux.setActor(actor)
  await page.goto('/admin/jobs')
  await expect(page.getByRole('main', { name: 'Jobs page' })).toBeVisible()
}

/** The Jobs page's own region, so a match can never come from shell chrome. */
export function jobsMain(page: Page) {
  return page.getByRole('main', { name: 'Jobs page' })
}

/**
 * Open the command palette through its REAL global shortcut
 * (`AppShell.tsx`: `(metaKey || ctrlKey) && key === 'k'`), never by calling
 * into component state.
 */
export async function openCommandPalette(page: Page): Promise<void> {
  await page.keyboard.press('ControlOrMeta+k')
  await expect(page.getByRole('dialog', { name: 'Search and actions' })).toBeVisible()
}

/**
 * Type a palette query and wait for the result listbox to settle at the
 * expected size. The palette reloads its Workspace items on every open, so a
 * bare `fill` can otherwise be read while the list is still empty.
 */
export async function searchCommandPalette(
  page: Page,
  query: string,
  expectedResultCount: number,
): Promise<void> {
  const input = page.getByRole('combobox', { name: 'Search commands' })
  const results = page.getByRole('listbox', { name: 'Command results' })
  await input.fill(query)
  await expect(results).toHaveAttribute('aria-busy', 'false')
  await expect(input).toHaveValue(query)
  await expect(results.getByRole('option')).toHaveCount(expectedResultCount)
}

/** The palette option the keyboard cursor is currently on. */
export function selectedPaletteOption(page: Page) {
  return page
    .getByRole('listbox', { name: 'Command results' })
    .getByRole('option', { selected: true })
}

/** Navigate through the real dataset-card link, never a handcrafted deep link. */
export async function openDataset(
  page: Page,
  ux: UxRemediationApi,
  actor: Actor,
): Promise<void> {
  await openWorkspace(page, ux, actor)
  await activateDatasetCard(page)
}

/** Activate the rendered dataset card instead of constructing its destination. */
export async function activateDatasetCard(page: Page): Promise<void> {
  const card = page.getByTestId('dataset-card')
  // Keyboard activation remains a real native-link journey at compact widths,
  // where the adjacent row actions may visually overlap the card.
  await card.focus()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(new RegExp(`/datasets/${DATASET_ID}/conversations$`))
}

export async function assertNoPageOverflow(page: Page): Promise<void> {
  const dimensions = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    viewportWidth: window.innerWidth,
  }))
  expect(dimensions.scrollWidth).toBeLessThanOrEqual(dimensions.viewportWidth)
}
