import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import {
  buildCapabilityState,
  capabilitiesForRole,
  checkCapability,
  type CapabilityState,
} from '@/lib/capabilities'
import {
  ROUTE_RULES,
  classifyLocation,
  parseShareTokenQuery,
  routePath,
  interpolatePath,
  isRoutePatternAllowed,
  resolveDatasetPrimaryDestination,
  resolveRouteAccess,
  ruleForPath,
  ruleForPattern,
} from '@/lib/routePolicy'

// ── bounded App.tsx registration inventory ─────────────────────────────────
// This is not an AST or repository-wide registration proof. It sees only
// direct adapter calls with literal route ids; aliases, variables, wrappers,
// conditionals that hide calls, and nested routers remain outside its scope.
// The App behavior tests cover the audience, share, capability, and shell
// consequences this source tripwire cannot establish by itself.

const APP_TSX_PATH = resolve(dirname(fileURLToPath(import.meta.url)), '../../App.tsx')
const APP_TSX_SOURCE = readFileSync(APP_TSX_PATH, 'utf-8')

type RegistrationAdapter = 'publicRoute' | 'sessionDependentRoute' | 'appShellRoute'

interface ManifestRegistration {
  adapter: RegistrationAdapter
  routeId: string
}

function extractManifestRegistrations(source: string): ManifestRegistration[] {
  const matches = source.matchAll(
    /\b(publicRoute|sessionDependentRoute|appShellRoute)\(\s*['"]([^'"]+)['"]/g,
  )
  return [...matches].map((match) => ({
    adapter: match[1] as RegistrationAdapter,
    routeId: match[2],
  }))
}

function extractLiteralRoutePaths(source: string): string[] {
  const matches = source.matchAll(/<Route\s[^>]*?path=["']([^"']+)["']/g)
  return [...matches].map((match) => match[1])
}

function extractLegacyProtectCalls(source: string): string[] {
  return [...source.matchAll(/\bprotect\(\s*['"]/g)].map((match) => match[0])
}

const APP_TSX_REGISTRATIONS = extractManifestRegistrations(APP_TSX_SOURCE)

// One fixture, driving every role × route expectation from the same table —
// per the test plan's "drive the capability strings from a single fixture,
// not three hand-written lists." Since UX-006 Slice A item 2 that single
// fixture is the canonical contract itself (`shared/capabilities.json`, held
// to `backend/permissions/resolver.py` by parity tests on both sides), so this
// file cannot drift from backend policy even silently.
const ROLE_CAPABILITIES: Record<'admin' | 'member' | 'viewer', readonly string[]> = {
  admin: capabilitiesForRole('admin'),
  member: capabilitiesForRole('member'),
  viewer: capabilitiesForRole('viewer'),
}

function stateFor(role: keyof typeof ROLE_CAPABILITIES): CapabilityState {
  return buildCapabilityState({ capabilities: ROLE_CAPABILITIES[role] })
}

/** Same single fixture as every other case in this file — the test plan's
 * "drive role x route expectations from one fixture, not three hand-written
 * lists" applies here too. */
function hasCapabilityFor(role: keyof typeof ROLE_CAPABILITIES) {
  const state = stateFor(role)
  return (capability: string) => checkCapability(state, capability as never)
}

describe('ROUTE_RULES — static inventory', () => {
  it('declares access and shell classifications for every route', () => {
    for (const rule of ROUTE_RULES) {
      expect(['authenticated', 'public', 'internal']).toContain(rule.access)
      expect(['app', 'bare', 'session-dependent']).toContain(rule.shell)
    }
  })

  it('every rule declares a fallback that is itself allowed for every role that can reach the app at all', () => {
    // A fallback that lands on another forbidden route would strand the
    // user. Every fallback target must resolve to a rule requiring a
    // capability every role holds (or none at all).
    for (const rule of ROUTE_RULES) {
      const fallbackRule = ruleForPath(rule.fallback.replace(/:\w+/g, 'x'))
      expect(fallbackRule).toBeTruthy()
      expect(fallbackRule?.id).not.toBe('notFound')
      if (fallbackRule && fallbackRule.capability !== null) {
        for (const role of ['admin', 'member', 'viewer'] as const) {
          expect(checkRuleAllowed(fallbackRule.capability, stateFor(role))).toBe(true)
        }
      }
    }
  })
})

describe('classifyLocation', () => {
  it.each([
    ['root', '/', '', 'authenticated'],
    ['login', '/login', '', 'public'],
    ['first-run setup', '/setup', '', 'public'],
    ['accept invitation', '/accept-invite', '?token=abc123', 'public'],
    ['health', '/health', '', 'internal'],
    [
      'a share link is an ordinary signed-in dashboard route',
      '/datasets/dataset-1/dashboards/dash-1',
      '?share_token=abc123',
      'authenticated',
    ],
    [
      'a case-variant share link is too',
      '/DATASETS/dataset-1/DASHBOARDS/dash-1',
      '?share_token=abc123',
      'authenticated',
    ],
    ['unrelated dataset query token', '/datasets', '?share_token=abc123', 'authenticated'],
    [
      'dashboard-like path with an empty interior segment',
      '/datasets//dataset-1/dashboards/dash-1',
      '?share_token=abc123',
      'unknown',
    ],
    ['unknown path', '/shared/future-route', '?share_token=abc123', 'unknown'],
  ] as const)('%s is classified as %s', (_name, pathname, _search, expected) => {
    // The query string never changes a route's audience: there is no
    // anonymous share classification any more.
    expect(classifyLocation(pathname)).toBe(expected)
  })

  it('has no anonymous access mechanism on any route', () => {
    expect(ruleForPattern('/datasets/:datasetId/dashboards/:dashboardId')).toMatchObject({
      access: 'authenticated',
      shell: 'session-dependent',
    })
    for (const rule of ROUTE_RULES) {
      expect(rule).not.toHaveProperty('anonymousAccess')
    }
    expect(classifyLocation('/admin/jobs')).toBe('authenticated')
  })

  it('describes the mounted catch-all as authenticated AppShell content', () => {
    expect(ruleForPattern('*')).toMatchObject({
      id: 'notFound',
      access: 'authenticated',
      shell: 'app',
    })
  })

  it('accepts exactly one nonempty bearer value and rejects malformed variants', () => {
    expect(parseShareTokenQuery('?share_token=abc123')).toEqual({
      kind: 'valid',
      token: 'abc123',
    })
    expect(parseShareTokenQuery('')).toEqual({ kind: 'absent', token: null })
    expect(parseShareTokenQuery('?share_token=')).toEqual({ kind: 'invalid', token: null })
    expect(parseShareTokenQuery('?share_token=&share_token=abc123')).toEqual({
      kind: 'invalid',
      token: null,
    })
    expect(parseShareTokenQuery('?share_token=abc123&share_token=')).toEqual({
      kind: 'invalid',
      token: null,
    })
  })
})

function checkRuleAllowed(capability: string | null, state: CapabilityState): boolean {
  if (capability === null) return true
  return state.grantsAll || state.granted.has(capability as never)
}

describe('routePath — the typed builder (UX-007 Slice A)', () => {
  it('gives every rule a unique, stable id', () => {
    const ids = ROUTE_RULES.map((rule) => rule.id)
    expect(new Set(ids).size).toBe(ids.length)
    const patterns = ROUTE_RULES.map((rule) => rule.pattern)
    expect(new Set(patterns).size).toBe(patterns.length)
  })

  it('builds a concrete path from an id and its params', () => {
    expect(routePath('datasets')).toBe('/datasets')
    expect(routePath('datasetChat', { datasetId: 'ds-1' })).toBe('/datasets/ds-1/conversations')
    expect(routePath('datasetConfigure', { datasetId: 'ds-1' })).toBe(
      '/datasets/ds-1/configure',
    )
    expect(routePath('dashboardDetail', { datasetId: 'ds-1', dashboardId: 'dash-9' })).toBe(
      '/datasets/ds-1/reports/dash-9',
    )
  })

  // The point of a builder is that a wrong call fails HERE, loudly, rather than
  // silently emitting '/datasets/undefined/chat' for someone to find in prod.
  it('refuses to build a path with a missing or empty parameter', () => {
    expect(() => routePath('datasetChat', {})).toThrow(/datasetId/)
    expect(() => routePath('datasetChat', { datasetId: '' })).toThrow(/datasetId/)
  })

  it('encodes parameter values so an id can never break out of its segment', () => {
    expect(routePath('datasetChat', { datasetId: 'a/b' })).toBe('/datasets/a%2Fb/conversations')
  })

  // A builder that emits a path the matcher does not recognise is worse than
  // no builder: it would pass its own unit test and still land on Not Found.
  it('round-trips every buildable rule back through the path matcher', () => {
    for (const rule of ROUTE_RULES) {
      if (rule.pattern === '*') continue
      const params = Object.fromEntries(
        rule.pattern
          .split('/')
          .filter((segment) => segment.startsWith(':'))
          .map((segment) => [segment.slice(1), 'x']),
      )
      const built = routePath(rule.id, params)
      expect(ruleForPath(built)?.id, `${rule.id} did not round-trip`).toBe(rule.id)
    }
  })
})

describe('ruleForPattern', () => {
  it('finds the exact rule for a literal pattern (used by Sidebar/nav filtering)', () => {
    expect(ruleForPattern('/datasets/:datasetId/conversations')?.capability).toBe('chat_dataset')
    expect(ruleForPattern('/datasets/:datasetId/pins')?.capability).toBe('pin_create')
    expect(ruleForPattern('/connections')?.capability).toBe('view_connections')
  })

  it('returns null for a pattern with no declared rule', () => {
    expect(ruleForPattern('/nowhere')).toBeNull()
  })
})

describe('isRoutePatternAllowed', () => {
  it('derives the required capability from the route table', () => {
    const hasCapability = vi.fn((capability: string) => capability === 'dashboard_view')

    expect(isRoutePatternAllowed('/datasets/:datasetId/dashboards', hasCapability)).toBe(true)
    expect(isRoutePatternAllowed('/datasets/:datasetId/conversations', hasCapability)).toBe(false)
    expect(hasCapability).toHaveBeenCalledWith('dashboard_view')
    expect(hasCapability).toHaveBeenCalledWith('chat_dataset')
  })

  it('allows patterns with no capability requirement', () => {
    expect(isRoutePatternAllowed('/health', () => false)).toBe(true)
  })
})

describe('interpolatePath', () => {
  it('fills :param placeholders from a params map', () => {
    expect(interpolatePath('/datasets/:datasetId/reports', { datasetId: 'ds-1' })).toBe(
      '/datasets/ds-1/reports',
    )
  })

  it('leaves a path with no placeholders untouched', () => {
    expect(interpolatePath('/datasets', {})).toBe('/datasets')
  })
})

describe('resolveRouteAccess — role × route contract', () => {
  const cases: Array<{
    path: string
    admin: boolean
    member: boolean
    viewer: boolean
  }> = [
    { path: '/datasets', admin: true, member: true, viewer: true },
    { path: '/datasets/new', admin: true, member: false, viewer: false },
    { path: '/datasets/ds-1/configure', admin: true, member: false, viewer: false },
    { path: '/connections', admin: true, member: true, viewer: true },
    { path: '/connections/new', admin: true, member: false, viewer: false },
    { path: '/connections/conn-1', admin: true, member: true, viewer: true },
    { path: '/datasets/ds-1/settings', admin: true, member: true, viewer: true },
    { path: '/datasets/ds-1/conversations', admin: true, member: true, viewer: false },
    { path: '/datasets/ds-1/conversations/conv-1', admin: true, member: true, viewer: false },
    { path: '/datasets/ds-1/chat', admin: true, member: true, viewer: false },
    { path: '/datasets/ds-1/chat/conv-1', admin: true, member: true, viewer: false },
    { path: '/datasets/ds-1/kept-answers', admin: true, member: true, viewer: false },
    { path: '/datasets/ds-1/reports', admin: true, member: true, viewer: true },
    { path: '/workspace/settings', admin: true, member: false, viewer: false },
    { path: '/admin/jobs', admin: true, member: false, viewer: false },
    { path: '/admin/versions', admin: true, member: false, viewer: false },
    { path: '/admin/widget-catalog', admin: true, member: false, viewer: false },
  ]

  for (const testCase of cases) {
    it(`${testCase.path}`, () => {
      for (const role of ['admin', 'member', 'viewer'] as const) {
        const result = resolveRouteAccess(testCase.path, stateFor(role))
        expect(result.allowed).toBe(testCase[role])
      }
    })
  }

  it('a route with no declared capability (e.g. /health) is always allowed', () => {
    const result = resolveRouteAccess('/health', buildCapabilityState({ capabilities: [] }))
    expect(result.allowed).toBe(true)
  })

  it('an unknown path resolves to the authenticated Not Found route identity', () => {
    const result = resolveRouteAccess('/totally/unknown/path', stateFor('viewer'))
    expect(result.allowed).toBe(true)
    expect(result.rule?.id).toBe('notFound')
  })

  it('a denied route resolves a concrete, interpolated fallback path', () => {
    const result = resolveRouteAccess('/datasets/ds-1/conversations', stateFor('viewer'))
    expect(result.allowed).toBe(false)
    expect(result.fallbackHref).not.toContain(':')
    expect(result.fallbackHref?.startsWith('/datasets/ds-1')).toBe(true)
  })

  it('an ABSENT capabilities array denies every capability-gated route', () => {
    const state = buildCapabilityState({ capabilities: undefined })
    expect(resolveRouteAccess('/admin/jobs', state).allowed).toBe(false)
    expect(resolveRouteAccess('/datasets', state).allowed).toBe(false)
    // Routes with no capability requirement are still open — this is not a
    // dead session (that is UX-016's job), just an under-informed one.
    expect(resolveRouteAccess('/health', state).allowed).toBe(true)
  })

  it('the dev bootstrap escape hatch (grantsAll) is allowed everywhere', () => {
    const state = buildCapabilityState(null)
    for (const testCase of cases) {
      expect(resolveRouteAccess(testCase.path, state).allowed).toBe(true)
    }
  })

  it('uses view_operations for read-only operations routes without granting workspace management', () => {
    const state = buildCapabilityState({ capabilities: ['view_operations'] })

    expect(resolveRouteAccess('/admin/jobs', state).allowed).toBe(true)
    expect(resolveRouteAccess('/admin/versions', state).allowed).toBe(true)
    expect(resolveRouteAccess('/workspace/settings', state).allowed).toBe(false)
  })
})

// ── resolveDatasetPrimaryDestination (UX-006 Slice C item 1) ───────────────

describe('resolveDatasetPrimaryDestination', () => {
  it('Admin and Member land on Conversations', () => {
    for (const role of ['admin', 'member'] as const) {
      expect(resolveDatasetPrimaryDestination('ds-1', hasCapabilityFor(role), true)).toEqual({
        key: 'chat',
        path: '/datasets/ds-1/conversations',
        verb: 'open conversations',
      })
    }
  })

  it('Viewer — lacking chat_dataset but holding dashboard_view — lands on Dashboards, never Chat', () => {
    expect(resolveDatasetPrimaryDestination('ds-1', hasCapabilityFor('viewer'), true)).toEqual({
      key: 'dashboards',
      path: '/datasets/ds-1/reports',
      verb: 'open reports',
    })
  })

  it('falls all the way to Settings when neither Chat nor Dashboards is granted', () => {
    const hasCapability = (capability: string) => capability === 'view_dataset'
    expect(resolveDatasetPrimaryDestination('ds-1', hasCapability, true)).toEqual({
      key: 'settings',
      path: '/datasets/ds-1/settings',
      verb: 'open settings',
    })
  })

  it('the dev bootstrap escape hatch (grantsAll) lands on Chat, same as Admin', () => {
    const state = buildCapabilityState(null)
    const hasCapability = (capability: string) => checkCapability(state, capability as never)
    expect(resolveDatasetPrimaryDestination('ds-1', hasCapability, true).key).toBe('chat')
  })

  it('a Member with a view-only dataset grant lands on Dashboards, never Chat', () => {
    expect(resolveDatasetPrimaryDestination('ds-1', hasCapabilityFor('member'), false)).toEqual({
      key: 'dashboards',
      path: '/datasets/ds-1/reports',
      verb: 'open reports',
    })
  })

  it('encodes the Dataset id instead of interpolating an unsafe path segment', () => {
    expect(resolveDatasetPrimaryDestination('a/b', hasCapabilityFor('admin'), true).path).toBe(
      '/datasets/a%2Fb/conversations',
    )
  })
})

// ── Slice A — manifest-backed App registration ────────────────────────────

describe('App manifest registration inventory', () => {
  it('self-checks the bounded registration parser against known forms', () => {
    expect(extractManifestRegistrations("publicRoute('login', <LoginPage />)")).toEqual([
      { adapter: 'publicRoute', routeId: 'login' },
    ])
    expect(
      extractManifestRegistrations(
        "appShellRoute('datasets', <DatasetsListPage />) sessionDependentRoute('dashboardDetail', render)",
      ),
    ).toEqual([
      { adapter: 'appShellRoute', routeId: 'datasets' },
      { adapter: 'sessionDependentRoute', routeId: 'dashboardDetail' },
    ])
    expect(extractManifestRegistrations("appShellRoute('datasets', one) appShellRoute('datasets', two)")).toHaveLength(2)
    expect(extractLiteralRoutePaths('<Route path="/*" /><Route path="/datasets" />')).toEqual([
      '/*',
      '/datasets',
    ])
    expect(extractLegacyProtectCalls("protect('/datasets', <Page />)")).toEqual(["protect('"])
  })

  it('registers every manifest id exactly once through an App adapter', () => {
    const registeredIds = APP_TSX_REGISTRATIONS.map((registration) => registration.routeId)
    expect(registeredIds).toHaveLength(ROUTE_RULES.length)
    expect(new Set(registeredIds).size).toBe(ROUTE_RULES.length)
    expect(registeredIds.sort()).toEqual(ROUTE_RULES.map((rule) => rule.id).sort())
  })

  it('mounts every registered id through an adapter compatible with its manifest audience and shell', () => {
    for (const registration of APP_TSX_REGISTRATIONS) {
      const rule = ROUTE_RULES.find((candidate) => candidate.id === registration.routeId)
      expect(rule, `unknown manifest id ${registration.routeId}`).toBeDefined()
      if (registration.adapter === 'publicRoute') {
        expect(rule).toMatchObject({ access: 'public', shell: 'bare' })
      } else if (registration.adapter === 'sessionDependentRoute') {
        expect(rule).toMatchObject({ access: 'authenticated', shell: 'session-dependent' })
      } else {
        expect(rule?.shell).toBe('app')
        expect(['authenticated', 'internal']).toContain(rule?.access)
      }
    }
  })

  it('keeps the outer /* nesting route as the sole literal App route pattern', () => {
    expect(extractLiteralRoutePaths(APP_TSX_SOURCE)).toEqual(['/*'])
  })

  it('has no legacy protect(pattern) calls that can drift from a registered id', () => {
    expect(extractLegacyProtectCalls(APP_TSX_SOURCE)).toEqual([])
  })

  it('DECISION: /health remains an internal AppShell route registered only in development', () => {
    expect(ruleForPattern('/health')).toMatchObject({ access: 'internal', shell: 'app' })
    expect(APP_TSX_SOURCE).toMatch(
      /import\.meta\.env\.DEV\s*&&\s*(?:\(\s*)?appShellRoute\(\s*['"]health['"]\s*,/,
    )
  })
})
