import { z } from 'zod'

import { authFetch, getActiveWorkspaceId } from '@/lib/auth'

export type WorkspaceRole = 'admin' | 'member' | 'viewer'

export interface WorkspaceSettingsWorkspace {
  id: string
  name: string
  slug: string
  tagging: string
  created_at: string
}

export interface WorkspaceSettingsMember {
  id: string
  email: string
  display_name: string
  role: WorkspaceRole
  joined_at: string
}

export interface WorkspaceSettingsResponse {
  workspace: WorkspaceSettingsWorkspace
  members: WorkspaceSettingsMember[]
}

export interface PendingInvitation {
  id: string
  email: string
  role: WorkspaceRole
  created_at: string
  expires_at: string
}

export interface CreateInvitationInput {
  email: string
  role: WorkspaceRole
  expires_in_days: number
}

export interface CreatedInvitation extends PendingInvitation {
  invite_url: string
}

export class WorkspaceSettingsApiError extends Error {
  status: number
  code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'WorkspaceSettingsApiError'
    this.status = status
    this.code = code
  }
}

export async function getWorkspaceSettings(): Promise<WorkspaceSettingsResponse> {
  const response = await authFetch(`${workspacePath()}/settings`)
  return readJson<WorkspaceSettingsResponse>(response)
}

export async function listPendingInvitations(): Promise<PendingInvitation[]> {
  const response = await authFetch(`${workspacePath()}/invitations`)
  return readJson<PendingInvitation[]>(response)
}

export async function createInvitation(
  input: CreateInvitationInput,
): Promise<CreatedInvitation> {
  const response = await authFetch(`${workspacePath()}/invitations`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(input),
  })
  return readJson<CreatedInvitation>(response)
}

export async function revokeInvitation(invitationId: string): Promise<void> {
  const response = await authFetch(`${workspacePath()}/invitations/${invitationId}`, {
    method: 'DELETE',
  })
  if (!response.ok) {
    await readJson(response)
  }
}

export async function updateWorkspaceMemberRole(
  memberId: string,
  role: WorkspaceRole,
): Promise<WorkspaceSettingsMember> {
  const response = await authFetch(`${workspacePath()}/members/${memberId}`, {
    method: 'PATCH',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ role }),
  })
  return readJson<WorkspaceSettingsMember>(response)
}

export interface AuditLogEntry {
  id: string
  actor_user_id: string | null
  actor_email: string | null
  actor_display_name: string | null
  event_type: string
  target_type: string
  target_id: string
  payload: Record<string, unknown>
  created_at: string
}

export interface AuditLogResponse {
  items: AuditLogEntry[]
  next_before_id: string | null
}

export async function listAuditLog(beforeId?: string): Promise<AuditLogResponse> {
  const params = beforeId ? `?before_id=${beforeId}` : ''
  const response = await authFetch(`${workspacePath()}/audit-log${params}`)
  return readJson<AuditLogResponse>(response)
}

export function getAuditLogExportUrl(): string {
  return `${workspacePath()}/audit-log/export`
}

export async function revokeWorkspaceMember(memberId: string): Promise<void> {
  const response = await authFetch(`${workspacePath()}/members/${memberId}`, {
    method: 'DELETE',
  })
  if (!response.ok) {
    await readJson(response)
  }
}

export async function patchWorkspaceTagging(
  tagging: string,
): Promise<WorkspaceSettingsWorkspace> {
  const response = await authFetch(`${workspacePath()}`, {
    method: 'PATCH',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ tagging }),
  })
  return readJson<WorkspaceSettingsWorkspace>(response)
}

export const ModelProviderKindSchema = z.enum(['openai_compatible', 'bedrock'])
export const ModelProviderAuthModeSchema = z.enum(['api_key', 'none', 'aws_keys', 'aws_role'])
export const ModelProviderLabelSchema = z.enum(['verified', 'passed_check', 'not_verified'])

