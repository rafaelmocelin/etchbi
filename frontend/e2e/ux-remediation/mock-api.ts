import type { Page, Route } from '@playwright/test'

import sharedCapabilities from '../../../shared/capabilities.json' with { type: 'json' }

export const UX_WORKSPACES = {
  alpha: { id: 'ws-alpha', name: 'Alpha Workspace' },
  beta: { id: 'ws-beta', name: 'Beta Workspace' },
} as const

export type WorkspaceKey = keyof typeof UX_WORKSPACES
export type Role = 'admin' | 'member' | 'viewer' | 'anonymous-share-viewer'
export type FaultName =
  | 'slow'
  | 'offline'
  | 'unauthorized'
  | 'forbidden'
  | 'not-found'
  | 'conflict'
  | 'rate-limited'
  | 'server-error'
  | 'unreadable-success'
  | 'interrupted-sse'

export interface Actor {
  role: Role
  workspace: WorkspaceKey
  email?: string
  /**
   * Per-Dataset CHAT grant, independent of the Workspace `chat_dataset`
   * capability. The server models these separately (`workspace_members.role`
   * vs `dataset_members.can_chat`), so a Member can hold the capability and
   * still be VIEW-only on a given Dataset. Defaults to granted.
   */
  datasetChatGrant?: boolean
}

export interface FaultPlan {
  kind: FaultName
  /** Match a stable URL path fragment, not a production host or database id. */
  path: string
  delayMs?: number
  /** Apply to repeated requests from StrictMode / independent page effects. */
  times?: number
}

export const DATASET_ID = 'dataset-fixture'
export const DASHBOARD_ID = 'dashboard-fixture'
export const PIN_ID = 'pin-dashboard-fixture'
export const PUBLIC_SHARE_TOKEN = 'share-fixture'
export const MATCHING_INVITATION_TOKEN = 'invite-matching-fixture'
export const MISMATCHED_INVITATION_TOKEN = 'invite-mismatch-fixture'
export const NEW_ACCOUNT_INVITATION_TOKEN = 'invite-new-account-fixture'
export const ALREADY_MEMBER_INVITATION_TOKEN = 'invite-already-member-fixture'
export const EXPIRED_INVITATION_TOKEN = 'invite-expired-fixture'
export const REVOKED_INVITATION_TOKEN = 'invite-revoked-fixture'
export const ACCEPTED_INVITATION_TOKEN = 'invite-accepted-fixture'

const PUBLIC_SHARE_FIXTURE = {
  dashboardId: DASHBOARD_ID,
  token: PUBLIC_SHARE_TOKEN,
  workspaceId: UX_WORKSPACES.alpha.id,
} as const

/**
 * Capability sets per role, read straight from `shared/capabilities.json` —
 * the canonical contract that `backend/permissions/resolver.py` owns and that
 * parity tests on both sides hold to its `Capability` enum and `_MATRIX`
 * (UX-006 Slice A item 2). This fixture emulates the server, so it has to send
 * what the server sends: since UX-006 Slice A the session body always carries
 * `role` and an explicit `capabilities` array, and the frontend fails CLOSED
 * when that array is absent. A session mock without it therefore renders the
 * forbidden state on every route — which is exactly how this harness caught
 * the omission rather than silently passing.
 */
const CAPABILITIES_BY_ROLE: Record<string, readonly string[]> = sharedCapabilities.roles

/** UX-004: reverse-lookup a `UX_WORKSPACES` key from its fixture id, for the
 * switch-workspace handler below (the request body only carries the id). */
function workspaceKeyForId(workspaceId: string): WorkspaceKey | null {
  for (const key of Object.keys(UX_WORKSPACES) as WorkspaceKey[]) {
    if (UX_WORKSPACES[key].id === workspaceId) {
      return key
    }
  }
  return null
}

function sessionFor(actor: Actor) {
  const workspace = UX_WORKSPACES[actor.workspace]
  return {
    user_id: `user-${actor.role}`,
    workspace_id: workspace.id,
    workspace_name: workspace.name,
    user_email: actor.email ?? `${actor.role}@ux-remediation.invalid`,
    role: actor.role,
    capabilities: CAPABILITIES_BY_ROLE[actor.role] ?? [],
    capabilities_version: `fixture-${actor.role}`,
  }
}

