/**
 * UX-006 Slice B — route and shell capability policy.
 *
 * One static table maps every protected route pattern to the capability it
 * requires and a safe parent destination to offer when it is denied. Route
 * gating (`ProtectedRoute`) and Sidebar/account nav filtering both read this
 * SAME table, so they cannot independently drift (the acceptance checklist's
 * "no frontend role-name matrix can drift from backend capability policy").
 *
 * The required-capability values are sourced from the backend's own
 * `require_capability(...)` decorators (see `backend/api/routes/*.py`) —
 * each rule below is commented with the exact endpoint(s) it mirrors so a
 * future backend capability change has an obvious place to update in
 * lockstep.
 */
import type { CapabilityState } from '@/lib/capabilities'
import { checkCapability, type CapabilityString } from '@/lib/capabilities'

export interface RouteRule {
  /**
   * Stable identity, independent of the URL shape. UX-007 Slice A: feature
   * code names a DESTINATION (`routePath('datasetChat', …)`), never a path
   * string, so changing a pattern is a one-line change here rather than a
   * grep across the app — and a typo is a type error instead of a link that
   * silently lands on Not Found.
   */
  id: RouteId
  /** react-router path pattern, e.g. '/datasets/:datasetId/conversations'. */
  pattern: string
  /** null = no capability guard; `access` separately owns session audience. */
  capability: CapabilityString | null
  /**
   * Safe parent destination when denied. May itself carry `:param`
   * placeholders, resolved from the denied path's own params — e.g. a
   * denied `/datasets/:datasetId/conversations` falls back to that Dataset's
   * `/datasets/:datasetId/reports`.
   */
  fallback: string
  /** Human label for nav + the forbidden-state copy. */
  label: string
  /** Whether the location requires an authenticated session, is public, or is internal-only. */
  access: RouteAccessClassification
  /** Which outer UI chrome owns this location. */
  shell: RouteShellClassification
}

export type RouteAccessClassification = 'authenticated' | 'public' | 'internal'
export type RouteShellClassification = 'app' | 'bare' | 'session-dependent'
export type LocationClassification = RouteAccessClassification | 'unknown'

export type RouteId =
  | 'root'
  | 'login'
  | 'setup'
  | 'acceptInvitation'
  | 'assistantConsent'
  | 'datasets'
  | 'datasetNew'
  | 'datasetConfigure'
  | 'datasetIndex'
  | 'datasetSettings'
  | 'datasetChat'
  | 'datasetConversation'
  | 'datasetChatLegacy'
  | 'datasetConversationLegacy'
  | 'datasetPins'
  | 'datasetPinsLegacy'
  | 'datasetDashboards'
  | 'datasetDashboardsLegacy'
  | 'dashboardDetail'
  | 'dashboardDetailLegacy'
  | 'connections'
  | 'connectionNew'
  | 'connectionDetail'
  | 'workspaceSettings'
  | 'adminJobs'
  | 'adminVersions'
  | 'adminWidgetCatalog'
  | 'health'
  | 'notFound'

