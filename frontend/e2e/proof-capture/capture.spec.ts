import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import path from 'node:path'

import { expect, test, type Browser, type Page } from '@playwright/test'

/**
 * Proof-set capture (AV-1). One test per proof item: EtchBI's answer as the
 * app renders it, and the direct model's answer page, each saved as a PNG for
 * the blind review. A failure on one side is recorded in `capture.json` and the
 * run moves on; the review shows every item, failures included.
 *
 * The direct model's page holds model-written HTML. It is opened in its own
 * browser context with no session, and its Content Security Policy (set by
 * `backend/evaluation/proof/sol_page.py`) allows inline code and cdnjs only.
 */

interface ManifestItem {
  id: string
  kind: 'question' | 'report'
  etchbi: { path: string | null; error: string | null }
  sol: { page: string | null; blocks?: string | null; error: string | null }
}

interface SideResult {
  captured: boolean
  error: string | null
  cut?: boolean
}

interface SolResult extends SideResult {
  script_errors: string[]
  visual_drawn: boolean
  visual_count?: number
}

/** Taller pages are cut here; the cut is recorded. */
const MAX_HEIGHT = 4000
/** Time for chart entry animations to settle before a screenshot. */
const SETTLE_MS = 2500

const runDir = process.env.ETCHBI_PROOF_RUN_DIR
if (!runDir) {
  throw new Error(
    'ETCHBI_PROOF_RUN_DIR is not set. Run this through `python -m backend.cli proof capture --run <dir>`.',
  )
}
const manifestPath = path.join(runDir, 'manifest.json')
if (!existsSync(manifestPath)) {
  throw new Error(`No manifest at ${manifestPath}. Run \`proof run\` first.`)
}
const manifest = JSON.parse(readFileSync(manifestPath, 'utf8')) as {
  items: ManifestItem[]
}
const capturePath = path.join(runDir, 'capture.json')
/**
 * Where the proof answer page (`frontend/proof-answer.html`) is served: a dev
 * server of the checkout whose renderers are being judged.
 */
const blocksUrl = process.env.ETCHBI_PROOF_BLOCKS_URL ?? 'http://localhost:5176'

function record(itemId: string, etchbi: SideResult, sol: SolResult): void {
  const existing: Record<string, unknown> = existsSync(capturePath)
    ? (JSON.parse(readFileSync(capturePath, 'utf8')) as Record<string, unknown>)
    : {}
  existing[itemId] = { etchbi, sol }
  writeFileSync(capturePath, `${JSON.stringify(existing, null, 2)}\n`)
}

function shotPath(setup: 'etchbi' | 'sol', itemId: string): string {
  const dir = path.join(runDir!, 'captures', setup)
  mkdirSync(dir, { recursive: true })
  return path.join(dir, `${itemId}.png`)
}

function message(error: unknown): string {
  return error instanceof Error ? error.message.split('\n')[0] : String(error)
}

/** Panes narrower than this are sidebars and lists, not the answer. */
const MIN_PANE_WIDTH = 400

/** Grow the viewport to fit the tallest wide scrolling pane, up to MAX_HEIGHT. */
async function fitViewport(page: Page): Promise<boolean> {
  const needed = await page.evaluate((minWidth) => {
    let tallest = document.documentElement.scrollHeight
    for (const element of Array.from(document.querySelectorAll<HTMLElement>('*'))) {
      const style = getComputedStyle(element)
      if (
        /(auto|scroll)/.test(style.overflowY) &&
        element.scrollHeight > element.clientHeight &&
        element.clientWidth >= minWidth
      ) {
        const top = element.getBoundingClientRect().top + window.scrollY
        tallest = Math.max(tallest, top + element.scrollHeight)
      }
    }
    return Math.ceil(tallest)
  }, MIN_PANE_WIDTH)
  const width = page.viewportSize()?.width ?? 1440
  await page.setViewportSize({ width, height: Math.min(Math.max(needed, 900), MAX_HEIGHT) })
  return needed > MAX_HEIGHT
}

async function captureEtchBI(page: Page, item: ManifestItem): Promise<SideResult> {
  if (!item.etchbi.path) {
    return { captured: false, error: item.etchbi.error ?? 'No conversation to open.' }
  }
  try {
    await page.goto(item.etchbi.path)
    await expect(page.getByRole('complementary', { name: 'Workspace sidebar' })).toBeVisible()
    const answer = page.locator('[data-testid="answer-card"]').last()
    try {
      await expect(answer).toBeVisible()
    } catch {
      return {
        captured: false,
        error:
          'The app showed no answer for this conversation. Is the app pointed at the API the proof run used?',
      }
    }
    if (item.kind === 'report') {
      const canvas = page.locator('section[aria-label="Report canvas"]')
      await expect(canvas).toBeVisible()
      await expect(page.locator('[aria-label="Loading canvas"]')).toHaveCount(0)
    }
    await page.waitForLoadState('networkidle')
    await page.waitForTimeout(SETTLE_MS)
    // Grow the viewport until the panes stop scrolling, so nothing is
    // captured mid-scroll under the sticky conversation header.
    const cut = await fitViewport(page)
    await page.waitForLoadState('networkidle')
    await page.waitForTimeout(SETTLE_MS)
    if (item.kind === 'report') {
      await page.screenshot({ path: shotPath('etchbi', item.id) })
    } else {
      await answer.screenshot({ path: shotPath('etchbi', item.id) })
    }
    return { captured: true, error: item.etchbi.error, cut }
  } catch (error) {
    return { captured: false, error: message(error) }
  }
}

