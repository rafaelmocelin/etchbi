/**
 * Pure logic for the workspace Model section (ADR 0027, MP-5b).
 *
 * Presets and their defaults, which fields show, client validation (mirroring
 * the server's mechanical checks in backend/api/routes/model_provider.py), the
 * secret states (keep, replace, remove), payload building, and label copy. No
 * React here: the page and dialog only render what this module decides.
 */
import type {
  ModelProviderAuthMode,
  ModelProviderKind,
  ModelProviderLabel,
  ModelProviderResponse,
  ModelProviderWriteRequest,
} from '@/features/workspace-settings/api'

export const LOCKED_MODEL_MESSAGE =
  "This install's administrator has fixed the model; it can't be changed here."

export type PresetId =
  | 'openai'
  | 'anthropic'
  | 'gemini'
  | 'azure_openai'
  | 'openrouter'
  | 'opper'
  | 'ollama'
  | 'vllm'
  | 'bedrock'
  | 'custom'

export interface ModelPreset {
  id: PresetId
  label: string
  kind: ModelProviderKind
  /** Empty string means the field starts blank. */
  baseUrl: string
  baseUrlHint: string | null
  authMode: ModelProviderAuthMode
  region: string
  strictTools: boolean
  cachePoints: boolean
}

export const MODEL_PRESETS: readonly ModelPreset[] = [
  {
    id: 'openai',
    label: 'OpenAI',
    kind: 'openai_compatible',
    baseUrl: 'https://api.openai.com/v1',
    baseUrlHint: null,
    authMode: 'api_key',
    region: '',
    strictTools: true,
    cachePoints: false,
  },
  {
    id: 'anthropic',
    label: 'Anthropic (Claude)',
    kind: 'openai_compatible',
    baseUrl: 'https://api.anthropic.com/v1',
    baseUrlHint:
      'Anthropic’s OpenAI-compatible /chat/completions endpoint. ' +
      'Anthropic ignores strict tool schemas here. EtchBI does not use the Messages API or native prompt caching.',
    authMode: 'api_key',
    region: '',
    strictTools: false,
    cachePoints: false,
  },
  {
    id: 'gemini',
    label: 'Google Gemini',
    kind: 'openai_compatible',
    baseUrl: 'https://generativelanguage.googleapis.com/v1beta/openai',
    baseUrlHint: 'Google’s OpenAI-compatible /chat/completions endpoint.',
    authMode: 'api_key',
    region: '',
    strictTools: false,
    cachePoints: false,
  },
  {
    id: 'azure_openai',
    label: 'Azure OpenAI',
    kind: 'openai_compatible',
    baseUrl: '',
    baseUrlHint: 'https://<resource>.openai.azure.com/openai/v1',
    authMode: 'api_key',
    region: '',
    strictTools: true,
    cachePoints: false,
  },
  {
    id: 'openrouter',
    label: 'OpenRouter',
    kind: 'openai_compatible',
    baseUrl: 'https://openrouter.ai/api/v1',
    baseUrlHint: null,
    authMode: 'api_key',
    region: '',
    strictTools: true,
    cachePoints: false,
  },
  {
    id: 'opper',
    label: 'Opper',
    kind: 'openai_compatible',
    baseUrl: '',
    baseUrlHint: null,
    authMode: 'api_key',
    region: '',
    strictTools: true,
    cachePoints: false,
  },
  {
    id: 'ollama',
    label: 'Ollama',
    kind: 'openai_compatible',
    baseUrl: 'http://localhost:11434/v1',
    baseUrlHint: null,
    authMode: 'none',
    region: '',
    strictTools: false,
    cachePoints: false,
  },
  {
    id: 'vllm',
    label: 'vLLM',
    kind: 'openai_compatible',
    baseUrl: 'http://localhost:8000/v1',
    baseUrlHint: null,
    authMode: 'none',
    region: '',
    strictTools: false,
    cachePoints: false,
  },
  {
    id: 'bedrock',
    label: 'Amazon Bedrock',
    kind: 'bedrock',
    baseUrl: '',
    baseUrlHint: null,
    authMode: 'aws_role',
    region: 'us-east-1',
    strictTools: true,
    cachePoints: true,
  },
  {
    id: 'custom',
    label: 'Custom OpenAI-compatible',
    kind: 'openai_compatible',
    baseUrl: '',
    baseUrlHint: null,
    authMode: 'api_key',
    region: '',
    strictTools: true,
    cachePoints: false,
  },
]