function invitationFor(token: string | null) {
  const email = token === MATCHING_INVITATION_TOKEN || token === ALREADY_MEMBER_INVITATION_TOKEN
    ? 'member@ux-remediation.invalid'
    : token === MISMATCHED_INVITATION_TOKEN
      ? 'invitee@ux-remediation.invalid'
      : token === NEW_ACCOUNT_INVITATION_TOKEN
        ? 'new-user@ux-remediation.invalid'
      : null
  if (email === null) return null

  return {
    workspace_id: UX_WORKSPACES.beta.id,
    workspace_name: UX_WORKSPACES.beta.name,
    email,
    role: 'member',
    expires_at: '2099-01-01T00:00:00Z',
    account_exists: token !== NEW_ACCOUNT_INVITATION_TOKEN,
  }
}

function terminalInvitationError(token: string | null) {
  if (token === EXPIRED_INVITATION_TOKEN) {
    return { code: 'InvitationExpired', detail: 'Invitation has expired', status: 410 }
  }
  if (token === REVOKED_INVITATION_TOKEN) {
    return { code: 'InvitationRevoked', detail: 'Invitation has been revoked', status: 409 }
  }
  if (token === ACCEPTED_INVITATION_TOKEN) {
    return {
      code: 'InvitationAlreadyAccepted',
      detail: 'Invitation has already been accepted',
      status: 409,
    }
  }
  return null
}

function datasetFor(workspace: WorkspaceKey) {
  return {
    id: DATASET_ID,
    connection_id: `connection-${workspace}`,
    table_name: `${workspace}_orders`,
    schema_name: 'fixture',
    connection_name: `${workspace} warehouse`,
    configurator_state: 'ready',
    row_count: 42,
    has_drift: false,
    is_sample: false,
    column_count: 3,
    column_names: ['id', 'created_at', 'amount'],
    dashboard_count: 0,
    pin_count: 1,
    can_chat: true,
    last_opened_at: null,
  }
}

function connectionFor(workspace: WorkspaceKey) {
  return {
    id: `connection-${workspace}`,
    workspace_id: UX_WORKSPACES[workspace].id,
    name: `${workspace} warehouse`,
    host: `${workspace}.warehouse.internal`,
    port: 5432,
    database_name: 'analytics',
    username: 'etchbi_ro',
    is_sample: false,
    dataset_count: 1,
    dashboard_count: 0,
    last_query_at: null,
    health: 'ok',
    latency_ms: 31,
    checked_at: null,
    server_version: '15.4',
    error_detail: null,
  }
}

/**
 * One live pin on the fixture Dataset. It exists so the Pins library — the
 * destination a Jobs `pin` subject and a palette pin result BOTH resolve to —
 * has an identity of its own to assert. An empty library renders the same
 * chrome whether or not the navigation carried the right Dataset, which is
 * exactly the vacuous assertion this suite is meant to avoid.
 */
function pinFor(workspace: WorkspaceKey) {
  return {
    id: PIN_ID,
    workspace_id: UX_WORKSPACES[workspace].id,
    dataset_id: DATASET_ID,
    conversation_id: null,
    turn_id: null,
    origin: 'manual',
    title: 'Fixture summary',
    original_question: 'How many orders are in this fixture?',
    sql: 'SELECT 1',
    widget_spec: { widget: 'prose', version: 1, markdown: 'Fixture dashboard summary.' },
    prose: null,
    widget_catalog_version: 'fixture-v1',
    skill_version: 'fixture-v1',
    time_reference_mode: 'absolute',
    last_refreshed_at: '2026-01-01T00:00:00Z',
    last_result_rows: [],
    last_refresh_error: null,
    refresh_paused: false,
    soft_deleted_at: null,
    created_at: '2026-01-01T00:00:00Z',
    created_by: 'fixture-author',
    dashboard_count: 0,
  }
}

/**
 * UX-007: the failed jobs whose subjects cover every branch of
 * `subjectDestination` (`src/features/jobs/jobIndex.ts`) the SERVER can reach —
 * see SCOPE below. Shapes follow `AdminJobRecord` / `AdminJobSubject` in
 * `backend/api/routes/admin.py`, including the `id: null` a
 * deleted-or-cross-workspace target produces, so no dead link is ever offered.
 *
 * Two rows share `error_fingerprint`, which is what `detectIncidents` needs to
 * collapse them into one incident — so these journeys also click through the
 * incident-grouped rendering, not just a flat list.
 *
 * SCOPE: `_subject_ref` (`admin.py`) emits only `pin`, `dataset` and
 * `dashboard`. The `connection` and `workspace` members of
 * `AdminJobSubject.type` (`admin.py`) are declared but unproduced — no job kind
 * resolves to either — so this gate covers the three subject kinds the server
 * can actually emit and deliberately does not fabricate the other two. A
 * fixture row for an unproduced kind would have to pair a real `job_type` with
 * a subject the resolver forbids for it, which asserts a contract the server
 * does not have.
 */