export const ModelProviderResponseSchema = z.object({
  source: z.enum(['workspace', 'install']),
  locked: z.boolean(),
  kind: ModelProviderKindSchema,
  preset: z.string().nullable(),
  base_url: z.string().nullable(),
  region: z.string().nullable(),
  auth_mode: ModelProviderAuthModeSchema,
  model_id: z.string(),
  reasoning_effort: z.string().nullable(),
  max_output_tokens: z.number().int(),
  strict_tools: z.boolean(),
  cache_points: z.boolean(),
  prices: z.object({
    input_per_mtok: z.number().nullable(),
    cached_input_per_mtok: z.number().nullable(),
    output_per_mtok: z.number().nullable(),
  }),
  has_secret: z.boolean(),
  version: z.number().int().nullable(),
  updated_at: z.string().nullable(),
  updated_by_email: z.string().nullable(),
  label: ModelProviderLabelSchema,
  label_evidence: z.string().nullable(),
  data_flow: z.string(),
})

export type ModelProviderResponse = z.infer<typeof ModelProviderResponseSchema>
export type ModelProviderKind = z.infer<typeof ModelProviderKindSchema>
export type ModelProviderAuthMode = z.infer<typeof ModelProviderAuthModeSchema>
export type ModelProviderLabel = z.infer<typeof ModelProviderLabelSchema>

export const ModelProviderTestResponseSchema = z.object({
  ok: z.boolean(),
  latency_ms: z.number(),
  model_echo: z.string().nullable(),
  tool_called: z.boolean(),
  error: z.string().nullable(),
})

export type ModelProviderTestResponse = z.infer<typeof ModelProviderTestResponseSchema>

export interface ModelProviderPricesInput {
  input_per_mtok: number | null
  cached_input_per_mtok: number | null
  output_per_mtok: number | null
}

export interface ModelProviderAwsKeysInput {
  access_key_id: string
  secret_access_key: string
  session_token: string | null
}

/**
 * Body for PUT and POST /test. Omit `secret` or `aws_keys` to keep the stored
 * credential; `null` clears it; a value sets it.
 */
export interface ModelProviderWriteRequest {
  kind: ModelProviderKind
  preset: string | null
  base_url: string | null
  region: string | null
  auth_mode: ModelProviderAuthMode
  model_id: string
  reasoning_effort: string | null
  max_output_tokens: number
  strict_tools: boolean
  cache_points: boolean
  prices: ModelProviderPricesInput
  secret?: string | null
  aws_keys?: ModelProviderAwsKeysInput | null
}

export async function getModelProvider(): Promise<ModelProviderResponse> {
  const response = await authFetch(`${workspacePath()}/model-provider`)
  return ModelProviderResponseSchema.parse(await readJson<unknown>(response))
}

export async function updateModelProvider(
  body: ModelProviderWriteRequest,
): Promise<ModelProviderResponse> {
  const response = await authFetch(`${workspacePath()}/model-provider`, {
    method: 'PUT',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  })
  return ModelProviderResponseSchema.parse(await readJson<unknown>(response))
}

export async function resetModelProvider(): Promise<ModelProviderResponse> {
  const response = await authFetch(`${workspacePath()}/model-provider`, {
    method: 'DELETE',
  })
  return ModelProviderResponseSchema.parse(await readJson<unknown>(response))
}

export async function testModelProvider(
  body: ModelProviderWriteRequest,
): Promise<ModelProviderTestResponse> {
  const response = await authFetch(`${workspacePath()}/model-provider/test`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  })
  return ModelProviderTestResponseSchema.parse(await readJson<unknown>(response))
}

export const ModelCheckStateSchema = z.enum([
  'queued',
  'running',
  'passed',
  'failed',
  'error',
  'cancelled',
])

