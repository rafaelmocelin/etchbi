import { readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import {
  LEGACY_NAMES,
  findViolations,
  formatViolation,
  type SourceKind,
} from './tokenGuard'

const here = dirname(fileURLToPath(import.meta.url))
const srcDir = resolve(here, '..', '..')
const tokenFile = resolve(here, '../tokens.css')

function walk(dir: string, out: string[] = []): string[] {
  for (const entry of readdirSync(dir)) {
    if (entry === 'node_modules' || entry === 'dist' || entry === '__tests__') continue
    const full = join(dir, entry)
    if (statSync(full).isDirectory()) walk(full, out)
    else if (/\.(css|ts|tsx|svg)$/.test(full)) out.push(full)
  }
  return out
}

function withoutComments(source: string): string {
  return source.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/[^\n]*/g, '')
}

function kindOf(file: string): SourceKind {
  return file.endsWith('.css') ? 'css' : file.endsWith('.svg') ? 'svg' : 'script'
}

function definedTokens(source: string): Set<string> {
  const clean = withoutComments(source)
  return new Set([...clean.matchAll(/(--[\w-]+)\s*:/g)].map((m) => m[1]))
}

describe('design token conformance', () => {
  it('defines canonical color, font, type, radius, and shadow roles', () => {
    const css = readFileSync(tokenFile, 'utf8')
    const names = definedTokens(css)
    const required = [
      '--paper', '--raised', '--highlight', '--track', '--ink', '--ink-soft', '--muted', '--faint', '--rule',
      '--positive', '--negative', '--warning', '--focus', '--series-1', '--series-2', '--series-3',
      '--series-4', '--series-5', '--series-comparison', '--series-band', '--grid', '--font-sans',
      '--font-figures', '--font-code', '--text-page', '--text-title', '--text-answer', '--text-body',
      '--text-ui', '--text-small', '--text-meta', '--text-label', '--text-preview-label', '--text-figure', '--radius',
      '--radius-round', '--shadow-float',
    ]
    expect(required.filter((name) => !names.has(name))).toEqual([])
    for (const legacyName of LEGACY_NAMES) expect(names.has(`--${legacyName}`), legacyName).toBe(false)
  })

  it('has locally hosted editorial font assets', () => {
    const fonts = resolve(srcDir, '..', 'public', 'fonts')
    for (const name of ['LibreFranklin-latin-variable.woff2', 'LibreFranklin-italic-latin-variable.woff2', 'PublicSans-latin-variable.woff2', 'IBMPlexMono-400.woff2', 'IBMPlexMono-500.woff2', 'OFL-Public-Sans.txt', 'OFL-Libre-Franklin.txt', 'OFL-IBM-Plex-Mono.txt']) {
      expect(() => readFileSync(join(fonts, name))).not.toThrow()
    }
  })

  it('resolves source CSS variable references without counting test strings as definitions', () => {
    const files = walk(srcDir).filter((file) => file !== tokenFile)
    const definitions = definedTokens(readFileSync(tokenFile, 'utf8'))
    // Radix provides these layout measurements on portalled Select content.
    definitions.add('--radix-select-content-available-height')
    definitions.add('--radix-select-trigger-width')
    const references = new Set<string>()
    for (const file of files) {
      const source = withoutComments(readFileSync(file, 'utf8'))
      for (const match of source.matchAll(/var\(\s*(--[\w-]+)/g)) references.add(match[1])
      // CSS custom properties defined by product source are valid references too.
      for (const match of source.matchAll(/(--[\w-]+)\s*:/g)) definitions.add(match[1])
    }
    const unresolved = [...references].filter((token) => !definitions.has(token)).sort()
    expect(unresolved, `Unresolved product CSS variables:\n${unresolved.join('\n')}`).toEqual([])
  })

  it('enforces token-only styling across product CSS, TS, TSX, and SVG', () => {
    const findings = walk(srcDir)
      .filter((file) => file !== tokenFile)
      .flatMap((file) =>
        findViolations(readFileSync(file, 'utf8'), { file: file.replace(srcDir, 'src'), kind: kindOf(file) }).map(formatViolation),
      )
    expect(findings, `Token conformance violations:\n${findings.join('\n')}`).toEqual([])
  })
})
