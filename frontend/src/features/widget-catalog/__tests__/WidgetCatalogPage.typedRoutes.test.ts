import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const WIDGET_CATALOG_SOURCE = readFileSync(
  resolve(dirname(fileURLToPath(import.meta.url)), '../WidgetCatalogPage.tsx'),
  'utf-8',
)

// A deliberately bounded raw-literal tripwire, not an AST or repo-wide policy.
// It cannot prove a destination chose the correct RouteId; behavioral tests
// cover that. It misses concatenation, aliases or variables, imported helpers,
// prop spreads or object indirection, and API or external URLs.
const RAW_PRODUCT_DESTINATION =
  /(?:\bto=|\bnavigate\(|\bpath\s*[:=])\s*(?:\{\s*)*(?:pathname\s*:\s*)?(['"`])\/(?:datasets|connections|workspace|admin|login|accept-invite)(?:\/|\?|\1|\$\{)/g

function rawProductDestinations(source: string): string[] {
  return [...source.matchAll(RAW_PRODUCT_DESTINATION)].map((match) => match[0])
}

describe('WidgetCatalogPage bounded raw-literal tripwire', () => {
  it('self-checks the bounded source-level tripwire against known raw forms', () => {
    expect(rawProductDestinations('to="/connections"')).toEqual(['to="/connections"'])
    expect(rawProductDestinations('navigate(`/datasets/${datasetId}/chat`)')).toEqual([
      'navigate(`/datasets/',
    ])
    expect(rawProductDestinations("to={{ pathname: '/datasets/new' }}")).toEqual([
      "to={{ pathname: '/datasets/",
    ])
    expect(rawProductDestinations("path: '/connections'")).toEqual(["path: '/connections'"])
    expect(rawProductDestinations("to={routePath('connections')}")).toEqual([])
  })

  it('has no raw product literals in this bounded Widget Catalog scope', () => {
    expect(rawProductDestinations(WIDGET_CATALOG_SOURCE)).toEqual([])
  })
})