export function presetById(id: PresetId): ModelPreset {
  const preset = MODEL_PRESETS.find((candidate) => candidate.id === id)
  if (!preset) throw new Error(`Unknown model preset: ${id}`)
  return preset
}

export type SecretAction = 'keep' | 'replace' | 'remove'

/** '' means "not set": the request sends null. */
export type ReasoningEffortChoice = '' | 'none' | 'low' | 'medium' | 'high' | 'xhigh' | 'max'

export const REASONING_EFFORT_OPTIONS: readonly { value: ReasoningEffortChoice; label: string }[] = [
  { value: '', label: 'Not set' },
  { value: 'none', label: 'None' },
  { value: 'low', label: 'Low' },
  { value: 'medium', label: 'Medium' },
  { value: 'high', label: 'High' },
  { value: 'xhigh', label: 'Extra high' },
  { value: 'max', label: 'Max' },
]

export const AUTH_MODE_OPTIONS_BY_KIND: Record<
  ModelProviderKind,
  readonly { value: ModelProviderAuthMode; label: string }[]
> = {
  openai_compatible: [
    { value: 'api_key', label: 'API key' },
    { value: 'none', label: 'None' },
  ],
  bedrock: [
    { value: 'aws_role', label: 'AWS role or environment credentials' },
    { value: 'aws_keys', label: 'AWS access keys' },
  ],
}

export interface ModelProviderFormValues {
  presetId: PresetId
  baseUrl: string
  region: string
  authMode: ModelProviderAuthMode
  secretAction: SecretAction
  apiKey: string
  awsAccessKeyId: string
  awsSecretAccessKey: string
  awsSessionToken: string
  modelId: string
  reasoningEffort: ReasoningEffortChoice
  maxOutputTokens: string
  strictTools: boolean
  cachePoints: boolean
  priceInput: string
  priceCachedInput: string
  priceOutput: string
}

export type ModelProviderFormField =
  | 'baseUrl'
  | 'region'
  | 'modelId'
  | 'maxOutputTokens'
  | 'priceInput'
  | 'priceCachedInput'
  | 'priceOutput'
  | 'apiKey'
  | 'awsAccessKeyId'
  | 'awsSecretAccessKey'

export type ModelProviderFormErrors = Partial<Record<ModelProviderFormField, string>>

export const DEFAULT_MAX_OUTPUT_TOKENS = '32768'

export function kindForPreset(presetId: PresetId): ModelProviderKind {
  return presetById(presetId).kind
}

export function needsSecret(authMode: ModelProviderAuthMode): boolean {
  return authMode === 'api_key' || authMode === 'aws_keys'
}

/** The auth mode a kind uses when it takes no key. */
function noSecretAuthMode(kind: ModelProviderKind): ModelProviderAuthMode {
  return kind === 'bedrock' ? 'aws_role' : 'none'
}

/** Maps a loaded config back to the preset the form should show. */
export function presetIdFor(response: ModelProviderResponse): PresetId {
  if (response.kind === 'bedrock') return 'bedrock'
  const match = MODEL_PRESETS.find(
    (preset) => preset.kind === 'openai_compatible' && preset.id === response.preset,
  )
  return match ? match.id : 'custom'
}

export function formFromResponse(response: ModelProviderResponse): ModelProviderFormValues {
  return {
    presetId: presetIdFor(response),
    baseUrl: response.base_url ?? '',
    region: response.region ?? '',
    authMode: response.auth_mode,
    secretAction: response.source === 'workspace' && response.has_secret ? 'keep' : 'replace',
    apiKey: '',
    awsAccessKeyId: '',
    awsSecretAccessKey: '',
    awsSessionToken: '',
    modelId: response.model_id,
    reasoningEffort: (response.reasoning_effort ?? '') as ReasoningEffortChoice,
    maxOutputTokens: String(response.max_output_tokens),
    strictTools: response.strict_tools,
    cachePoints: response.cache_points,
    priceInput: formatPrice(response.prices.input_per_mtok),
    priceCachedInput: formatPrice(response.prices.cached_input_per_mtok),
    priceOutput: formatPrice(response.prices.output_per_mtok),
  }
}

function formatPrice(value: number | null): string {
  return value === null ? '' : String(value)
}

