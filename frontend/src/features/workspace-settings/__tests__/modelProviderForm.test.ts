import type { ModelProviderResponse } from '@/features/workspace-settings/api'
import {
  applyPreset,
  buildModelProviderPayload,
  canKeepSecret,
  fieldVisibility,
  formFromResponse,
  modelConfigKey,
  removesSavedKey,
  formForPreset,
  hasModelProviderErrors,
  isHttpUrl,
  keepSavedKey,
  MODEL_LABEL_COPY,
  MODEL_PRESETS,
  presetById,
  providerLabel,
  removeSavedKey,
  replaceSavedKey,
  secretView,
  sourceLabel,
  updatedSentence,
  validateModelProviderForm,
  withAuthMode,
  type ModelProviderFormValues,
} from '@/features/workspace-settings/modelProviderForm'

function loadedConfig(overrides: Partial<ModelProviderResponse> = {}): ModelProviderResponse {
  return {
    source: 'workspace',
    locked: false,
    kind: 'openai_compatible',
    preset: 'openai',
    base_url: 'https://api.openai.com/v1',
    region: null,
    auth_mode: 'api_key',
    model_id: 'gpt-6.1',
    reasoning_effort: 'low',
    max_output_tokens: 4096,
    strict_tools: true,
    cache_points: false,
    prices: { input_per_mtok: 1.25, cached_input_per_mtok: null, output_per_mtok: 10 },
    has_secret: true,
    version: 3,
    updated_at: '2026-10-01T10:00:00Z',
    updated_by_email: 'admin@acme.com',
    label: 'not_verified',
    label_evidence: null,
    data_flow: 'Prompts and query results go to OpenAI.',
    ...overrides,
  }
}

function formFor(
  config: ModelProviderResponse,
  overrides: Partial<ModelProviderFormValues> = {},
): ModelProviderFormValues {
  return { ...formFromResponse(config), ...overrides }
}

describe('model provider presets', () => {
  it('lists every preset in the brief order', () => {
    expect(MODEL_PRESETS.map((preset) => preset.id)).toEqual([
      'openai',
      'anthropic',
      'gemini',
      'azure_openai',
      'openrouter',
      'opper',
      'ollama',
      'vllm',
      'bedrock',
      'custom',
    ])
  })

  it.each([
    ['anthropic', 'Anthropic (Claude)', 'https://api.anthropic.com/v1'],
    ['gemini', 'Google Gemini', 'https://generativelanguage.googleapis.com/v1beta/openai'],
  ] as const)('validates and reloads the %s preset', (preset, label, baseUrl) => {
    const form = applyPreset(formForPreset('bedrock'), preset, null)
    expect(fieldVisibility(form).baseUrlHint).toContain('OpenAI-compatible /chat/completions')
    expect(validateModelProviderForm(form, null)).toHaveProperty('apiKey')
    const filled = { ...form, apiKey: 'test-key', modelId: 'test-model' }
    expect(validateModelProviderForm(filled, null)).toEqual({})
    const payload = buildModelProviderPayload(filled, null)
    expect(payload).toMatchObject({
      preset,
      kind: 'openai_compatible',
      base_url: baseUrl,
      region: null,
      auth_mode: 'api_key',
      secret: 'test-key',
      strict_tools: false,
      cache_points: false,
    })
    const saved = loadedConfig({ preset: payload.preset, base_url: payload.base_url })
    expect(providerLabel(saved)).toBe(label)
    expect(formFromResponse(saved)).toMatchObject({ presetId: preset, secretAction: 'keep' })
  })

  it('fills the defaults for each preset when it is applied', () => {
    const openai = applyPreset(formForPreset('custom'), 'openai', null)
    expect(openai).toMatchObject({
      presetId: 'openai',
      baseUrl: 'https://api.openai.com/v1',
      authMode: 'api_key',
    })

    const azure = applyPreset(formForPreset('custom'), 'azure_openai', null)
    expect(azure.baseUrl).toBe('')
    expect(fieldVisibility(azure).baseUrlHint).toBe('https://<resource>.openai.azure.com/openai/v1')

    const openrouter = applyPreset(formForPreset('custom'), 'openrouter', null)
    expect(openrouter.baseUrl).toBe('https://openrouter.ai/api/v1')

    const opper = applyPreset(formForPreset('custom'), 'opper', null)
    expect(opper.baseUrl).toBe('')
    expect(opper.authMode).toBe('api_key')

    const ollama = applyPreset(formForPreset('custom'), 'ollama', null)
    expect(ollama).toMatchObject({
      baseUrl: 'http://localhost:11434/v1',
      authMode: 'none',
      strictTools: false,
    })

    const vllm = applyPreset(formForPreset('custom'), 'vllm', null)
    expect(vllm).toMatchObject({
      baseUrl: 'http://localhost:8000/v1',
      authMode: 'none',
      strictTools: false,
    })

    const bedrock = applyPreset(formForPreset('custom'), 'bedrock', null)
    expect(bedrock).toMatchObject({
      region: 'us-east-1',
      authMode: 'aws_role',
      cachePoints: true,
      reasoningEffort: '',
    })

    const custom = applyPreset(formForPreset('openai'), 'custom', null)
    expect(custom.baseUrl).toBe('')
    expect(custom.authMode).toBe('api_key')
  })

  it('keeps the model ID and prices when a preset is applied', () => {
    const form = formFor(loadedConfig(), { modelId: 'my-model', priceInput: '2' })
    const next = applyPreset(form, 'ollama', loadedConfig())
    expect(next.modelId).toBe('my-model')
    expect(next.priceInput).toBe('2')
  })

  it('finds a preset by id and throws for an unknown one', () => {
    expect(presetById('bedrock').kind).toBe('bedrock')
    expect(() => presetById('nope' as never)).toThrow()
  })
})

