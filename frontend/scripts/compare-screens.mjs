#!/usr/bin/env node
/**
 * Compare two captures from capture-screens.mjs, side by side.
 *
 * Usage:
 *   pnpm --dir frontend screens:compare --before <dir> --after <dir> --out <dir>
 *
 * For every PNG present in both folders, writes <out>/<name>.png (before on the left,
 * after on the right) and <out>/index.html listing them with their screen names, so a
 * person can page through the changes. Files present in only one folder are listed as
 * missing. Uses only Playwright (renders a small HTML page and screenshots it).
 */
import { mkdirSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'

import { chromium } from '@playwright/test'

function parseArgs(argv) {
  const args = {}
  for (let i = 0; i < argv.length; i += 2) {
    if (argv[i].startsWith('--')) args[argv[i].slice(2)] = argv[i + 1]
  }
  return args
}

const args = parseArgs(process.argv.slice(2))
if (!args.before || !args.after || !args.out) {
  console.error('Usage: compare-screens.mjs --before <dir> --after <dir> --out <dir>')
  process.exit(2)
}
const BEFORE = resolve(args.before)
const AFTER = resolve(args.after)
const OUT = resolve(args.out)

const pngs = (dir) =>
  new Set(readdirSync(dir).filter((f) => /--desktop\.png$/.test(f) && !f.startsWith('_failed-')))
const before = pngs(BEFORE)
const after = pngs(AFTER)
const both = [...before].filter((f) => after.has(f)).sort()
const onlyBefore = [...before].filter((f) => !after.has(f)).sort()
const onlyAfter = [...after].filter((f) => !before.has(f)).sort()

const dataUri = (path) => `data:image/png;base64,${readFileSync(path).toString('base64')}`
const escapeHtml = (text) =>
  text.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c])

/** "04-datasets-list--desktop.png" -> "datasets-list (desktop)" */
function label(file) {
  const m = file.match(/^\d+-(.*)--desktop\.png$/)
  return m ? `${m[1]} (desktop)` : file
}

mkdirSync(OUT, { recursive: true })
const browser = await chromium.launch()
try {
  const context = await browser.newContext({ deviceScaleFactor: 1 })
  const page = await context.newPage()
  for (const file of both) {
    const html = `<!doctype html><meta charset="utf-8"><style>
      body{margin:0;background:#888;display:flex;gap:16px;align-items:flex-start;font:14px sans-serif}
      figure{margin:0}figcaption{background:#222;color:#fff;padding:6px 10px}
      img{display:block;max-width:none}
    </style>
    <figure><figcaption>Before</figcaption><img src="${dataUri(join(BEFORE, file))}"></figure>
    <figure><figcaption>After</figcaption><img src="${dataUri(join(AFTER, file))}"></figure>`
    await page.setContent(html)
    await page.waitForFunction(() => [...document.images].every((i) => i.complete && i.naturalWidth > 0))
    const size = await page.evaluate(() => ({
      width: Math.ceil(document.body.scrollWidth),
      height: Math.ceil(document.body.scrollHeight),
    }))
    await page.setViewportSize({ width: size.width, height: Math.min(size.height, 8000) })
    await page.screenshot({ path: join(OUT, file), fullPage: true })
    console.log(`compared ${file}`)
  }
  await context.close()
} finally {
  await browser.close()
}

const rows = both
  .map(
    (file) =>
      `<section><h2>${escapeHtml(label(file))} <small>${escapeHtml(file)}</small></h2><a href="${encodeURI(file)}"><img src="${encodeURI(file)}" loading="lazy"></a></section>`,
  )
  .join('\n')
const list = (title, files) =>
  files.length
    ? `<h2>${title}</h2><ul>${files.map((f) => `<li>${escapeHtml(label(f))} <small>${escapeHtml(f)}</small></li>`).join('')}</ul>`
    : ''
writeFileSync(
  join(OUT, 'index.html'),
  `<!doctype html><meta charset="utf-8"><title>Screen comparison</title>
<style>body{font:14px system-ui;margin:24px;background:#f4f4f4}section{margin:24px 0}h2{font-size:15px}small{color:#666;font-weight:400}
img{max-width:100%;border:1px solid #bbb;background:#fff}</style>
<h1>Screen comparison</h1>
<p>${both.length} compared. Before: ${escapeHtml(BEFORE)}<br>After: ${escapeHtml(AFTER)}</p>
${list('Only in before', onlyBefore)}${list('Only in after', onlyAfter)}
${rows}
`,
)
console.log(`Wrote ${both.length} comparisons to ${join(OUT, 'index.html')} (${onlyBefore.length} only before, ${onlyAfter.length} only after)`)