/** A blank form for a preset, before the first load. */
export function formForPreset(presetId: PresetId): ModelProviderFormValues {
  const preset = presetById(presetId)
  return {
    presetId,
    baseUrl: preset.baseUrl,
    region: preset.region,
    authMode: preset.authMode,
    secretAction: 'replace',
    apiKey: '',
    awsAccessKeyId: '',
    awsSecretAccessKey: '',
    awsSessionToken: '',
    modelId: '',
    reasoningEffort: '',
    maxOutputTokens: DEFAULT_MAX_OUTPUT_TOKENS,
    strictTools: preset.strictTools,
    cachePoints: preset.cachePoints,
    priceInput: '',
    priceCachedInput: '',
    priceOutput: '',
  }
}

// --- Field visibility -------------------------------------------------------

export interface ModelFieldVisibility {
  baseUrl: boolean
  baseUrlHint: string | null
  region: boolean
  reasoningEffort: boolean
  strictTools: boolean
  cachePoints: boolean
  /** The secret row: an API key or AWS keys, or a saved key that can be replaced or removed. */
  secretRow: boolean
  apiKeyInput: boolean
  awsKeysInputs: boolean
}

export function fieldVisibility(form: ModelProviderFormValues): ModelFieldVisibility {
  const preset = presetById(form.presetId)
  const isBedrock = preset.kind === 'bedrock'
  return {
    baseUrl: !isBedrock,
    baseUrlHint: isBedrock ? null : preset.baseUrlHint,
    region: isBedrock,
    reasoningEffort: !isBedrock,
    strictTools: !isBedrock,
    cachePoints: isBedrock,
    secretRow: needsSecret(form.authMode),
    apiKeyInput: !isBedrock && form.authMode === 'api_key',
    awsKeysInputs: isBedrock && form.authMode === 'aws_keys',
  }
}

// --- Secret state -----------------------------------------------------------

function trimmedOrNull(value: string): string | null {
  const trimmed = value.trim()
  return trimmed === '' ? null : trimmed
}

/** The base URL the request would send: null for Bedrock, trimmed or null otherwise. */
function effectiveBaseUrl(form: ModelProviderFormValues): string | null {
  return kindForPreset(form.presetId) === 'bedrock' ? null : trimmedOrNull(form.baseUrl)
}

/**
 * A stored secret is reused only when the kind, auth mode and base URL are
 * unchanged, the same rule the server applies.
 */
export function canKeepSecret(
  form: ModelProviderFormValues,
  loaded: ModelProviderResponse | null,
): boolean {
  // The install default's key belongs to the install, not this workspace.
  if (!loaded || loaded.source !== 'workspace' || !loaded.has_secret) return false
  return (
    kindForPreset(form.presetId) === loaded.kind &&
    form.authMode === loaded.auth_mode &&
    effectiveBaseUrl(form) === trimmedOrNull(loaded.base_url ?? '')
  )
}

export type SecretView =
  /** The auth mode takes no key; nothing is shown. */
  | { state: 'not_needed' }
  /** A key is stored and will be kept on save. */
  | { state: 'saved' }
  /** A key must be entered. `message` explains why a stored key was not kept. */
  | { state: 'enter'; message: string | null; canKeepSaved: boolean }

/** What the secret row shows, given the form and the loaded config. */
export function secretView(
  form: ModelProviderFormValues,
  loaded: ModelProviderResponse | null,
): SecretView {
  if (!needsSecret(form.authMode)) return { state: 'not_needed' }
  const keepable = canKeepSecret(form, loaded)
  if (keepable && form.secretAction === 'keep') return { state: 'saved' }
  const hadStoredKey = loaded?.source === 'workspace' && loaded.has_secret
  const message =
    hadStoredKey && !keepable
      ? 'The endpoint or auth mode changed, so the saved key was not kept. Enter the key again.'
      : null
  return { state: 'enter', message, canKeepSaved: keepable }
}

/** The effective secret action for a payload. `none` means the auth mode takes no key. */
export function effectiveSecretAction(
  form: ModelProviderFormValues,
  loaded: ModelProviderResponse | null,
): 'keep' | 'replace' | 'none' {
  if (!needsSecret(form.authMode)) return 'none'
  return canKeepSecret(form, loaded) && form.secretAction === 'keep' ? 'keep' : 'replace'
}

/** True when saving clears a key this workspace has saved (the new auth mode takes none). */
export function removesSavedKey(
  form: ModelProviderFormValues,
  loaded: ModelProviderResponse | null,
): boolean {
  return loaded?.source === 'workspace' && loaded.has_secret && !needsSecret(form.authMode)
}

