import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

import '@/styles/tokens.css'

const tokensCSS = readFileSync(resolve(__dirname, '../styles/tokens.css'), 'utf8')
const ROLE_TOKENS = [
  '--paper', '--raised', '--highlight', '--track', '--ink', '--ink-soft', '--muted', '--faint', '--rule',
  '--positive', '--negative', '--warning', '--focus', '--series-1', '--series-2', '--series-3',
  '--series-4', '--series-5', '--series-comparison', '--series-band', '--grid', '--font-sans',
  '--font-figures', '--font-code', '--text-page', '--text-title', '--text-answer', '--text-body',
  '--text-ui', '--text-small', '--text-meta', '--text-label', '--text-preview-label', '--text-delta', '--text-delta-compact', '--text-figure', '--radius',
  '--radius-round', '--shadow-float',
]

describe('editorial role tokens', () => {
  it.each(ROLE_TOKENS)('%s is defined in :root', (token) => {
    expect(tokensCSS).toMatch(new RegExp(`${token}\\s*:`))
  })

  it('uses self-hosted editorial fonts and has no compatibility alias block', () => {
    expect(tokensCSS).toContain("--font-sans: 'Libre Franklin'")
    expect(tokensCSS).toContain("--font-figures: 'Public Sans'")
    expect(tokensCSS).toContain("--font-code: 'IBM Plex Mono'")
    expect(tokensCSS).toContain('font-display: swap')
    expect(tokensCSS).not.toMatch(/Quicksand|JetBrains Mono|fonts\.(googleapis|gstatic)/i)
    for (const [, asset] of tokensCSS.matchAll(/url\(['"]?(\/fonts\/[^)'"]+)['"]?\)/g)) {
      expect(() => readFileSync(resolve(__dirname, '../../public', asset.slice(1)))).not.toThrow()
    }
    expect(tokensCSS).not.toMatch(/--(?:parchment|warm-sand|terracotta-brand|fg-primary|radius-lg|shadow-whisper)\s*:/)
  })
})
