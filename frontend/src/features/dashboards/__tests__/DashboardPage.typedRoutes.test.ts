import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const DASHBOARD_PAGE_PATH = resolve(dirname(fileURLToPath(import.meta.url)), '../DashboardPage.tsx')
const DASHBOARD_PAGE_SOURCE = readFileSync(DASHBOARD_PAGE_PATH, 'utf-8')

// A deliberately bounded raw-literal tripwire, not a JavaScript parser. The
// page's behavioral tests lock the recovery links; this catches their route
// strings or the builder hand-off quietly bypassing routePath.
const RAW_PRODUCT_DESTINATION =
  /(?:\bto=|\bnavigate\()\s*(?:\{\s*)*(?:pathname\s*:\s*)?(['"`])\/(?:datasets|connections|workspace|admin|login|accept-invite)(?:\/|\?|\1|\$\{)/g

function rawProductDestinations(source: string): string[] {
  return [...source.matchAll(RAW_PRODUCT_DESTINATION)].map((match) => match[0])
}

describe('DashboardPage typed-route policy', () => {
  it('self-checks this bounded source-level tripwire against known raw forms', () => {
    expect(rawProductDestinations('to="/login"')).toEqual(['to="/login"'])
    expect(rawProductDestinations('navigate(`/datasets/${datasetId}/chat`)')).toEqual([
      'navigate(`/datasets/',
    ])
    expect(rawProductDestinations("navigate({ pathname: '/datasets' })")).toEqual([
      "navigate({ pathname: '/datasets'",
    ])
    expect(rawProductDestinations("navigate(routePath('datasets'))")).toEqual([])
  })

  it('has no raw product literals in this bounded tripwire scope', () => {
    expect(rawProductDestinations(DASHBOARD_PAGE_SOURCE)).toEqual([])
  })
})