/** Switches auth mode and resolves the secret action for the new mode. */
export function withAuthMode(
  form: ModelProviderFormValues,
  authMode: ModelProviderAuthMode,
  loaded: ModelProviderResponse | null,
): ModelProviderFormValues {
  const next = { ...form, authMode }
  if (!needsSecret(authMode)) return { ...next, secretAction: 'remove' }
  return { ...next, secretAction: canKeepSecret(next, loaded) ? 'keep' : 'replace' }
}

/** Replace the stored key: show the input. */
export function replaceSavedKey(form: ModelProviderFormValues): ModelProviderFormValues {
  return { ...form, secretAction: 'replace' }
}

/** Cancel a replacement and keep the stored key again, when that is allowed. */
export function keepSavedKey(
  form: ModelProviderFormValues,
  loaded: ModelProviderResponse | null,
): ModelProviderFormValues {
  if (!canKeepSecret(form, loaded)) return form
  return { ...form, secretAction: 'keep', apiKey: '', awsAccessKeyId: '', awsSecretAccessKey: '', awsSessionToken: '' }
}

/**
 * Remove the stored key. A provider that needs a key cannot be saved without
 * one, so removing switches the auth mode to the one that takes no key.
 */
export function removeSavedKey(
  form: ModelProviderFormValues,
  loaded: ModelProviderResponse | null,
): ModelProviderFormValues {
  return withAuthMode(form, noSecretAuthMode(kindForPreset(form.presetId)), loaded)
}

/** Applies a preset's defaults. The model ID and prices are left as typed. */
export function applyPreset(
  form: ModelProviderFormValues,
  presetId: PresetId,
  loaded: ModelProviderResponse | null,
): ModelProviderFormValues {
  const preset = presetById(presetId)
  const next: ModelProviderFormValues = {
    ...form,
    presetId,
    baseUrl: preset.baseUrl,
    region: preset.kind === 'bedrock' ? preset.region : form.region,
    strictTools: preset.strictTools,
    cachePoints: preset.cachePoints,
    reasoningEffort: preset.kind === 'bedrock' ? '' : form.reasoningEffort,
  }
  return withAuthMode(next, preset.authMode, loaded)
}

// --- Validation -------------------------------------------------------------

const HTTP_PROTOCOLS: ReadonlySet<string> = new Set(['http:', 'https:'])

export function isHttpUrl(value: string): boolean {
  try {
    const url = new URL(value)
    return HTTP_PROTOCOLS.has(url.protocol) && url.hostname !== ''
  } catch {
    return false
  }
}

function parsePrice(value: string): number | null | 'invalid' {
  const trimmed = value.trim()
  if (trimmed === '') return null
  const parsed = Number(trimmed)
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : 'invalid'
}

/**
 * Client validation that mirrors the server's mechanical checks. Judgement
 * checks do not belong in the product; these only stop a request the server
 * would refuse.
 */
export function validateModelProviderForm(
  form: ModelProviderFormValues,
  loaded: ModelProviderResponse | null,
): ModelProviderFormErrors {
  const errors: ModelProviderFormErrors = {}
  const preset = presetById(form.presetId)
  const kind = preset.kind

  if (kind === 'bedrock') {
    if (form.region.trim() === '') errors.region = 'Enter the AWS region.'
  } else {
    const baseUrl = form.baseUrl.trim()
    if (baseUrl === '') {
      if (form.presetId !== 'opper') errors.baseUrl = 'Enter the base URL.'
    } else if (!isHttpUrl(baseUrl)) {
      errors.baseUrl = 'The base URL must start with http:// or https:// and name a host.'
    }
  }

  if (form.modelId.trim() === '') errors.modelId = 'Enter the model ID.'

  const maxTokens = form.maxOutputTokens.trim()
  if (!/^\d+$/.test(maxTokens) || Number(maxTokens) <= 0) {
    errors.maxOutputTokens = 'Max output tokens must be a positive whole number.'
  }

  const prices: [ModelProviderFormField, string][] = [
    ['priceInput', form.priceInput],
    ['priceCachedInput', form.priceCachedInput],
    ['priceOutput', form.priceOutput],
  ]
  for (const [field, value] of prices) {
    if (parsePrice(value) === 'invalid') errors[field] = 'Prices must be zero or more.'
  }

  if (effectiveSecretAction(form, loaded) === 'replace') {
    if (form.authMode === 'api_key' && form.apiKey.trim() === '') {
      errors.apiKey = 'Enter the API key.'
    }
    if (form.authMode === 'aws_keys') {
      if (form.awsAccessKeyId.trim() === '') errors.awsAccessKeyId = 'Enter the AWS access key ID.'
      if (form.awsSecretAccessKey.trim() === '') {
        errors.awsSecretAccessKey = 'Enter the AWS secret access key.'
      }
    }
  }

  return errors
}

