import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ADD_CONNECTION_PAGE_PATH = resolve(
  dirname(fileURLToPath(import.meta.url)),
  '../AddConnectionPage.tsx',
)
const ADD_CONNECTION_PAGE_SOURCE = readFileSync(ADD_CONNECTION_PAGE_PATH, 'utf-8')
const RAW_PRODUCT_DESTINATION =
  /(?:\bto=|\bnavigate\()\s*(?:\{\s*)*(?:pathname\s*:\s*)?(['"`])\/(?:datasets|connections|workspace|admin|login|accept-invite)(?:\/|\?|\1|\$\{)/g

function rawProductDestinations(source: string): string[] {
  return [...source.matchAll(RAW_PRODUCT_DESTINATION)].map((match) => match[0])
}

describe('AddConnectionPage typed-route policy', () => {
  it('self-checks this bounded source-level tripwire against known raw forms', () => {
    expect(rawProductDestinations('to="/connections"')).toEqual(['to="/connections"'])
    expect(rawProductDestinations('navigate(`/datasets/${datasetId}/chat`)')).toEqual([
      'navigate(`/datasets/',
    ])
    expect(rawProductDestinations("navigate(routePath('connections'))")).toEqual([])
  })

  it('has no raw product literals in this bounded tripwire scope', () => {
    expect(rawProductDestinations(ADD_CONNECTION_PAGE_SOURCE)).toEqual([])
  })
})
