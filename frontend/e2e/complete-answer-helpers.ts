import { expect, type Page } from '@playwright/test'

/**
 * Shared helpers for the complete-answer browser acceptance specs.
 *
 * Every identity here is structural: turn ids, operation ids and dashboard ids
 * come from the API. Chart and report titles are model-written, so nothing in
 * this module asserts on them.
 */

export interface ConversationTurn {
  id: string
  role: string
  content: string | null
  state: string
  operation_ids: string[]
  visuals: Array<{ id: string; title?: string }> | null
  kept_answer_id: string | null
  kept_visual_ids: string[]
}

export interface DashboardOperation {
  id: string
  op_type: string
  status: string
  summary: string
  undoable: boolean
  undone_at: string | null
}

export interface LayoutItem {
  i: string
  x: number
  y: number
  w: number
  h: number
  pin_result_columns?: string[]
  pin_original_question?: string | null
  widget_spec?: unknown
  [key: string]: unknown
}

export interface ReportDetail {
  id: string
  layout: LayoutItem[]
  controls: unknown
}

export interface SseEvent {
  name: string
  data: Record<string, unknown>
}

export const BUILD_PROMPT =
  'Build a report for July 2026 with one view: total signups, excluding manual rows. Name it Complete Answer Baseline.'
export const ADD_BOTH_PROMPT = 'Add all visuals from this answer to the report'
export const ADD_BOTH_RECEIPT = 'Added 2 views'

export function acceptanceEnv() {
  const workspaceId = process.env.ETCHBI_ACCEPTANCE_WORKSPACE_ID
  const datasetId = process.env.ETCHBI_ACCEPTANCE_DATASET_ID
  const conversationId = process.env.ETCHBI_ACCEPTANCE_CONVERSATION_ID
  const evidenceDir = process.env.ETCHBI_ACCEPTANCE_EVIDENCE_DIR
  if (!workspaceId || !datasetId || !conversationId || !evidenceDir) {
    throw new Error('Acceptance workspace, dataset, conversation, and evidence path are required')
  }
  return { workspaceId, datasetId, conversationId, evidenceDir }
}

export function apiPath(workspaceId: string, suffix: string) {
  return `/api/workspaces/${workspaceId}${suffix}`
}

/** Parses an SSE body into named events. Keeps raw text when JSON fails. */
export function parseEvents(sse: string): SseEvent[] {
  return sse.split(/\r?\n\r?\n/).flatMap((block) => {
    const name = block.match(/^event:\s*(.+)$/m)?.[1]?.trim()
    const data = block.match(/^data:\s*(.+)$/m)?.[1]
    if (!name || !data) return []
    try {
      return [{ name, data: JSON.parse(data) as Record<string, unknown> }]
    } catch {
      return [{ name, data: { raw: data } }]
    }
  })
}

/** Closes an open visual menu and proves it is gone, so later locators are not aria-hidden. */
export async function closeVisualMenu(page: Page) {
  await page.keyboard.press('Escape')
  await expect(page.getByRole('menu')).toHaveCount(0)
}

export async function signIn(page: Page) {
  expect((await page.request.get('/api/auth/session')).status()).toBe(401)
  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.ETCHBI_E2E_EMAIL ?? '')
  await page.getByLabel('Password').fill(process.env.ETCHBI_E2E_PASSWORD ?? '')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await page.waitForURL(/\/datasets/)
}

export async function getJson<T>(page: Page, url: string): Promise<T> {
  const response = await page.request.get(url)
  expect(response.status(), `GET ${url}`).toBe(200)
  return (await response.json()) as T
}

export async function loadTurns(page: Page, workspaceId: string, conversationId: string) {
  const body = await getJson<{ turns: ConversationTurn[] }>(
    page,
    apiPath(workspaceId, `/conversations/${conversationId}`),
  )
  return body.turns
}

export async function loadOperations(page: Page, workspaceId: string, dashboardId: string) {
  const body = await getJson<{ items: DashboardOperation[] }>(
    page,
    apiPath(workspaceId, `/dashboards/${dashboardId}/operations?limit=200`),
  )
  return body.items
}

