import sharedRoutes from '../../../../shared/route-capabilities.json'

import { buildCapabilityState } from '@/lib/capabilities'
import {
  clearCapabilityGuardSession,
  inspectRequest,
  requiredCapabilityFor,
  setCapabilityGuardReporter,
  setCapabilityGuardSession,
  type CapabilityMismatchReport,
} from '@/lib/capabilityGuard'

describe('requiredCapabilityFor', () => {
  it('matches a concrete path against its templated route', () => {
    expect(
      requiredCapabilityFor('GET', '/api/workspaces/ws-1/admin/jobs'),
    ).toBe('view_operations')
    expect(
      requiredCapabilityFor('DELETE', '/api/workspaces/ws-1/connections/conn-9'),
    ).toBe('manage_connections')
  })

  it('is method-specific', () => {
    expect(requiredCapabilityFor('GET', '/api/workspaces/ws-1/connections')).toBe(
      'view_connections',
    )
    expect(requiredCapabilityFor('POST', '/api/workspaces/ws-1/connections')).toBe(
      'manage_connections',
    )
  })

  it('ignores the query string and is case-insensitive on the method', () => {
    expect(
      requiredCapabilityFor('get', '/api/workspaces/ws-1/admin/jobs?status=failed'),
    ).toBe('view_operations')
  })

  it('returns null for a path the inventory does not declare', () => {
    expect(requiredCapabilityFor('GET', '/api/auth/session')).toBeNull()
    expect(requiredCapabilityFor('GET', '/api/workspaces/ws-1/nonsense')).toBeNull()
  })

  it('never matches across a path separator', () => {
    // `{connection_id}` must not swallow `/probes`, which is its own route.
    expect(
      requiredCapabilityFor('DELETE', '/api/workspaces/ws-1/connections/conn-9/probes'),
    ).toBeNull()
  })

  it('knows every route the generated inventory declares', () => {
    for (const route of sharedRoutes.routes) {
      const concrete = route.path.replace(/\{[^}]+\}/g, 'x')
      expect(requiredCapabilityFor(route.method, concrete)).toBe(route.capability)
    }
  })
})

describe('inspectRequest', () => {
  const reports: CapabilityMismatchReport[] = []

  beforeEach(() => {
    reports.length = 0
    setCapabilityGuardReporter((report) => reports.push(report))
    clearCapabilityGuardSession()
  })

  afterEach(() => {
    clearCapabilityGuardSession()
    setCapabilityGuardReporter(null)
  })

  it('reports a request issued for a capability the session lacks', () => {
    setCapabilityGuardSession(buildCapabilityState({ capabilities: ['view_connections'] }))

    inspectRequest('POST', '/api/workspaces/ws-1/connections')

    expect(reports).toEqual([
      {
        method: 'POST',
        path: '/api/workspaces/{workspace_id}/connections',
        capability: 'manage_connections',
      },
    ])
  })

  it('stays silent when the session holds the capability', () => {
    setCapabilityGuardSession(
      buildCapabilityState({ capabilities: ['view_connections', 'manage_connections'] }),
    )

    inspectRequest('POST', '/api/workspaces/ws-1/connections')

    expect(reports).toEqual([])
  })

  it('stays silent for an undeclared route', () => {
    setCapabilityGuardSession(buildCapabilityState({ capabilities: [] }))

    inspectRequest('GET', '/api/auth/session')

    expect(reports).toEqual([])
  })

  it('stays silent with no session registered', () => {
    // Anonymous share viewers and the pre-hydration window have no capability
    // state; the guard is a development drift detector, not an access check,
    // so it must not invent a denial it cannot substantiate.
    inspectRequest('POST', '/api/workspaces/ws-1/connections')

    expect(reports).toEqual([])
  })

  it('stays silent for the bootstrap-auth session that grants everything', () => {
    setCapabilityGuardSession(buildCapabilityState(null))

    inspectRequest('POST', '/api/workspaces/ws-1/connections')

    expect(reports).toEqual([])
  })

  it('reports each distinct offending request once per session registration', () => {
    setCapabilityGuardSession(buildCapabilityState({ capabilities: [] }))

    inspectRequest('POST', '/api/workspaces/ws-1/connections')
    inspectRequest('POST', '/api/workspaces/ws-1/connections')
    inspectRequest('GET', '/api/workspaces/ws-1/admin/jobs')

    expect(reports.map((report) => report.capability)).toEqual([
      'manage_connections',
      'view_operations',
    ])
  })
})