function jobsFor(workspace: WorkspaceKey) {
  const failure = {
    status: 'failed',
    started_at: '2026-01-01T00:00:05Z',
    completed_at: '2026-01-01T00:00:35Z',
    run_after: null,
    attempt: 3,
    max_attempts: 3,
    manual_retries: 0,
    error:
      'ConnectionDoesNotExistError: connection to server at '
      + `"${workspace}.warehouse.internal" (10.0.0.4), port 5432 failed`,
    error_code: 'ConnectionDoesNotExistError',
    is_sweep: false,
  }

  return [
    {
      ...failure,
      id: 'job-fixture-pin',
      job_type: 'refresh_pin',
      created_at: '2026-01-01T00:05:00Z',
      error_fingerprint: 'fingerprint-warehouse-unreachable',
      subject: {
        type: 'pin',
        id: PIN_ID,
        label: 'Fixture summary',
        dataset_id: DATASET_ID,
      },
    },
    {
      ...failure,
      id: 'job-fixture-dataset',
      job_type: 'detect_drift',
      created_at: '2026-01-01T00:04:00Z',
      error_fingerprint: 'fingerprint-warehouse-unreachable',
      subject: {
        // A Dataset is its own parent for destination purposes — the backend
        // sets `dataset_id` to the subject id for this type.
        type: 'dataset',
        id: DATASET_ID,
        label: `fixture.${workspace}_orders`,
        dataset_id: DATASET_ID,
      },
    },
    {
      ...failure,
      id: 'job-fixture-dashboard',
      job_type: 'build_dashboard_tile',
      created_at: '2026-01-01T00:03:00Z',
      error_fingerprint: 'fingerprint-tile-build',
      subject: {
        type: 'dashboard',
        id: DASHBOARD_ID,
        label: 'Fixture dashboard',
        dataset_id: DATASET_ID,
      },
    },
    {
      ...failure,
      id: 'job-fixture-deleted',
      job_type: 'refresh_pin',
      created_at: '2026-01-01T00:01:00Z',
      error_fingerprint: 'fingerprint-deleted-target',
      subject: {
        // `_job_subject` drops the id when the target row no longer resolves
        // inside this Workspace, keeping the failure visible without offering
        // a link into nothing.
        type: 'pin',
        id: null,
        label: 'Deleted pin',
        dataset_id: null,
      },
    },
  ]
}

/**
 * `QueueSnapshot` — a live worker, so the page reads as healthy rather than
 * dressing every journey in an unrelated "Worker offline" banner.
 *
 * The heartbeat is FROZEN, but not to this fixture's 2026-01-01 clock, because
 * liveness is not derived from the fixture's clock: `workerHealth`
 * (`src/features/jobs/jobIndex.ts`) compares the heartbeat against the
 * browser's real `Date.now()`, which the page re-reads on a timer. Any frozen
 * PAST instant therefore reads as dead — it would flip the header chip to the
 * dead tone and make `headlineSummary` prefix "Worker offline · " — and its
 * "Worker silent N min" label would grow on every run, which is the opposite
 * of deterministic. A frozen far-future instant is the only value that renders
 * identically forever: `silentForMs` goes negative, the worker stays online,
 * and the label clamps to "Worker 0 s ago". 2099-01-01 is already this
 * fixture's idiom for "further out than wall clock will reach" (see
 * `invitationFor`'s `expires_at`).
 */
const NEVER_STALE_HEARTBEAT = '2099-01-01T00:00:00Z'

function queueSnapshot() {
  return {
    depth: 0,
    running: 0,
    oldest_pending_age_s: null,
    workers: [{ id: 'worker-fixture', last_seen_at: NEVER_STALE_HEARTBEAT, claimed: 0 }],
    worker_online: true,
    last_heartbeat_at: NEVER_STALE_HEARTBEAT,
    checked_at: NEVER_STALE_HEARTBEAT,
  }
}