export const ROUTE_RULES: readonly RouteRule[] = [
  {
    id: 'assistantConsent',
    pattern: '/connect/assistant',
    capability: null,
    fallback: '/datasets',
    label: 'Connect an assistant',
    access: 'authenticated',
    shell: 'session-dependent',
  },
  {
    id: 'root',
    pattern: '/',
    capability: null,
    fallback: '/datasets',
    label: 'Home',
    access: 'authenticated',
    shell: 'app',
  },
  {
    id: 'login',
    pattern: '/login',
    capability: null,
    fallback: '/datasets',
    label: 'Login',
    access: 'public',
    shell: 'bare',
  },
  // First-run setup (C-5). Public: it runs before any session exists. Once the
  // install is set up the page sends the visitor on to `login`.
  {
    id: 'setup',
    pattern: '/setup',
    capability: null,
    fallback: '/datasets',
    label: 'Set up',
    access: 'public',
    shell: 'bare',
  },
  {
    id: 'acceptInvitation',
    pattern: '/accept-invite',
    capability: null,
    fallback: '/datasets',
    label: 'Accept invitation',
    access: 'public',
    shell: 'bare',
  },
  // GET /api/workspaces/{id}/datasets — VIEW_DATASET, granted to every role.
  {
    id: 'datasets',
    pattern: '/datasets',
    capability: 'view_dataset',
    fallback: '/datasets',
    label: 'Datasets',
    access: 'authenticated',
    shell: 'app',
  },
  // POST configurator/start et al — RUN_CONFIGURATOR, Admin only.
  {
    id: 'datasetNew',
    pattern: '/datasets/new',
    capability: 'run_configurator',
    fallback: '/datasets',
    label: 'New dataset',
    access: 'authenticated',
    shell: 'app',
  },
  // Resume an unfinished Configurator session. Same capability as New dataset;
  // declared before `datasetIndex` so a human reading top-to-bottom sees the
  // more specific `/configure` path first. The matcher itself prefers more
  // static segments, so `/datasets/:id/configure` already beats `/datasets/:id`.
  {
    id: 'datasetConfigure',
    pattern: '/datasets/:datasetId/configure',
    capability: 'run_configurator',
    fallback: '/datasets/:datasetId/settings',
    label: 'Configure',
    access: 'authenticated',
    shell: 'app',
  },
  // GET connections — VIEW_CONNECTIONS, granted to every role.
  {
    id: 'connections',
    pattern: '/connections',
    capability: 'view_connections',
    fallback: '/datasets',
    label: 'Connections',
    access: 'authenticated',
    shell: 'app',
  },
  // POST connections (create) — MANAGE_CONNECTIONS, Admin only. Declared
  // before `connectionDetail` below: both `matchingRuleForPath`'s
  // most-specific-static-segment scoring AND source order agree here, since
  // '/connections/new' has two static segments against connectionDetail's
  // one — this ordering is belt-and-suspenders for a human reading the list
  // top to bottom, not load-bearing for the matcher itself.
  {
    id: 'connectionNew',
    pattern: '/connections/new',
    capability: 'manage_connections',
    fallback: '/connections',
    label: 'Add connection',
    access: 'authenticated',
    shell: 'app',
  },
  {
    id: 'connectionDetail',
    pattern: '/connections/:connectionId',
    capability: 'view_connections',
    fallback: '/connections',
    label: 'Connections',
    access: 'authenticated',
    shell: 'app',
  },
  // GET dataset detail / semantic layer read — VIEW_DATASET, every role.
  {
    id: 'datasetSettings',
    pattern: '/datasets/:datasetId/settings',
    capability: 'view_dataset',
    fallback: '/datasets',
    label: 'Dataset settings',
    access: 'authenticated',
    shell: 'app',
  },
  // GET conversations — CHAT_DATASET (Admin, Member only).
  {
    id: 'datasetChat',
    pattern: '/datasets/:datasetId/conversations',
    capability: 'chat_dataset',
    fallback: '/datasets/:datasetId/reports',
    label: 'Conversations',
    access: 'authenticated',
    shell: 'app',
  },
  {
    id: 'datasetConversation',
    pattern: '/datasets/:datasetId/conversations/:conversationId',
    capability: 'chat_dataset',
    fallback: '/datasets/:datasetId/reports',
    label: 'Conversations',
    access: 'authenticated',
    shell: 'app',
  },
  {
    id: 'datasetChatLegacy',
    pattern: '/datasets/:datasetId/chat',
    capability: 'chat_dataset',
    fallback: '/datasets/:datasetId/reports',
    label: 'Conversations',
    access: 'authenticated',
    shell: 'app',
  },
  {
    id: 'datasetConversationLegacy',
    pattern: '/datasets/:datasetId/chat/:conversationId',
    capability: 'chat_dataset',
    fallback: '/datasets/:datasetId/reports',
    label: 'Conversations',
    access: 'authenticated',
    shell: 'app',
  },
  // GET/list pins — PIN_CREATE gates read too on the backend (Admin, Member only).
  {
    id: 'datasetPins',
    pattern: '/datasets/:datasetId/kept-answers',
    capability: 'pin_create',
    fallback: '/datasets/:datasetId/reports',
    label: 'Kept Answers',
    access: 'authenticated',
    shell: 'app',
  },
  {
    id: 'datasetPinsLegacy',
    pattern: '/datasets/:datasetId/pins',
    capability: 'pin_create',
    fallback: '/datasets/:datasetId/reports',
    label: 'Kept Answers',
    access: 'authenticated',
    shell: 'app',
  },
  // GET dashboards — DASHBOARD_VIEW, granted to every role.
  {
    id: 'datasetDashboards',
    pattern: '/datasets/:datasetId/reports',
    capability: 'dashboard_view',
    fallback: '/datasets',
    label: 'Reports',
    access: 'authenticated',
    shell: 'app',
  },
  {
    id: 'datasetDashboardsLegacy',
    pattern: '/datasets/:datasetId/dashboards',
    capability: 'dashboard_view',
    fallback: '/datasets',
    label: 'Reports',
    access: 'authenticated',
    shell: 'app',
  },
  {
    id: 'dashboardDetail',
    pattern: '/datasets/:datasetId/reports/:dashboardId',
    capability: 'dashboard_view',
    fallback: '/datasets',
    label: 'Reports',
    access: 'authenticated',
    shell: 'session-dependent',
  },
  {
    id: 'dashboardDetailLegacy',
    pattern: '/datasets/:datasetId/dashboards/:dashboardId',
    capability: 'dashboard_view',
    fallback: '/datasets',
    label: 'Reports',
    access: 'authenticated',
    shell: 'session-dependent',
  },
  // GET workspace settings (members/invites) — MANAGE_WORKSPACE, Admin only.
  {
    id: 'workspaceSettings',
    pattern: '/workspace/settings',
    capability: 'manage_workspace',
    fallback: '/datasets',
    label: 'Workspace settings',
    access: 'authenticated',
    shell: 'app',
  },
  // Read-only operations pages use VIEW_OPERATIONS; their mutations separately
  // require MANAGE_WORKSPACE at the page and API boundaries.
  {
    id: 'adminJobs',
    pattern: '/admin/jobs',
    capability: 'view_operations',
    fallback: '/datasets',
    label: 'Jobs',
    access: 'authenticated',
    shell: 'app',
  },
  {
    id: 'adminVersions',
    pattern: '/admin/versions',
    capability: 'view_operations',
    fallback: '/datasets',
    label: 'Versions',
    access: 'authenticated',
    shell: 'app',
  },
  // GET widget catalog (admin route) — MANAGE_DATASETS, Admin only.
  {
    id: 'adminWidgetCatalog',
    pattern: '/admin/widget-catalog',
    capability: 'manage_datasets',
    fallback: '/datasets',
    label: 'Widget catalog',
    access: 'authenticated',
    shell: 'app',
  },
  // Design-token smoke page — no product data, no capability, and omitted
  // from production routing by App.tsx's import.meta.env.DEV guard.
  {
    id: 'health',
    pattern: '/health',
    capability: null,
    fallback: '/datasets',
    label: 'Health',
    access: 'internal',
    shell: 'app',
  },
  // UX-007 Slice B — the bare Dataset deep link. Renders no page of its own;
  // it redirects to whatever `resolveDatasetPrimaryDestination` decides the
  // actor's first permitted Dataset route is. `view_dataset` is the floor for
  // seeing a Dataset at all, and every candidate destination requires at least
  // it, so a session that fails here could not reach any of them either.
  {
    id: 'datasetIndex',
    pattern: '/datasets/:datasetId',
    capability: 'view_dataset',
    fallback: '/datasets',
    label: 'Dataset',
    access: 'authenticated',
    shell: 'app',
  },
  // UX-007 Slice C — the authenticated catch-all. Deliberately capability-null:
  // "this page does not exist" is not a permission decision, and gating it
  // would turn an unknown path into a misleading forbidden state for exactly
  // the roles least able to tell the difference.
  {
    id: 'notFound',
    pattern: '*',
    capability: null,
    fallback: '/datasets',
    label: 'Not found',
    access: 'authenticated',
    shell: 'app',
  },
]

