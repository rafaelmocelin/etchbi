/**
 * UX-006 Slice D item 1 — the development-time capability-drift detector.
 *
 * "Add development/test assertions when a route/action makes a request for a
 * capability the session says is absent."
 *
 * Rounds 12 through 15 each found the same bug class BY HAND: a control that
 * calls a protected endpoint without consulting the session first, producing a
 * guaranteed 403 the moment a Member or Viewer touches it. This module turns
 * that into an automatic signal.
 *
 * It reads `shared/route-capabilities.json` — GENERATED from the live FastAPI
 * app by `python -m backend.cli route-capabilities` and held to it by
 * `backend/api/tests/test_route_capability_contract.py` — so the endpoint
 * requirements it checks against cannot drift from the server's own
 * `require_capability(...)` declarations.
 *
 * Three things this deliberately is NOT:
 *
 * - **Not an access check.** It never blocks a request. The server is the
 *   authorization boundary in every environment; this only reports.
 * - **Not a production behaviour.** `authFetch` only calls it in dev and test
 *   builds. A real user's session never pays for it.
 * - **Not entity-aware.** Per-Dataset and per-Dashboard grants are decisions the
 *   session alone cannot make, so the inventory omits them. A Chat request from
 *   a member holding `chat_dataset` but lacking that Dataset's CHAT grant is
 *   correctly silent here — that case is covered by its own tests.
 */
import sharedRoutes from '../../../shared/route-capabilities.json'

import { checkCapability, type CapabilityState, type CapabilityString } from '@/lib/capabilities'

export interface CapabilityMismatchReport {
  method: string
  /** The templated route path, not the concrete one — no ids in telemetry. */
  path: string
  capability: CapabilityString
}

export type CapabilityMismatchReporter = (report: CapabilityMismatchReport) => void

interface CompiledRoute {
  method: string
  path: string
  capability: CapabilityString
  pattern: RegExp
}

/** `{param}` matches one path segment — never across a `/`, so a longer route
 * beneath the same prefix is not swallowed by its parent's parameter. */
function compile(path: string): RegExp {
  const source = path
    .split('/')
    .map((segment) =>
      segment.startsWith('{') && segment.endsWith('}')
        ? '[^/]+'
        : segment.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'),
    )
    .join('/')
  // Built from the shared static route table, with metacharacters escaped.
  // nosemgrep
  return new RegExp(`^${source}$`)
}

const COMPILED: readonly CompiledRoute[] = sharedRoutes.routes.map((route) => ({
  method: route.method.toUpperCase(),
  path: route.path,
  capability: route.capability as CapabilityString,
  pattern: compile(route.path),
}))

function pathnameOf(url: string): string {
  const withoutQuery = url.split(/[?#]/, 1)[0] ?? url
  // Tolerates both same-origin paths and absolute URLs.
  return withoutQuery.startsWith('http')
    ? new URL(withoutQuery).pathname
    : withoutQuery
}

function matchRoute(method: string, url: string): CompiledRoute | null {
  const wanted = method.toUpperCase()
  const pathname = pathnameOf(url)
  return (
    COMPILED.find((route) => route.method === wanted && route.pattern.test(pathname)) ?? null
  )
}

/** The Workspace capability an endpoint declares, or `null` if it declares none. */
export function requiredCapabilityFor(method: string, url: string): CapabilityString | null {
  return matchRoute(method, url)?.capability ?? null
}

let session: CapabilityState | null = null
let reported = new Set<string>()
let reporter: CapabilityMismatchReporter | null = null

/** Registered by `CapabilityProvider` on every session rehydration. */
export function setCapabilityGuardSession(state: CapabilityState): void {
  session = state
  // A rehydration is a new authorization generation: the same request is worth
  // reporting again under it, but repeats within one generation are noise.
  reported = new Set()
}

export function clearCapabilityGuardSession(): void {
  session = null
  reported = new Set()
}

/** Test seam. `null` restores the default console reporter. */
export function setCapabilityGuardReporter(next: CapabilityMismatchReporter | null): void {
  reporter = next
}

function report(mismatch: CapabilityMismatchReport): void {
  if (reporter) {
    reporter(mismatch)
    return
  }
  console.error('ui_action_capability_mismatch', mismatch)
}

/**
 * Called by `authFetch` in dev/test builds for every outgoing API request.
 * Silent unless the session is known, the endpoint declares a capability, and
 * the session does not hold it.
 */
export function inspectRequest(method: string, url: string): void {
  if (session === null) return

  const route = matchRoute(method, url)
  if (route === null) return
  if (checkCapability(session, route.capability)) return

  const key = `${route.method} ${route.path}`
  if (reported.has(key)) return
  reported.add(key)

  report({ method: route.method, path: route.path, capability: route.capability })
}