function datasetDetail(workspace: WorkspaceKey, role: Role, canChat = true) {
  const isAdmin = role === 'admin'
  return {
    ...datasetFor(workspace),
    starter_questions: ['How many orders are in this fixture?'],
    semantic_layer: {},
    schema_version: 'fixture-v1',
    can_view_trace: isAdmin,
    can_edit_semantic_layer: isAdmin,
    can_chat: canChat,
    can_manage_access: isAdmin,
    can_pin: isAdmin,
    dataset_refresh_paused: false,
  }
}

function json(body: unknown, status = 200) {
  return {
    status,
    contentType: 'application/json',
    body: JSON.stringify(body),
  }
}

function faultStatus(kind: FaultName): number | null {
  switch (kind) {
    case 'unauthorized': return 401
    case 'forbidden': return 403
    case 'not-found': return 404
    case 'conflict': return 409
    case 'rate-limited': return 429
    case 'server-error': return 500
    default: return null
  }
}

/**
 * Disposable API boundary for browser tests. It never contacts the Vite proxy,
 * backend, Bedrock, or a seeded database. Faults are applied to one matching
 * request, keeping a test's setup requests deterministic and independent.
 */
export class UxRemediationApi {
  private actor: Actor = { role: 'admin', workspace: 'alpha' }
  private fault: FaultPlan | null = null
  private canonicalReportJourney = false
  private editedPeriod = false
  private readonly unhandledRequests: string[] = []
  private readonly requestPaths: string[] = []
  private readonly deniedRequests: string[] = []

  async install(page: Page): Promise<void> {
    // Anchor at the URL origin: source modules such as src/lib/api/health.ts
    // must never be mistaken for an API request.
    await page.route(/^https?:\/\/[^/]+\/api(?:\/|$)/, async (route) => this.handleApi(route))
    await page.route(/^https?:\/\/[^/]+\/health\/degraded(?:\?.*)?$/, async (route) => {
      await route.fulfill(
        json({
          degraded: false,
          reason: null,
          failure_rate: { degraded: false, reason: null, attempt_count: 0, failure_count: 0 },
          authoring_pool: { degraded: false, availability: 'available', reason: null, pools: [] },
        }),
      )
    })
  }

  setActor(actor: Actor): void {
    this.actor = actor
  }

  enableCanonicalReportJourney(): void {
    this.canonicalReportJourney = true
  }

  enableEditedPeriod(): void {
    this.editedPeriod = true
  }

  setFault(fault: FaultPlan): void {
    this.fault = fault
  }

  clearFault(): void {
    this.fault = null
  }

  getUnhandledRequests(): readonly string[] {
    return this.unhandledRequests
  }

  getRequestPaths(): readonly string[] {
    return this.requestPaths
  }

  /**
   * UX-005: requests the fixture answered with 401/403 since the last clear.
   * A public-share journey asserting "zero surprise denials" needs the actual
   * answered status, not just which paths were attempted.
   */
  getDeniedRequests(): readonly string[] {
    return this.deniedRequests
  }

  clearRequestLog(): void {
    this.requestPaths.length = 0
    this.deniedRequests.length = 0
  }

  private async handleApi(route: Route): Promise<void> {
    const request = route.request()
    const url = new URL(request.url())
    const pathname = url.pathname
    this.requestPaths.push(`${request.method()} ${pathname}`)
    const fault = this.fault
    let unreadableSuccess = false
    if (fault && pathname.includes(fault.path)) {
      const remaining = fault.times ?? 1
      this.fault = remaining > 1 ? { ...fault, times: remaining - 1 } : null
      if (fault.kind === 'offline' || fault.kind === 'interrupted-sse') {
        await route.abort(fault.kind === 'offline' ? 'internetdisconnected' : 'connectionreset')
        return
      }
      if (fault.kind === 'slow') {
        await new Promise((resolve) => setTimeout(resolve, fault.delayMs ?? 300))
      } else if (fault.kind === 'unreadable-success') {
        unreadableSuccess = true
      } else {
        const status = faultStatus(fault.kind)
        if (status !== null) {
          await route.fulfill(json({ detail: `${fault.kind} fixture failure`, code: fault.kind }, status))
          return
        }
      }
    }

    let body: unknown
    if (request.method() === 'POST') {
      try {
        body = request.postDataJSON()
      } catch {
        body = undefined
      }
    }

    const response = this.responseFor(pathname, request.method(), url.searchParams, body)
    const status = response.status ?? 200
    if (status === 401 || status === 403) {
      this.deniedRequests.push(`${status} ${request.method()} ${pathname}`)
    }
    await route.fulfill(
      unreadableSuccess && status >= 200 && status < 300
        ? { ...response, contentType: 'application/json', body: '{' }
        : response,
    )
  }