describe('field visibility', () => {
  it('shows the OpenAI-compatible fields for an API-key provider', () => {
    const visibility = fieldVisibility(formFor(loadedConfig()))
    expect(visibility).toMatchObject({
      baseUrl: true,
      region: false,
      reasoningEffort: true,
      strictTools: true,
      cachePoints: false,
      secretRow: true,
      apiKeyInput: true,
      awsKeysInputs: false,
    })
  })

  it('hides the key row for a provider that takes no key', () => {
    const form = applyPreset(formForPreset('openai'), 'ollama', null)
    expect(fieldVisibility(form)).toMatchObject({
      secretRow: false,
      apiKeyInput: false,
    })
  })

  it('shows region, cache points and AWS keys for Bedrock', () => {
    const form = applyPreset(formForPreset('openai'), 'bedrock', null)
    expect(fieldVisibility(form)).toMatchObject({
      baseUrl: false,
      region: true,
      reasoningEffort: false,
      strictTools: false,
      cachePoints: true,
      apiKeyInput: false,
    })
    const keys = withAuthMode(form, 'aws_keys', null)
    expect(fieldVisibility(keys)).toMatchObject({ secretRow: true, awsKeysInputs: true })
  })
})

describe('URL and validation', () => {
  it('accepts only http and https URLs with a host', () => {
    expect(isHttpUrl('https://api.openai.com/v1')).toBe(true)
    expect(isHttpUrl('http://localhost:11434/v1')).toBe(true)
    expect(isHttpUrl('ftp://example.com')).toBe(false)
    expect(isHttpUrl('https://')).toBe(false)
    expect(isHttpUrl('not a url')).toBe(false)
  })

  it('requires a base URL except for Opper', () => {
    const azure = formFor(loadedConfig(), { presetId: 'azure_openai', baseUrl: '', secretAction: 'keep' })
    expect(validateModelProviderForm(azure, loadedConfig()).baseUrl).toBe('Enter the base URL.')

    const opper = applyPreset(formFor(loadedConfig(), { apiKey: 'k' }), 'opper', null)
    expect(validateModelProviderForm(opper, null).baseUrl).toBeUndefined()
  })

  it('rejects a base URL that is not http or https', () => {
    const form = formFor(loadedConfig(), { baseUrl: 'ftp://example.com' })
    expect(validateModelProviderForm(form, loadedConfig()).baseUrl).toBe(
      'The base URL must start with http:// or https:// and name a host.',
    )
  })

  it('requires a region for Bedrock', () => {
    const form = withAuthMode(
      { ...formFor(loadedConfig(), { modelId: 'anthropic.claude', region: '  ' }), presetId: 'bedrock' },
      'aws_role',
      null,
    )
    expect(validateModelProviderForm(form, null).region).toBe('Enter the AWS region.')
  })

  it('requires a model ID', () => {
    const form = formFor(loadedConfig(), { modelId: '   ' })
    expect(validateModelProviderForm(form, loadedConfig()).modelId).toBe('Enter the model ID.')
  })

  it('requires max output tokens to be a positive whole number', () => {
    const message = 'Max output tokens must be a positive whole number.'
    for (const value of ['0', '-5', '1.5', 'abc', '']) {
      const form = formFor(loadedConfig(), { maxOutputTokens: value })
      expect(validateModelProviderForm(form, loadedConfig()).maxOutputTokens).toBe(message)
    }
    const ok = formFor(loadedConfig(), { maxOutputTokens: '8192' })
    expect(validateModelProviderForm(ok, loadedConfig()).maxOutputTokens).toBeUndefined()
  })

  it('requires prices to be zero or more, and allows them to be blank', () => {
    const message = 'Prices must be zero or more.'
    const negative = formFor(loadedConfig(), { priceOutput: '-1' })
    expect(validateModelProviderForm(negative, loadedConfig()).priceOutput).toBe(message)
    const text = formFor(loadedConfig(), { priceInput: 'free' })
    expect(validateModelProviderForm(text, loadedConfig()).priceInput).toBe(message)
    const blank = formFor(loadedConfig(), { priceInput: '', priceCachedInput: '', priceOutput: '' })
    expect(hasModelProviderErrors(validateModelProviderForm(blank, loadedConfig()))).toBe(false)
  })

  it('requires a key when one is needed and not kept', () => {
    const fresh = applyPreset(formForPreset('openai'), 'openai', null)
    expect(validateModelProviderForm(fresh, null).apiKey).toBe('Enter the API key.')

    const replacing = replaceSavedKey(formFor(loadedConfig()))
    expect(validateModelProviderForm(replacing, loadedConfig()).apiKey).toBe('Enter the API key.')

    const keeping = formFor(loadedConfig())
    expect(validateModelProviderForm(keeping, loadedConfig()).apiKey).toBeUndefined()
  })

  it('requires both AWS keys when they are replaced', () => {
    const form = withAuthMode(
      applyPreset(formForPreset('openai'), 'bedrock', null),
      'aws_keys',
      null,
    )
    const errors = validateModelProviderForm(form, null)
    expect(errors.awsAccessKeyId).toBe('Enter the AWS access key ID.')
    expect(errors.awsSecretAccessKey).toBe('Enter the AWS secret access key.')
  })

  it('reports no errors for a complete form', () => {
    const form = formFor(loadedConfig(), { modelId: 'gpt-6.1' })
    expect(hasModelProviderErrors(validateModelProviderForm(form, loadedConfig()))).toBe(false)
  })
})

