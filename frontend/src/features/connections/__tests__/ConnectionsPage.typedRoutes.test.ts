import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const CONNECTIONS_PAGE_PATH = resolve(dirname(fileURLToPath(import.meta.url)), '../ConnectionsPage.tsx')
const CONNECTIONS_PAGE_SOURCE = readFileSync(CONNECTIONS_PAGE_PATH, 'utf-8')
const RAW_PRODUCT_DESTINATION =
  /(?:\bto=|\bnavigate\()\s*(?:\{\s*)*(?:pathname\s*:\s*)?(['"`])\/(?:datasets|connections|workspace|admin|login|accept-invite)(?:\/|\?|\1|\$\{)/g

function rawProductDestinations(source: string): string[] {
  return [...source.matchAll(RAW_PRODUCT_DESTINATION)].map((match) => match[0])
}

describe('ConnectionsPage typed-route policy', () => {
  it('self-checks this bounded source-level tripwire against known raw forms', () => {
    expect(rawProductDestinations('to="/connections"')).toEqual(['to="/connections"'])
    expect(rawProductDestinations('navigate(`/datasets/${datasetId}/chat`)')).toEqual([
      'navigate(`/datasets/',
    ])
    expect(rawProductDestinations("to={{ pathname: '/connections' }}")).toEqual([
      "to={{ pathname: '/connections'",
    ])
    expect(rawProductDestinations("navigate(routePath('connections'))")).toEqual([])
  })

  it('has no raw product literals in this bounded tripwire scope', () => {
    expect(rawProductDestinations(CONNECTIONS_PAGE_SOURCE)).toEqual([])
  })
})