const RULE_BY_ID = new Map<RouteId, RouteRule>(ROUTE_RULES.map((rule) => [rule.id, rule]))

/** The rule behind a stable route id. */
export function ruleForId(id: RouteId): RouteRule {
  const rule = RULE_BY_ID.get(id)
  if (rule === undefined) {
    throw new Error(`Unknown route id: ${id}`)
  }
  return rule
}

/**
 * UX-007 Slice A — the typed path builder.
 *
 * Feature code names a destination and supplies its parameters; it never
 * concatenates a product path. Three things this buys, each of which was a
 * real failure in this codebase:
 *
 * - a missing parameter throws HERE instead of emitting
 *   `/datasets/undefined/conversations` for someone to find in production;
 * - values are percent-encoded, so an id can never break out of its segment;
 * - the emitted path is proved by test to round-trip back through
 *   `ruleForPath`, so a builder can never produce something the matcher would
 *   send to Not Found.
 */
export function routePath(id: RouteId, params: Record<string, string> = {}): string {
  const { pattern } = ruleForId(id)
  return pattern
    .split('/')
    .map((segment) => {
      if (!segment.startsWith(':')) return segment
      const name = segment.slice(1)
      const value = params[name]
      if (typeof value !== 'string' || value === '') {
        throw new Error(`routePath('${id}') is missing the '${name}' parameter`)
      }
      return encodeURIComponent(value)
    })
    .join('/')
}