describe('secret state', () => {
  it('keeps a stored key only when kind, auth mode and base URL are unchanged', () => {
    const loaded = loadedConfig()
    expect(canKeepSecret(formFor(loaded), loaded)).toBe(true)
    expect(canKeepSecret(formFor(loaded, { baseUrl: 'https://api.openai.com/v1/' }), loaded)).toBe(false)
    expect(canKeepSecret(formFor(loaded, { baseUrl: 'https://example.com/v1' }), loaded)).toBe(false)
    expect(canKeepSecret(formFor(loaded, { authMode: 'none' }), loaded)).toBe(false)
    expect(canKeepSecret(applyPreset(formFor(loaded), 'bedrock', loaded), loaded)).toBe(false)
  })

  it('can never keep a secret when none is stored', () => {
    expect(canKeepSecret(formFor(loadedConfig({ has_secret: false })), loadedConfig({ has_secret: false }))).toBe(false)
    expect(canKeepSecret(formForPreset('openai'), null)).toBe(false)
  })

  it('never keeps the install default key, which belongs to the install', () => {
    const install = loadedConfig({ source: 'install', has_secret: true })
    const form = formFromResponse(install)
    expect(canKeepSecret(form, install)).toBe(false)
    expect(form.secretAction).toBe('replace')
    expect(secretView(form, install)).toEqual({ state: 'enter', message: null, canKeepSaved: false })
    expect(validateModelProviderForm(form, install).apiKey).toBe('Enter the API key.')
  })

  it('warns that saving removes a key only when this workspace saved one', () => {
    const workspace = loadedConfig()
    const install = loadedConfig({ source: 'install' })
    expect(removesSavedKey(withAuthMode(formFor(workspace), 'none', workspace), workspace)).toBe(true)
    expect(removesSavedKey(formFor(workspace), workspace)).toBe(false)
    expect(removesSavedKey(applyPreset(formFor(install), 'bedrock', install), install)).toBe(false)
  })

  it('shows the saved key when it will be kept', () => {
    const loaded = loadedConfig()
    expect(secretView(formFor(loaded), loaded)).toEqual({ state: 'saved' })
  })

  it('explains up front when a changed endpoint means the key must be entered again', () => {
    const loaded = loadedConfig()
    const changed = formFor(loaded, { baseUrl: 'https://example.com/v1' })
    expect(secretView(changed, loaded)).toEqual({
      state: 'enter',
      message: 'The endpoint or auth mode changed, so the saved key was not kept. Enter the key again.',
      canKeepSaved: false,
    })
  })

  it('has no secret row for an auth mode that takes no key', () => {
    expect(secretView(withAuthMode(formFor(loadedConfig()), 'none', loadedConfig()), loadedConfig())).toEqual({
      state: 'not_needed',
    })
  })

  it('removing a saved key switches to an auth mode that takes no key', () => {
    const loaded = loadedConfig()
    const removed = removeSavedKey(formFor(loaded), loaded)
    expect(removed.authMode).toBe('none')
    expect(removed.secretAction).toBe('remove')

    const back = withAuthMode(removed, 'api_key', loaded)
    expect(back.secretAction).toBe('keep')
  })

  it('replacing then keeping toggles the secret action', () => {
    const loaded = loadedConfig()
    const replacing = replaceSavedKey(formFor(loaded))
    expect(replacing.secretAction).toBe('replace')
    expect(keepSavedKey(replacing, loaded).secretAction).toBe('keep')
  })

  it('does not allow keeping a key that cannot be kept', () => {
    const loaded = loadedConfig()
    const changed = formFor(loaded, { baseUrl: 'https://example.com/v1', secretAction: 'replace' })
    expect(keepSavedKey(changed, loaded)).toBe(changed)
  })
})