/**
 * A direct answer whose visuals EtchBI drew from chart requests: its text and
 * widget specs are injected into the proof answer page, which draws them with
 * the app's own renderers where the text places them.
 */
async function captureBlocks(browser: Browser, item: ManifestItem): Promise<SolResult> {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  const scriptErrors: string[] = []
  page.on('pageerror', (error) => scriptErrors.push(message(error)))
  page.on('console', (entry) => {
    if (entry.type() === 'error') scriptErrors.push(entry.text())
  })
  try {
    const payload = JSON.parse(readFileSync(path.join(runDir!, item.sol.blocks!), 'utf8'))
    await page.addInitScript((answer) => {
      ;(window as unknown as { __PROOF_ANSWER__: unknown }).__PROOF_ANSWER__ = answer
    }, payload)
    await page.goto(`${blocksUrl}/proof-answer.html`)
    await expect(page.getByTestId('proof-answer')).toBeVisible()
    await page.waitForLoadState('networkidle')
    await page.waitForTimeout(SETTLE_MS)
    const visualCount = await page.locator('.proof-visual').count()
    const missing = await page.locator('.proof-missing').count()
    const cut = await fitViewport(page)
    await page.waitForTimeout(SETTLE_MS)
    await page.getByTestId('proof-answer').screenshot({ path: shotPath('sol', item.id) })
    return {
      captured: true,
      error: item.sol.error,
      cut,
      script_errors: scriptErrors,
      visual_drawn: visualCount > 0 && missing === 0,
      visual_count: visualCount,
    }
  } catch (error) {
    return {
      captured: false,
      error: message(error),
      script_errors: scriptErrors,
      visual_drawn: false,
    }
  } finally {
    await context.close()
  }
}

async function captureSol(browser: Browser, item: ManifestItem): Promise<SolResult> {
  if (item.sol.blocks) return captureBlocks(browser, item)
  if (!item.sol.page) {
    return {
      captured: false,
      error: item.sol.error ?? 'No direct answer.',
      script_errors: [],
      visual_drawn: false,
    }
  }
  // Its own context: no session cookie, nothing shared with the app.
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  const scriptErrors: string[] = []
  page.on('pageerror', (error) => scriptErrors.push(message(error)))
  page.on('console', (entry) => {
    if (entry.type() === 'error') scriptErrors.push(entry.text())
  })
  try {
    const html = readFileSync(path.join(runDir!, item.sol.page), 'utf8')
    await page.setContent(html, { waitUntil: 'load' })
    // One `#visual` under the answer, or several `iframe.visual` placed in
    // its text (inline runs). Each is fitted to its content; the answer counts
    // as drawn when every visual drew.
    const frames = page.locator('#visual, iframe.visual')
    const frameCount = await frames.count()
    let drawnCount = 0
    if (frameCount > 0) await page.waitForTimeout(SETTLE_MS)
    for (let index = 0; index < frameCount; index += 1) {
      const handle = await frames.nth(index).elementHandle()
      const frame = handle ? await handle.contentFrame() : null
      if (!handle || !frame) continue
      await frame.waitForLoadState('load')
      // The content's own height, not scrollHeight: scrollHeight is never
      // less than the frame, so a frame taller than its content kept a gap.
      const frameHeight = await frame.evaluate(() => {
        const body = document.body
        if (!body) return Math.ceil(document.documentElement.scrollHeight)
        let bottom = 0
        for (const child of Array.from(body.children)) {
          bottom = Math.max(bottom, child.getBoundingClientRect().bottom + window.scrollY)
        }
        const style = getComputedStyle(body)
        return Math.ceil(
          bottom + parseFloat(style.marginBottom) + parseFloat(style.paddingBottom),
        )
      })
      await handle.evaluate(
        (element, height) => {
          ;(element as HTMLIFrameElement).style.height = `${height}px`
        },
        Math.min(frameHeight + 8, MAX_HEIGHT),
      )
      // Drawn means something visible rendered: a chart element, or any
      // text. Bars built from plain elements (as in the reference answer)
      // count; a blank page does not.
      const drawn = await frame.evaluate(() => {
        const shapes = Array.from(document.querySelectorAll('canvas, svg, img, table')).some(
          (element) => {
            const box = element.getBoundingClientRect()
            return box.width > 0 && box.height > 0
          },
        )
        return shapes || (document.body?.innerText ?? '').trim().length > 0
      })
      if (drawn) drawnCount += 1
    }
    const visualDrawn = frameCount > 0 && drawnCount === frameCount
    const cut = await fitViewport(page)
    await page.screenshot({ path: shotPath('sol', item.id) })
    return {
      captured: true,
      error: item.sol.error,
      cut,
      script_errors: scriptErrors,
      visual_drawn: visualDrawn,
      visual_count: frameCount,
    }
  } catch (error) {
    return {
      captured: false,
      error: message(error),
      script_errors: scriptErrors,
      visual_drawn: false,
    }
  } finally {
    await context.close()
  }
}

test.describe.configure({ mode: 'serial' })

for (const item of manifest.items) {
  test(`capture ${item.id}`, async ({ page, browser }) => {
    const etchbi = await captureEtchBI(page, item)
    const sol = await captureSol(browser, item)
    record(item.id, etchbi, sol)
  })
}