const RULE_BY_PATTERN = new Map<string, RouteRule>(ROUTE_RULES.map((rule) => [rule.pattern, rule]))

/**
 * Exact lookup by a route's own literal pattern (not a real, param-filled
 * path — use `ruleForPath` for that). This is what Sidebar/nav filtering
 * calls: it always knows which pattern it renders a link for, so an exact
 * lookup is both simpler and stricter than fuzzy-matching a pattern string
 * through the path matcher.
 */
export function ruleForPattern(pattern: string): RouteRule | null {
  return RULE_BY_PATTERN.get(pattern) ?? null
}

/**
 * Decides whether a navigation or preload tied to a literal route pattern is
 * allowed. Consumers provide their capability checker but never restate which
 * capability the route requires; that remains owned by `ROUTE_RULES`.
 */
export function isRoutePatternAllowed(
  pattern: string,
  hasCapability: (capability: CapabilityString) => boolean,
): boolean {
  const rule = ruleForPattern(pattern)
  return rule === null || rule.capability === null || hasCapability(rule.capability)
}

function splitPathSegments(path: string): string[] {
  const segments = pathnameOnly(path).split('/')
  if (segments[0] === '') segments.shift()
  // React Router permits optional trailing slashes, but an empty segment in
  // the middle cannot satisfy either a literal or a `:param` segment.
  while (segments.at(-1) === '') segments.pop()
  return segments
}

const PATTERN_SEGMENTS: ReadonlyArray<{ rule: RouteRule; segments: string[] }> = ROUTE_RULES.map(
  (rule) => ({ rule, segments: splitPathSegments(rule.pattern) }),
)

function matchesPattern(
  pathSegments: readonly string[],
  patternSegments: readonly string[],
): boolean {
  if (pathSegments.length !== patternSegments.length) return false
  return patternSegments.every(
    (segment, index) =>
      segment.startsWith(':') || segment.toLowerCase() === pathSegments[index]?.toLowerCase(),
  )
}