describe('payload building', () => {
  it('omits secret when keeping the stored key', () => {
    const loaded = loadedConfig()
    const payload = buildModelProviderPayload(formFor(loaded), loaded)
    expect(payload).not.toHaveProperty('secret')
    expect(payload).not.toHaveProperty('aws_keys')
    expect(payload).toMatchObject({
      kind: 'openai_compatible',
      preset: 'openai',
      base_url: 'https://api.openai.com/v1',
      auth_mode: 'api_key',
      model_id: 'gpt-6.1',
      reasoning_effort: 'low',
      max_output_tokens: 4096,
      strict_tools: true,
      cache_points: false,
      prices: { input_per_mtok: 1.25, cached_input_per_mtok: null, output_per_mtok: 10 },
    })
  })

  it('sends the typed key when replacing', () => {
    const loaded = loadedConfig()
    const payload = buildModelProviderPayload(
      replaceSavedKey(formFor(loaded, { apiKey: '  sk-new  ' })),
      loaded,
    )
    expect(payload.secret).toBe('sk-new')
  })

  it('sends null to clear the key when the auth mode takes none', () => {
    const loaded = loadedConfig()
    const payload = buildModelProviderPayload(removeSavedKey(formFor(loaded), loaded), loaded)
    expect(payload.auth_mode).toBe('none')
    expect(payload.secret).toBeNull()
  })

  it('sends AWS keys only when they are replaced, and the session token only when set', () => {
    const loaded = loadedConfig({
      kind: 'bedrock',
      preset: 'bedrock',
      base_url: null,
      region: 'us-east-1',
      auth_mode: 'aws_keys',
      reasoning_effort: null,
      strict_tools: true,
      cache_points: true,
    })
    const keep = buildModelProviderPayload(formFor(loaded), loaded)
    expect(keep).not.toHaveProperty('aws_keys')
    expect(keep).toMatchObject({ kind: 'bedrock', preset: 'bedrock', region: 'us-east-1', base_url: null })

    const replace = buildModelProviderPayload(
      replaceSavedKey(
        formFor(loaded, { awsAccessKeyId: ' AKIA ', awsSecretAccessKey: 'shh', awsSessionToken: '' }),
      ),
      loaded,
    )
    expect(replace.aws_keys).toEqual({
      access_key_id: 'AKIA',
      secret_access_key: 'shh',
      session_token: null,
    })
  })

  it('sends null for a Bedrock provider with no AWS keys', () => {
    const form = applyPreset(formForPreset('openai'), 'bedrock', null)
    const payload = buildModelProviderPayload(form, null)
    expect(payload.aws_keys).toBeNull()
    expect(payload.reasoning_effort).toBeNull()
    expect(payload.base_url).toBeNull()
  })

  it('turns blank prices into null and numeric text into numbers', () => {
    const loaded = loadedConfig()
    const payload = buildModelProviderPayload(
      formFor(loaded, { priceInput: '0.5', priceCachedInput: '', priceOutput: '3' }),
      loaded,
    )
    expect(payload.prices).toEqual({
      input_per_mtok: 0.5,
      cached_input_per_mtok: null,
      output_per_mtok: 3,
    })
  })

  it('sends "not set" reasoning effort as null', () => {
    const loaded = loadedConfig()
    const payload = buildModelProviderPayload(formFor(loaded, { reasoningEffort: '' }), loaded)
    expect(payload.reasoning_effort).toBeNull()
  })
})

