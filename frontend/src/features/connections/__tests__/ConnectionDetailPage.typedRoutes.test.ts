import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const TEST_DIR = dirname(fileURLToPath(import.meta.url))
const DETAIL_PAGE_SOURCE = readFileSync(resolve(TEST_DIR, '../ConnectionDetailPage.tsx'), 'utf-8')
const DETAIL_HELPER_SOURCE = readFileSync(resolve(TEST_DIR, '../connectionDetail.ts'), 'utf-8')
const RAW_PRODUCT_DESTINATION =
  /(?:\bto=|\bnavigate\(|\bpath\s*[:=])\s*(?:\{\s*)*(?:pathname\s*:\s*)?(['"`])\/(?:datasets|connections|workspace|admin|login|accept-invite)(?:\/|\?|\1|\$\{)/g

function rawProductDestinations(source: string): string[] {
  return [...source.matchAll(RAW_PRODUCT_DESTINATION)].map((match) => match[0])
}

describe('Connection detail typed-route policy', () => {
  it('self-checks this bounded source-level tripwire against known raw forms', () => {
    expect(rawProductDestinations('path: `/datasets/${datasetId}/chat`')).toEqual([
      'path: `/datasets/',
    ])
    expect(rawProductDestinations("navigate({ pathname: '/connections' })")).toEqual([
      "navigate({ pathname: '/connections'",
    ])
    expect(rawProductDestinations("navigate(routePath('connections'))")).toEqual([])
  })

  it('has no raw product literals in this bounded tripwire scope', () => {
    expect(rawProductDestinations(`${DETAIL_PAGE_SOURCE}\n${DETAIL_HELPER_SOURCE}`)).toEqual([])
  })
})