export async function loadReport(page: Page, workspaceId: string, dashboardId: string) {
  return getJson<ReportDetail>(page, apiPath(workspaceId, `/dashboards/${dashboardId}`))
}

/** The dashboard that owns this operation: the one whose timeline contains it. */
export async function findOwningDashboard(
  page: Page,
  workspaceId: string,
  datasetId: string,
  operationId: string,
) {
  const dashboards = await getJson<Array<{ id: string; title: string }>>(
    page,
    apiPath(workspaceId, `/datasets/${datasetId}/dashboards`),
  )
  const owners: Array<{ id: string; title: string }> = []
  for (const dashboard of dashboards) {
    const operations = await loadOperations(page, workspaceId, dashboard.id)
    if (operations.some((operation) => operation.id === operationId)) owners.push(dashboard)
  }
  expect(owners, `exactly one dashboard should own operation ${operationId}`).toHaveLength(1)
  return owners[0]!
}

/**
 * The assistant turn answering the user turn with this content, created after
 * the snapshot of known turn ids. Returns it only once it has completed.
 */
export async function awaitCompletedAssistant(
  page: Page,
  workspaceId: string,
  conversationId: string,
  userContent: string,
  knownTurnIds: ReadonlySet<string>,
  timeout = 240_000,
): Promise<{ user: ConversationTurn; assistant: ConversationTurn }> {
  let found: { user: ConversationTurn; assistant: ConversationTurn } | undefined
  await expect
    .poll(
      async () => {
        const turns = await loadTurns(page, workspaceId, conversationId)
        const userIndex = turns.findIndex(
          (turn) => !knownTurnIds.has(turn.id) && turn.role === 'user' && turn.content === userContent,
        )
        if (userIndex < 0) return ''
        const assistant = turns.slice(userIndex + 1).find((turn) => turn.role === 'assistant')
        if (!assistant || assistant.state !== 'complete') return ''
        found = { user: turns[userIndex]!, assistant }
        return assistant.id
      },
      { timeout, intervals: [1000, 2000, 5000] },
    )
    .not.toBe('')
  return found!
}

/** Layout snapshot of one view: everything the view itself owns, nothing refreshed. */
export function viewSnapshot(item: LayoutItem) {
  return {
    i: item.i,
    x: item.x,
    y: item.y,
    w: item.w,
    h: item.h,
    pin_result_columns: item.pin_result_columns ?? [],
    pin_original_question: item.pin_original_question ?? null,
    widget_spec: item.widget_spec ?? null,
  }
}

/** Added views in placed order: top to bottom, then left to right. */
export function placedOrder(items: LayoutItem[]) {
  return [...items].sort((a, b) => a.y - b.y || a.x - b.x)
}

/** Each added view's tile data as text, in the same order as `added`. */
export async function loadViewDataTexts(
  page: Page,
  workspaceId: string,
  reportId: string,
  added: LayoutItem[],
): Promise<string[]> {
  const texts: string[] = []
  for (const item of added) {
    const response = await page.request.get(apiPath(workspaceId, `/dashboards/${reportId}/tiles/${item.i}/data`))
    expect(response.status(), `tile ${item.i} data`).toBe(200)
    texts.push(await response.text())
  }
  return texts
}

/**
 * Structural checks that the two added views are the daily and the monthly
 * source visuals, in placed order. Checked on the views' own data: the daily
 * series covers the Report's July period (not August), and the monthly
 * comparison carries signups. Titles are model-written and are not checked.
 */
export function expectAddedViewsInSourceOrder(added: LayoutItem[], dataTexts: string[]) {
  expect(added, 'Add both must place exactly two new views').toHaveLength(2)
  const [daily, monthly] = added
  expect(daily!.i).not.toBe(monthly!.i)
  expect(daily!.pin_result_columns?.join(' ') ?? '', 'first view is the daily series').toMatch(/day|date/i)
  expect(dataTexts[0], 'daily view covers the full Report period (July)').toContain('2026-07-31')
  // Only row dates count: the response's period end (2026-08-01, exclusive) is not a row.
  expect(dataTexts[0], 'daily view has no August rows').not.toMatch(/"(?:x|date)":\s*"2026-08-\d\d"/)
  expect(dataTexts[1], 'second view is the monthly comparison with signups').toMatch(/signup/i)
}