describe('labels and copy', () => {
  it('gives each label its title and meaning', () => {
    expect(MODEL_LABEL_COPY.verified.title).toBe('Verified by EtchBI')
    expect(MODEL_LABEL_COPY.verified.meaning).toBe("EtchBI measured this model's accuracy on its benchmark.")
    expect(MODEL_LABEL_COPY.passed_check.title).toBe('Passed model check')
    expect(MODEL_LABEL_COPY.not_verified.title).toBe('Not verified')
    expect(MODEL_LABEL_COPY.not_verified.meaning).toBe(
      "EtchBI has not measured this model's accuracy. Answers may contain wrong numbers.",
    )
  })

  it('names the source of the config', () => {
    expect(sourceLabel('workspace')).toBe('Set for this workspace')
    expect(sourceLabel('install')).toBe('Install default')
  })

  it('names the provider from the preset, and falls back to custom', () => {
    expect(providerLabel(loadedConfig())).toBe('OpenAI')
    expect(providerLabel(loadedConfig({ kind: 'bedrock', preset: 'bedrock' }))).toBe('Amazon Bedrock')
    expect(providerLabel(loadedConfig({ preset: 'something-else' }))).toBe('Custom OpenAI-compatible')
  })

  it('says when the setting was last changed', () => {
    expect(updatedSentence(loadedConfig({ updated_at: null, updated_by_email: null }))).toBe(
      'Not changed from the install default.',
    )
    expect(updatedSentence(loadedConfig())).toMatch(/^Updated .+ by admin@acme\.com\.$/)
  })
})

describe('modelConfigKey', () => {
  it('changes when the saved model changes and not otherwise', () => {
    const saved = loadedConfig()
    expect(modelConfigKey(saved)).toBe(modelConfigKey(loadedConfig()))
    expect(modelConfigKey(saved)).not.toBe(
      modelConfigKey(loadedConfig({ version: 4, updated_at: '2026-10-02T10:00:00Z' })),
    )
    expect(modelConfigKey(saved)).not.toBe(
      modelConfigKey(loadedConfig({ source: 'install', version: null, updated_at: null })),
    )
  })
})