export const ModelCheckSummarySchema = z.object({
  id: z.string(),
  state: ModelCheckStateSchema,
  model_id: z.string(),
  config_fingerprint: z.string(),
  verdict: z.string().nullable(),
  reason: z.string().nullable(),
  passed: z.number().int(),
  runs: z.number().int(),
  total_cost: z.number().nullable(),
  median_seconds: z.number().nullable(),
  created_at: z.string(),
  started_at: z.string().nullable(),
  finished_at: z.string().nullable(),
  created_by_email: z.string().nullable(),
  is_current_config: z.boolean(),
})

export const ModelCheckArmSchema = z.object({
  arm: z.enum(['etchbi', 'control']),
  completed: z.boolean(),
  passed_checks: z.array(z.string()),
  failed_checks: z.array(z.string()),
  answer_text: z.string().nullable(),
  seconds: z.number(),
  cost_usd: z.number().nullable(),
  error: z.string().nullable(),
})

export const ModelCheckCaseSchema = z.object({
  case: z.string(),
  failure: z.string().nullable(),
  arms: z.object({
    etchbi: ModelCheckArmSchema,
    control: ModelCheckArmSchema,
  }),
})

export const ModelCheckDetailSchema = ModelCheckSummarySchema.extend({
  cases: z.array(ModelCheckCaseSchema),
})

export const ModelCheckEstimateSchema = z.object({
  cost_usd: z.number().nullable(),
  minutes: z.number(),
  model_id: z.string(),
})

export type ModelCheckState = z.infer<typeof ModelCheckStateSchema>
export type ModelCheckSummary = z.infer<typeof ModelCheckSummarySchema>
export type ModelCheckArm = z.infer<typeof ModelCheckArmSchema>
export type ModelCheckCase = z.infer<typeof ModelCheckCaseSchema>
export type ModelCheckDetail = z.infer<typeof ModelCheckDetailSchema>
export type ModelCheckEstimate = z.infer<typeof ModelCheckEstimateSchema>

function modelChecksPath(): string {
  return `${workspacePath()}/model-provider/checks`
}

export async function getModelCheckEstimate(): Promise<ModelCheckEstimate> {
  const response = await authFetch(`${modelChecksPath()}/estimate`)
  return ModelCheckEstimateSchema.parse(await readJson<unknown>(response))
}

export async function startModelCheck(): Promise<ModelCheckSummary> {
  const response = await authFetch(modelChecksPath(), { method: 'POST' })
  return ModelCheckSummarySchema.parse(await readJson<unknown>(response))
}

export async function listModelChecks(): Promise<ModelCheckSummary[]> {
  const response = await authFetch(modelChecksPath())
  return ModelCheckSummarySchema.array().parse(await readJson<unknown>(response))
}

export async function getModelCheck(checkId: string): Promise<ModelCheckDetail> {
  const response = await authFetch(`${modelChecksPath()}/${encodeURIComponent(checkId)}`)
  return ModelCheckDetailSchema.parse(await readJson<unknown>(response))
}

export async function cancelModelCheck(checkId: string): Promise<ModelCheckSummary> {
  const response = await authFetch(
    `${modelChecksPath()}/${encodeURIComponent(checkId)}/cancel`,
    { method: 'POST' },
  )
  return ModelCheckSummarySchema.parse(await readJson<unknown>(response))
}

function workspacePath(): string {
  return `/api/workspaces/${getActiveWorkspaceId()}`
}

async function readJson<T>(response: Response): Promise<T> {
  const text = await response.text()
  const body = text ? (JSON.parse(text) as unknown) : null

  if (!response.ok) {
    const message =
      typeof body === 'object' &&
      body !== null &&
      'detail' in body &&
      typeof body.detail === 'string'
        ? body.detail
        : `Request failed with status ${response.status}`
    const code =
      typeof body === 'object' &&
      body !== null &&
      'code' in body &&
      typeof body.code === 'string'
        ? body.code
        : `HTTP_${response.status}`

    throw new WorkspaceSettingsApiError(response.status, code, message)
  }

  return body as T
}
