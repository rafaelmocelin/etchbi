import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const DATASETS_LIST_PAGE_PATH = resolve(dirname(fileURLToPath(import.meta.url)), '../DatasetsListPage.tsx')
const DATASETS_LIST_PAGE_SOURCE = readFileSync(DATASETS_LIST_PAGE_PATH, 'utf-8')

// A deliberately bounded raw-literal tripwire, not an AST or repo-wide policy.
// It cannot prove a destination chose the correct RouteId; behavioral tests
// cover that. It misses concatenation, aliases or variables, imported helpers,
// prop spreads or object indirection, and API or external URLs.
const RAW_PRODUCT_DESTINATION =
  /(?:\bto=|\bnavigate\(|\bpath\s*[:=])\s*(?:\{\s*)*(?:pathname\s*:\s*)?(['"`])\/(?:datasets|connections|workspace|admin|login|accept-invite)(?:\/|\?|\1|\$\{)/g

function rawProductDestinations(source: string): string[] {
  return [...source.matchAll(RAW_PRODUCT_DESTINATION)].map((match) => match[0])
}

describe('DatasetsListPage typed-route policy', () => {
  it('self-checks this bounded source-level tripwire against known raw forms', () => {
    expect(rawProductDestinations('to="/connections"')).toEqual(['to="/connections"'])
    expect(rawProductDestinations('navigate(`/datasets/${datasetId}/settings`)')).toEqual([
      'navigate(`/datasets/',
    ])
    expect(rawProductDestinations("to={{ pathname: '/datasets/new' }}")).toEqual([
      "to={{ pathname: '/datasets/",
    ])
    expect(rawProductDestinations("path: '/connections'")).toEqual([
      "path: '/connections'",
    ])
    expect(rawProductDestinations("navigate(routePath('connections'))")).toEqual([])
  })

  it('has no raw product literals in this bounded tripwire scope', () => {
    expect(rawProductDestinations(DATASETS_LIST_PAGE_SOURCE)).toEqual([])
  })
})