  private responseFor(pathname: string, method: string, search: URLSearchParams, body?: unknown) {
    const workspace = UX_WORKSPACES[this.actor.workspace]
    const workspaceMatch = pathname.match(/^\/api\/workspaces\/([^/]+)(?:\/(.*))?$/)
    const workspaceId = workspaceMatch?.[1]
    const workspaceResource = workspaceMatch?.[2]
    if (pathname === '/api/setup/status' && method === 'GET') {
      return json({ needs_setup: false })
    }
    if (pathname === '/api/auth/session') {
      return this.actor.role === 'anonymous-share-viewer'
        ? json({ detail: 'Anonymous share viewer' }, 401)
        : json(sessionFor(this.actor))
    }
    if (pathname === '/api/auth/login' && method === 'POST') {
      this.actor = { role: 'member', workspace: 'alpha' }
      return json(sessionFor(this.actor))
    }
    if (pathname === '/api/auth/invitations/accept' && method === 'GET') {
      const terminalError = terminalInvitationError(search.get('token'))
      if (terminalError !== null) {
        return json(
          { code: terminalError.code, detail: terminalError.detail },
          terminalError.status,
        )
      }
      const invitation = invitationFor(search.get('token'))
      return invitation
        ? json(invitation)
        : json({ code: 'InvalidInvitationToken', detail: 'Invitation not found' }, 404)
    }
    if (pathname === '/api/auth/invitations/accept' && method === 'POST') {
      const payload = body as {
        token?: unknown
        password?: unknown
        display_name?: unknown
        existing_account?: unknown
      } | undefined
      const token = typeof payload?.token === 'string' ? payload.token : null
      const invitation = invitationFor(token)
      if (invitation === null) {
        return json({ code: 'InvalidInvitationToken', detail: 'Invitation not found' }, 404)
      }
      if (payload?.password !== 'correct-password') {
        return json({ detail: 'Invalid email or password' }, 401)
      }
      if (invitation.account_exists && payload?.existing_account !== true) {
        return json({ detail: 'Existing account must sign in' }, 400)
      }
      if (!invitation.account_exists && payload?.existing_account === true) {
        return json({ detail: 'Invalid email or password' }, 401)
      }
      if (
        !invitation.account_exists
        && (
          typeof payload?.display_name !== 'string'
          || payload.display_name.trim().length === 0
        )
      ) {
        return json({ detail: 'Display name is required' }, 422)
      }
      this.actor = {
        role: 'member',
        workspace: 'beta',
        email: invitation.email,
      }
      return json(sessionFor(this.actor))
    }
    if (pathname === '/api/auth/invitations/accept-authenticated' && method === 'POST') {
      const token = (body as { token?: unknown } | undefined)?.token
      const invitation = invitationFor(typeof token === 'string' ? token : null)
      if (invitation === null) {
        return json({ code: 'InvalidInvitationToken', detail: 'Invitation not found' }, 404)
      }
      if (sessionFor(this.actor).user_email !== invitation.email) {
        return json(
          { code: 'InvitationEmailMismatch', detail: 'Invitation email does not match' },
          403,
        )
      }
      if (token === ALREADY_MEMBER_INVITATION_TOKEN) {
        return json(
          {
            code: 'InvitationAlreadyMember',
            detail: 'This account already belongs to this Workspace.',
          },
          409,
        )
      }
      this.actor = { ...this.actor, workspace: 'beta' }
      return json(sessionFor(this.actor))
    }
    if (pathname === '/api/rollout-flags' && method === 'GET') {
      return json({
        destructive_lifecycle: false,
        public_share_resolution: false,
        active_workspace_switching: true,
        new_shell: false,
      })
    }
    if (pathname === '/api/auth/logout' && method === 'POST') {
      this.actor = { role: 'anonymous-share-viewer', workspace: this.actor.workspace }
      return { status: 204 }
    }
    // UX-004: the account-area Workspace switcher. Every fixture role sees
    // both fixture Workspaces with its OWN role (this harness has no
    // per-Workspace role matrix — a real backend re-derives role/capabilities
    // from the TARGET Workspace's own membership row, which is exactly what
    // makes switching a meaningful capability change; this fixture only
    // needs to prove the frontend wiring, not restate that backend contract).
    if (pathname === '/api/auth/memberships' && method === 'GET') {
      return json(
        (Object.keys(UX_WORKSPACES) as WorkspaceKey[]).map((key) => ({
          workspace_id: UX_WORKSPACES[key].id,
          workspace_name: UX_WORKSPACES[key].name,
          role: this.actor.role,
          is_current: key === this.actor.workspace,
        })),
      )
    }
    if (pathname === '/api/auth/switch-workspace' && method === 'POST') {
      const targetId = (body as { workspace_id?: unknown } | undefined)?.workspace_id
      const targetKey = typeof targetId === 'string' ? workspaceKeyForId(targetId) : null
      if (targetKey === null) {
        return json({ code: 'workspace_unavailable', detail: 'Workspace not found' }, 404)
      }
      this.actor = { ...this.actor, workspace: targetKey }
      return json(sessionFor(this.actor))
    }
    if (workspaceId && workspaceResource === 'me') {
      return method === 'GET'
        ? json({ workspace_name: workspace.name, user_email: sessionFor(this.actor).user_email })
        : this.unhandled(method, pathname)
    }
    if (workspaceId && workspaceResource === 'datasets') {
      return method === 'GET' ? json([datasetFor(this.actor.workspace)]) : this.unhandled(method, pathname)
    }
    if (workspaceId && workspaceResource === 'dashboards/shared') {
      return method === 'GET' ? json([]) : this.unhandled(method, pathname)
    }
    if (workspaceId && workspaceResource === 'connections') {
      // Deliberately GET-only: the fixture answers the read every role holds
      // (`view_connections`) and leaves creation unhandled, so a Member or
      // Viewer that still managed to reach a management control would show up
      // as an explicit unhandled 501 rather than passing silently.
      return method === 'GET'
        ? json([connectionFor(this.actor.workspace)])
        : this.unhandled(method, pathname)
    }
    if (workspaceId && workspaceResource === `datasets/${DATASET_ID}`) {
      return method === 'GET'
        ? json(
            datasetDetail(
              this.actor.workspace,
              this.actor.role,
              this.actor.datasetChatGrant !== false,
            ),
          )
        : this.unhandled(method, pathname)
    }
    if (pathname.endsWith(`/datasets/${DATASET_ID}/drift`)) {
      return method === 'GET'
        ? json({ additive: [], modifying: [], destructive: [] })
        : this.unhandled(method, pathname)
    }
    if (pathname.endsWith(`/datasets/${DATASET_ID}/conversations`)) {
      return method === 'POST' ? json({ id: 'conversation-alpha' }) : method === 'GET' ? json([]) : this.unhandled(method, pathname)
    }
    const conversationMatch = workspaceResource?.match(
      /^conversations\/([^/]+)(?:\/(.*))?$/,
    )
    if (workspaceId && conversationMatch) {
      const conversationId = conversationMatch[1]
      const suffix = conversationMatch[2] ?? ''
      if (suffix === '' && method === 'GET') {
        return json({
          id: conversationId,
          title: null,
          created_at: '2026-01-01T00:00:00Z',
          soft_deleted_at: null,
          turns: [],
        })
      }
      if (suffix === 'canvas' && method === 'GET') {
        return json({ detail: 'No canvas' }, 404)
      }
    }
    if (pathname.endsWith('/kept-answers')) {
      return method === 'GET'
        ? json({
            items: [{ kind: 'visual', pin: pinFor(this.actor.workspace) }],
            next_cursor: null,
            total_count: 1,
            limit: 50,
          })
        : this.unhandled(method, pathname)
    }
    if (pathname.endsWith(`/datasets/${DATASET_ID}/pins`)) {
      return method === 'GET'
        ? json([pinFor(this.actor.workspace)])
        : this.unhandled(method, pathname)
    }
    const pinDetailMatch = pathname.match(
      /^\/api\/workspaces\/[^/]+\/pins\/([^/]+)\/(versions|dependencies|verification)$/,
    )
    if (pinDetailMatch && method === 'GET') {
      if (pinDetailMatch[1] !== PIN_ID) return json({ detail: 'Kept Answer not found.' }, 404)
      if (pinDetailMatch[2] === 'versions' || pinDetailMatch[2] === 'dependencies') {
        return json([])
      }
      return json({
        pin_id: PIN_ID,
        version_id: 'pin-version-fixture',
        version: 1,
        question: 'How many orders are in this fixture?',
        sql: 'SELECT 1',
        analysis_contract: null,
        contract_validation: null,
        semantic_layer_version: null,
        current_semantic_layer_version: 'fixture-v1',
        semantic_version_matches: false,
        evidence_fingerprint: null,
        accepted_paraphrases: [],
        blocking_reasons: ['This Kept Answer has no current analysis contract.'],
      })
    }
    if (pathname.endsWith(`/datasets/${DATASET_ID}/dashboards`)) {
      return method === 'GET'
        ? json(this.canonicalReportJourney ? [this.dashboardFor(workspaceId ?? UX_WORKSPACES.alpha.id, false)] : [])
        : this.unhandled(method, pathname)
    }
    // UX-007: the operations surfaces a Jobs subject link is clicked FROM.
    // Both are VIEW_OPERATIONS on the server, so a non-Admin never gets here —
    // `ProtectedRoute` denies `/admin/jobs` before a request is made, which
    // the Member journey above asserts.
    if (workspaceId && workspaceResource === 'admin/jobs') {
      return method === 'GET' ? json(jobsFor(this.actor.workspace)) : this.unhandled(method, pathname)
    }
    if (workspaceId && workspaceResource === 'admin/queue') {
      return method === 'GET' ? json(queueSnapshot()) : this.unhandled(method, pathname)
    }
    const pinRefreshMatch = pathname.match(
      /^\/api\/workspaces\/([^/]+)\/pins\/([^/]+)\/refresh$/,
    )
    if (pinRefreshMatch) {
      if (method !== 'POST') return this.unhandled(method, pathname)
      if (this.actor.role !== 'admin' && this.actor.role !== 'member') {
        return json({ detail: 'Pin refresh is forbidden.' }, 403)
      }
      return json({ job_id: `refresh-${pinRefreshMatch[2]}` })
    }
    // UX-005: the derived reads a public share legitimately needs — declared
    // filter values, and the tile data those filters produce. Both must work
    // with the token alone; a share that renders but cannot use its own
    // controls is the incomplete anonymous surface the finding describes.
    const filterValuesMatch = pathname.match(
      /^\/api\/workspaces\/([^/]+)\/dashboards\/([^/]+)\/filter-values$/,
    )
    if (filterValuesMatch) {
      if (method !== 'GET') return this.unhandled(method, pathname)
      if (this.actor.role === 'anonymous-share-viewer') {
        return json({ detail: 'Missing auth context' }, 401)
      }
      const column = search.get('column')
      if (column !== 'region') {
        // Undeclared columns collapse to the same non-enumerating denial the
        // server uses, rather than echoing back which column was rejected.
        return json({ detail: 'Dashboard not found' }, 404)
      }
      return json({ column, values: ['EMEA', 'AMER'], truncated: false })
    }

    const tileDataMatch = pathname.match(
      /^\/api\/workspaces\/([^/]+)\/dashboards\/([^/]+)\/tiles\/([^/]+)\/data$/,
    )
    if (tileDataMatch) {
      if (method !== 'GET') return this.unhandled(method, pathname)
      if (this.actor.role === 'anonymous-share-viewer') {
        return json({ detail: 'Missing auth context' }, 401)
      }
      if (this.editedPeriod) {
        const august = search.get('date_range') === '2026-08-01:2026-08-31'
        return json({
          widget_spec: {
            widget: 'prose', version: 1,
            markdown: august ? 'North Hub signups 4,989.' : 'North Hub signups 4,091.',
          },
          period_applies: true,
          date_range_status: 'applied',
          applied_columns: [],
          not_affected_columns: [],
        })
      }
      const region = search.getAll('filters').find((entry) => entry.startsWith('region:'))
      const label = region ? region.split(':')[1] : 'all regions'
      return json({
        widget_spec: {
          widget: 'prose',
          version: 1,
          markdown: `Fixture dashboard summary for ${label}.`,
        },
        applied_columns: region ? ['region'] : [],
        not_affected_columns: [],
      })
    }

    // These historical UX checks exercise the direct report viewer and its
    // Arrange fallback when Dataset chat authoring is unavailable.
    if (/^\/api\/workspaces\/[^/]+\/dashboards\/[^/]+\/conversation$/.test(pathname)) {
      return method === 'POST'
        ? this.canonicalReportJourney
          ? json({ conversation_id: 'conversation-alpha' })
          : json({ detail: 'Dataset chat access is unavailable.' }, 403)
        : this.unhandled(method, pathname)
    }

    const dashboardMatch = pathname.match(/^\/api\/workspaces\/([^/]+)\/dashboards\/([^/]+)$/)
    if (dashboardMatch) {
      if (method !== 'GET') return this.unhandled(method, pathname)
      const [, requestedWorkspaceId, requestedDashboardId] = dashboardMatch
      const shareToken = search.get('share_token')
      const hasValidShare =
        shareToken === PUBLIC_SHARE_FIXTURE.token
        && requestedDashboardId === PUBLIC_SHARE_FIXTURE.dashboardId

      // A share token never replaces a session (ADR 0011, amended 2026-10-01;
      // `_require_dashboard_read_user_id`): with no session the route answers
      // 401 before it looks at the token, exactly like any other report read.
      if (this.actor.role === 'anonymous-share-viewer') {
        return json({ detail: 'Missing auth context' }, 401)
      }
      // Bad, revoked, expired and wrong-dashboard tokens all collapse to the
      // same non-enumerating 404.
      if (shareToken && !hasValidShare) {
        return json({ detail: 'Dashboard not found' }, 404)
      }
      if (requestedDashboardId !== DASHBOARD_ID) {
        return json({ detail: 'Dashboard was not found.' }, 404)
      }
      return json(
        this.dashboardFor(
          hasValidShare ? PUBLIC_SHARE_FIXTURE.workspaceId : requestedWorkspaceId,
          hasValidShare,
        ),
      )
    }
    if (pathname.includes('/messages')) {
      return method === 'POST'
        ? { status: 200, contentType: 'text/event-stream', body: 'event: done\ndata: {}\n\n' }
        : this.unhandled(method, pathname)
    }
    return this.unhandled(method, pathname)
  }