export function hasModelProviderErrors(errors: ModelProviderFormErrors): boolean {
  return Object.keys(errors).length > 0
}

// --- Payload ----------------------------------------------------------------

function parseOptionalNumber(value: string): number | null {
  const parsed = parsePrice(value)
  return typeof parsed === 'number' ? parsed : null
}

/**
 * The PUT and test body. Call only after validation passes.
 *
 * `secret` is omitted to keep the stored key, sent as a string to replace it,
 * and sent as null when the auth mode takes no key (which clears it). The AWS
 * keys follow the same rule through `aws_keys`.
 */
export function buildModelProviderPayload(
  form: ModelProviderFormValues,
  loaded: ModelProviderResponse | null,
): ModelProviderWriteRequest {
  const preset = presetById(form.presetId)
  const isBedrock = preset.kind === 'bedrock'
  const base: ModelProviderWriteRequest = {
    kind: preset.kind,
    preset: preset.id,
    base_url: effectiveBaseUrl(form),
    region: isBedrock ? form.region.trim() : null,
    auth_mode: form.authMode,
    model_id: form.modelId.trim(),
    reasoning_effort: isBedrock || form.reasoningEffort === '' ? null : form.reasoningEffort,
    max_output_tokens: Number(form.maxOutputTokens.trim()),
    strict_tools: isBedrock ? true : form.strictTools,
    cache_points: isBedrock ? form.cachePoints : false,
    prices: {
      input_per_mtok: parseOptionalNumber(form.priceInput),
      cached_input_per_mtok: parseOptionalNumber(form.priceCachedInput),
      output_per_mtok: parseOptionalNumber(form.priceOutput),
    },
  }

  const action = effectiveSecretAction(form, loaded)
  if (action === 'keep') return base
  if (action === 'none') {
    return isBedrock ? { ...base, aws_keys: null } : { ...base, secret: null }
  }
  if (form.authMode === 'aws_keys') {
    return {
      ...base,
      aws_keys: {
        access_key_id: form.awsAccessKeyId.trim(),
        secret_access_key: form.awsSecretAccessKey.trim(),
        session_token: trimmedOrNull(form.awsSessionToken),
      },
    }
  }
  return { ...base, secret: form.apiKey.trim() }
}

// --- Labels and copy -------------------------------------------------------

export interface ModelLabelCopy {
  title: string
  meaning: string
  tone: 'positive' | 'warning' | 'muted'
}

export const MODEL_LABEL_COPY: Record<ModelProviderLabel, ModelLabelCopy> = {
  verified: {
    title: 'Verified by EtchBI',
    meaning: "EtchBI measured this model's accuracy on its benchmark.",
    tone: 'positive',
  },
  passed_check: {
    title: 'Passed model check',
    meaning: "This exact configuration passed EtchBI's model check. Read the check's answers before relying on it.",
    tone: 'muted',
  },
  not_verified: {
    title: 'Not verified',
    meaning: "EtchBI has not measured this model's accuracy. Answers may contain wrong numbers.",
    tone: 'warning',
  },
}

export function sourceLabel(source: ModelProviderResponse['source']): string {
  return source === 'workspace' ? 'Set for this workspace' : 'Install default'
}

/** "Updated Oct 3, 2026 by a@b.com", or the install-default sentence when nothing is saved. */
export function updatedSentence(response: ModelProviderResponse): string {
  if (response.updated_at === null) return 'Not changed from the install default.'
  const when = new Date(response.updated_at).toLocaleDateString()
  return response.updated_by_email
    ? `Updated ${when} by ${response.updated_by_email}.`
    : `Updated ${when}.`
}

export function providerLabel(response: ModelProviderResponse): string {
  return presetById(presetIdFor(response)).label
}

/** Every preset, in the order the Model section offers them. */
export const PRESET_OPTIONS: readonly { value: PresetId; label: string }[] = MODEL_PRESETS.map(
  (preset) => ({ value: preset.id, label: preset.label }),
)

/** Changes whenever the saved model changes (a save, a reset, or the install default). */
export function modelConfigKey(
  response: Pick<ModelProviderResponse, 'source' | 'version' | 'updated_at'>,
): string {
  return `${response.source}:${response.version ?? 0}:${response.updated_at ?? ''}`
}