function pathnameOnly(path: string): string {
  return path.split(/[?#]/, 1)[0] ?? path
}

function matchingRuleForPath(path: string): RouteRule | null {
  const segments = splitPathSegments(path)
  // Prefer the longest pattern with the fewest `:param` segments — i.e. the
  // most specific static match — so `/admin/jobs` doesn't accidentally match
  // a hypothetical broader `/admin/:section` rule ahead of its own.
  let best: RouteRule | null = null
  let bestScore = -1
  for (const { rule, segments: patternSegments } of PATTERN_SEGMENTS) {
    if (!matchesPattern(segments, patternSegments)) continue
    const staticCount = patternSegments.filter((segment) => !segment.startsWith(':')).length
    if (staticCount > bestScore) {
      best = rule
      bestScore = staticCount
    }
  }
  return best
}

/** The most specific rule matching `path`; unknown authenticated paths resolve
 * to the manifest's catch-all identity rather than becoming identity-less. */
export function ruleForPath(path: string): RouteRule | null {
  return matchingRuleForPath(path) ?? ruleForId('notFound')
}

/**
 * Classifies a browser location without consulting auth state. Unknown paths
 * intentionally stay unknown even though `ruleForPath` retains its Not Found
 * fallback for capability policy consumers.
 */
export function classifyLocation(pathname: string): LocationClassification {
  const rule = matchingRuleForPath(pathname)
  if (rule === null || rule.id === 'notFound') return 'unknown'
  return rule.access
}

export type ShareTokenQuery =
  | { kind: 'absent'; token: null }
  | { kind: 'valid'; token: string }
  | { kind: 'invalid'; token: null }

/**
 * Parses a share link's `share_token` query once for both routing and request
 * selection. Exactly one nonempty value is valid. An empty or duplicated value
 * is `invalid`: the page rejects it without ever falling through to a request
 * that carries no token. A share link opens only for a signed-in member.
 */
export function parseShareTokenQuery(search: string): ShareTokenQuery {
  const values = new URLSearchParams(search).getAll('share_token')
  if (values.length === 0) return { kind: 'absent', token: null }
  if (values.length === 1 && values[0] !== '') {
    return { kind: 'valid', token: values[0] }
  }
  return { kind: 'invalid', token: null }
}

/** Extracts `:param` bindings for `path` against the rule's own pattern. */
function extractParams(path: string, pattern: string): Record<string, string> {
  const pathSegments = splitPathSegments(path)
  const patternSegments = splitPathSegments(pattern)
  const params: Record<string, string> = {}
  patternSegments.forEach((segment, index) => {
    if (segment.startsWith(':')) {
      params[segment.slice(1)] = pathSegments[index] ?? ''
    }
  })
  return params
}

/** Fills `:param` placeholders in `template` from a params map. */
export function interpolatePath(template: string, params: Record<string, string>): string {
  return template
    .split('/')
    .map((segment) => (segment.startsWith(':') ? (params[segment.slice(1)] ?? segment) : segment))
    .join('/')
}

export interface RouteAccessResult {
  allowed: boolean
  /** The rule that decided this. Unknown authenticated paths carry the
   * capability-null `notFound` identity. */
  rule: RouteRule | null
  /** Only set when `allowed` is false: a concrete, interpolated safe
   * destination to offer instead of the denied route. */
  fallbackHref: string | null
}

export function resolveRouteAccess(path: string, state: CapabilityState): RouteAccessResult {
  const rule = ruleForPath(path)
  if (rule === null || rule.capability === null) {
    return { allowed: true, rule, fallbackHref: null }
  }

  if (checkCapability(state, rule.capability)) {
    return { allowed: true, rule, fallbackHref: null }
  }

  const params = extractParams(path, rule.pattern)
  return {
    allowed: false,
    rule,
    fallbackHref: interpolatePath(rule.fallback, params),
  }
}

// ── dataset primary destination (UX-006 Slice C item 1) ────────────────────

export type DatasetPrimaryDestinationKey = 'chat' | 'dashboards' | 'settings'

export interface DatasetPrimaryDestination {
  key: DatasetPrimaryDestinationKey
  /** Concrete `/datasets/:id/...` path, `:datasetId` already filled in. */
  path: string
  /** Verb phrase for accessible names, e.g. "open in chat". */
  verb: string
}

const DATASET_PRIMARY_DESTINATION_VERBS: Record<DatasetPrimaryDestinationKey, string> = {
  chat: 'open conversations',
  dashboards: 'open reports',
  settings: 'open settings',
}

/**
 * Candidate destinations for a dataset row/card's primary click target, in
 * priority order, each one a stable `RouteId` — so both its capability and
 * encoded path come from the route table rather than a second path template.
 * Chat is the default for anyone who can use it (Admin,
 * Member); Dashboards is next because it is the most useful read-only landing
 * a Viewer actually has; Settings (gated only on `view_dataset`, held by
 * every role that can see the datasets list at all) is the universal
 * fallback so this function is never forced to fabricate a destination
 * nobody granted. Per the spec: "never leave Chat as the unconditional row
 * target."
 */
const DATASET_PRIMARY_DESTINATION_CANDIDATES: readonly {
  key: DatasetPrimaryDestinationKey
  id: RouteId
}[] = [
  { key: 'chat', id: 'datasetChat' },
  { key: 'dashboards', id: 'datasetDashboards' },
  { key: 'settings', id: 'datasetSettings' },
]

export function resolveDatasetPrimaryDestination(
  datasetId: string,
  hasCapability: (capability: CapabilityString) => boolean,
  canChatDataset: boolean,
): DatasetPrimaryDestination {
  for (const candidate of DATASET_PRIMARY_DESTINATION_CANDIDATES) {
    if (candidate.key === 'chat' && !canChatDataset) {
      continue
    }
    if (isRoutePatternAllowed(ruleForId(candidate.id).pattern, hasCapability)) {
      return {
        key: candidate.key,
        path: routePath(candidate.id, { datasetId }),
        verb: DATASET_PRIMARY_DESTINATION_VERBS[candidate.key],
      }
    }
  }
  // Unreachable given the current backend matrix (every role that can see a
  // dataset row holds view_dataset, and Settings requires only that) — kept
  // as a safe, non-null fallback rather than a thrown error, consistent with
  // this module's "fail closed on presentation, never crash" stance.
  return {
    key: 'settings',
    path: routePath('datasetSettings', { datasetId }),
    verb: DATASET_PRIMARY_DESTINATION_VERBS.settings,
  }
}