  private dashboardFor(workspaceId: string, shared: boolean) {
    const canEdit = !shared && (this.actor.role === 'admin' || this.actor.role === 'member')
    return {
      id: DASHBOARD_ID,
      workspace_id: workspaceId,
      dataset_id: DATASET_ID,
      title: shared ? 'Public fixture dashboard' : 'Fixture dashboard',
      visibility: shared ? 'workspace' : 'private',
      layout: [
        {
          i: 'pin-dashboard-fixture',
          x: 0,
          y: 0,
          w: 6,
          h: 4,
          pin_unavailable: false,
          pin_title: 'Fixture summary',
          pin_result_columns: [],
          widget_spec: {
            widget: 'prose',
            version: 1,
            markdown: this.editedPeriod ? 'North Hub signups 4,989.' : 'Fixture dashboard summary.',
          },
          ...(this.editedPeriod ? {
            period_applies: true,
            period_default: { kind: 'fixed', start: '2026-08-01', end: '2026-09-01' },
          } : {}),
          refresh_status: 'ok',
          last_refreshed_at: null,
          last_refresh_error: null,
          drift_status: [],
          widget_override: null,
        },
      ],
      version: 1,
      soft_deleted_at: null,
      created_at: '2026-01-01T00:00:00Z',
      created_by: 'fixture-author',
      can_edit: canEdit,
      can_manage_sharing: !shared && this.actor.role === 'admin',
      latest_data_date: null,
      // UX-005: a public share must be able to USE the controls it declares.
      controls: shared
        ? {
            version: 1,
            filters: [{ column: 'region', kind: 'required_single', depends_on: null }],
            date_preset: null,
            parameters: [],
          }
        : this.editedPeriod
          ? {
              version: 1,
              filters: [],
              period: { kind: 'fixed', start: '2026-07-01', end: '2026-08-01' },
            }
          : null,
      saved_view: null,
      pending_sections: [],
      authoring: null,
    }
  }

  private unhandled(method: string, pathname: string) {
    this.unhandledRequests.push(`${method} ${pathname}`)
    return json(
      { detail: `Unhandled UX-remediation mock request: ${method} ${pathname}` },
      501,
    )
  }
}

export async function installUxRemediationApi(page: Page): Promise<UxRemediationApi> {
  const api = new UxRemediationApi()
  await api.install(page)
  return api
}
