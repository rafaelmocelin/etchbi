import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ACCEPT_INVITATION_PAGE_SOURCE = readFileSync(
  resolve(dirname(fileURLToPath(import.meta.url)), '../AcceptInvitationPage.tsx'),
  'utf-8',
)

// A deliberately bounded raw-literal tripwire, not an AST or repo-wide policy.
// It cannot prove a destination chose the correct RouteId; behavioral tests
// cover that. It only scans navigate calls and misses aliases or variables,
// imported helpers, concatenation, prop spreads or object indirection, and API
// or external URLs.
const NAVIGATE_CALL = /\bnavigate\(([^)]*)\)/g
const RAW_PRODUCT_LITERAL = /(['"`])\/(?:datasets|login)(?:\/|\?|\1|\$\{)/g

function rawProductDestinations(source: string): string[] {
  return [...source.matchAll(NAVIGATE_CALL)].flatMap((call) =>
    [...call[1].matchAll(RAW_PRODUCT_LITERAL)].map((match) => match[0]),
  )
}

describe('AcceptInvitationPage bounded raw-literal tripwire', () => {
  it('self-checks the bounded source-level tripwire against known raw forms', () => {
    expect(rawProductDestinations('navigate("/datasets", { replace: true })')).toEqual([
      '"/datasets"',
    ])
    expect(rawProductDestinations("navigate(session ? '/datasets' : '/login')")).toEqual([
      "'/datasets'",
      "'/login'",
    ])
    expect(rawProductDestinations('navigate(`/datasets/${datasetId}/chat`)')).toEqual([
      '`/datasets/',
    ])
    expect(rawProductDestinations("navigate({ pathname: '/datasets' })")).toEqual([
      "'/datasets'",
    ])
    expect(rawProductDestinations("navigate(routePath('datasets'))")).toEqual([])
  })

  it('has no raw product literals in this bounded invitation-exit scope', () => {
    expect(rawProductDestinations(ACCEPT_INVITATION_PAGE_SOURCE)).toEqual([])
  })
})
