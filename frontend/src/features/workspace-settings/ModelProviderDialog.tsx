import { useId, useState, type FormEvent, type ReactNode } from 'react'

import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { StatusDot } from '@/components/ui/status-dot'
import {
  testModelProvider,
  updateModelProvider,
  type ModelProviderResponse,
  type ModelProviderTestResponse,
} from '@/features/workspace-settings/api'
import {
  AUTH_MODE_OPTIONS_BY_KIND,
  applyPreset,
  buildModelProviderPayload,
  fieldVisibility,
  formFromResponse,
  hasModelProviderErrors,
  keepSavedKey,
  kindForPreset,
  PRESET_OPTIONS,
  REASONING_EFFORT_OPTIONS,
  removeSavedKey,
  removesSavedKey,
  replaceSavedKey,
  secretView,
  validateModelProviderForm,
  withAuthMode,
  type ModelProviderFormValues,
  type ModelProviderFormErrors,
  type ReasoningEffortChoice,
} from '@/features/workspace-settings/modelProviderForm'

interface ModelProviderDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  current: ModelProviderResponse
  onSaved: (saved: ModelProviderResponse) => void
}

export function ModelProviderDialog({
  open,
  onOpenChange,
  current,
  onSaved,
}: ModelProviderDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="workspace-settings-dialog max-h-[85vh] overflow-y-auto border-rule bg-raised text-ink sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Edit workspace model</DialogTitle>
          <DialogDescription>
            Choose the provider and model this workspace uses. Test the connection before you save.
          </DialogDescription>
        </DialogHeader>
        {open ? (
          <ModelProviderEditor
            current={current}
            onCancel={() => onOpenChange(false)}
            onSaved={onSaved}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  )
}

export interface ModelProviderEditorProps {
  current: ModelProviderResponse
  onCancel: () => void
  onSaved: (saved: ModelProviderResponse) => void
  /** Label for the leave action. The dialog keeps "Cancel"; first-run setup says "Set up later". */
  cancelLabel?: string
  requireProviderSelection?: boolean
}

function errorText(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback
}

/**
 * The model provider form, without its dialog frame. The dialog wraps it, and
 * first-run setup renders it inline, so both share one set of fields.
 */
export function ModelProviderEditor({
  current,
  onCancel,
  onSaved,
  cancelLabel = 'Cancel',
  requireProviderSelection = false,
}: ModelProviderEditorProps) {
  const fieldId = useId()
  const [form, setForm] = useState<ModelProviderFormValues>(() => {
    const initialForm = formFromResponse(current)
    return requireProviderSelection ? { ...initialForm, modelId: '' } : initialForm
  })
  const [providerSelected, setProviderSelected] = useState(!requireProviderSelection)
  const [showErrors, setShowErrors] = useState(false)
  const [isSaving, setIsSaving] = useState(false)
  const [isTesting, setIsTesting] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [testResult, setTestResult] = useState<ModelProviderTestResponse | null>(null)
  const [testError, setTestError] = useState<string | null>(null)

  const kind = kindForPreset(form.presetId)
  const visibility = fieldVisibility(form)
  const secret = secretView(form, current)
  const errors: ModelProviderFormErrors = showErrors
    ? validateModelProviderForm(form, current)
    : {}

  // Any edit makes an earlier test result stale.
  function update(next: ModelProviderFormValues) {
    setForm(next)
    setTestResult(null)
    setTestError(null)
  }

  function set<K extends keyof ModelProviderFormValues>(
    key: K,
    value: ModelProviderFormValues[K],
  ) {
    update({ ...form, [key]: value })
  }

  async function handleTest() {
    setShowErrors(true)
    if (hasModelProviderErrors(validateModelProviderForm(form, current))) return
    setIsTesting(true)
    setTestResult(null)
    setTestError(null)
    try {
      setTestResult(await testModelProvider(buildModelProviderPayload(form, current)))
    } catch (error) {
      setTestError(errorText(error, 'The connection test could not run.'))
    } finally {
      setIsTesting(false)
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setShowErrors(true)
    if (hasModelProviderErrors(validateModelProviderForm(form, current))) return
    setIsSaving(true)
    setSaveError(null)
    try {
      onSaved(await updateModelProvider(buildModelProviderPayload(form, current)))
    } catch (error) {
      setSaveError(errorText(error, 'Unable to save the model.'))
    } finally {
      setIsSaving(false)
    }
  }

  const removesKey = removesSavedKey(form, current)

  return (
    <form className="grid gap-5" onSubmit={handleSubmit} noValidate>
      <Field id={`${fieldId}-preset`} label="Provider">
        <Select
          id={`${fieldId}-preset`}
          className="w-full"
          options={PRESET_OPTIONS}
          value={providerSelected ? form.presetId : ''}
          placeholder="Select a provider"
          onValueChange={(presetId) => {
            setProviderSelected(true)
            update(applyPreset(form, presetId as ModelProviderFormValues['presetId'], current))
          }}
        />
      </Field>

      {providerSelected ? <>
      {visibility.baseUrl ? (() => {
        const isUrlTemplate = Boolean(visibility.baseUrlHint?.includes('://'))
        return (
        <Field
          id={`${fieldId}-base-url`}
          label="Base URL"
          hint={
            visibility.baseUrlHint
              ? isUrlTemplate
                ? `Format: ${visibility.baseUrlHint}`
                : visibility.baseUrlHint
              : undefined
          }
          error={errors.baseUrl}
        >
          <Input
            id={`${fieldId}-base-url`}
            type="url"
            inputMode="url"
            autoComplete="off"
            placeholder={isUrlTemplate ? (visibility.baseUrlHint ?? 'https://') : 'https://'}
            aria-invalid={errors.baseUrl ? true : undefined}
            value={form.baseUrl}
            onChange={(event) => set('baseUrl', event.target.value)}
          />
        </Field>
        )
      })() : null}

      {visibility.region ? (
        <Field id={`${fieldId}-region`} label="AWS region" error={errors.region}>
          <Input
            id={`${fieldId}-region`}
            autoComplete="off"
            aria-invalid={errors.region ? true : undefined}
            value={form.region}
            onChange={(event) => set('region', event.target.value)}
          />
        </Field>
      ) : null}

      <Field
        id={`${fieldId}-auth`}
        label="Authentication"
        hint={removesKey ? 'Saving removes the saved key.' : undefined}
      >
        <Select
          id={`${fieldId}-auth`}
          className="w-full"
          options={AUTH_MODE_OPTIONS_BY_KIND[kind]}
          value={form.authMode}
          onValueChange={(authMode) =>
            update(withAuthMode(form, authMode as ModelProviderFormValues['authMode'], current))
          }
        />
      </Field>

      {visibility.secretRow ? (
        <div className="grid gap-3 border-t border-rule pt-5">
          {secret.state === 'saved' ? (
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="text-sm text-ink">
                {kind === 'bedrock'
                  ? 'AWS keys are saved for this workspace.'
                  : 'A key is saved for this workspace.'}
              </p>
              <div className="flex gap-2">
                <Button type="button" variant="ghost" onClick={() => update(replaceSavedKey(form))}>
                  Replace key
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  onClick={() => update(removeSavedKey(form, current))}
                >
                  Remove key
                </Button>
              </div>
            </div>
          ) : (
            <>
              {secret.state === 'enter' && secret.message ? (
                <p className="text-sm text-ink-soft">{secret.message}</p>
              ) : null}
              {visibility.apiKeyInput ? (
                <Field id={`${fieldId}-api-key`} label="API key" error={errors.apiKey}>
                  <Input
                    id={`${fieldId}-api-key`}
                    type="password"
                    autoComplete="off"
                    aria-invalid={errors.apiKey ? true : undefined}
                    value={form.apiKey}
                    onChange={(event) => set('apiKey', event.target.value)}
                  />
                </Field>
              ) : null}
              {visibility.awsKeysInputs ? (
                <>
                  <Field
                    id={`${fieldId}-aws-access-key`}
                    label="AWS access key ID"
                    error={errors.awsAccessKeyId}
                  >
                    <Input
                      id={`${fieldId}-aws-access-key`}
                      autoComplete="off"
                      aria-invalid={errors.awsAccessKeyId ? true : undefined}
                      value={form.awsAccessKeyId}
                      onChange={(event) => set('awsAccessKeyId', event.target.value)}
                    />
                  </Field>
                  <Field
                    id={`${fieldId}-aws-secret-key`}
                    label="AWS secret access key"
                    error={errors.awsSecretAccessKey}
                  >
                    <Input
                      id={`${fieldId}-aws-secret-key`}
                      type="password"
                      autoComplete="off"
                      aria-invalid={errors.awsSecretAccessKey ? true : undefined}
                      value={form.awsSecretAccessKey}
                      onChange={(event) => set('awsSecretAccessKey', event.target.value)}
                    />
                  </Field>
                  <Field
                    id={`${fieldId}-aws-session`}
                    label="Session token (optional)"
                  >
                    <Input
                      id={`${fieldId}-aws-session`}
                      type="password"
                      autoComplete="off"
                      value={form.awsSessionToken}
                      onChange={(event) => set('awsSessionToken', event.target.value)}
                    />
                  </Field>
                </>
              ) : null}
              {secret.state === 'enter' && secret.canKeepSaved ? (
                <div>
                  <Button
                    type="button"
                    variant="ghost"
                    onClick={() => update(keepSavedKey(form, current))}
                  >
                    Keep saved key
                  </Button>
                </div>
              ) : null}
            </>
          )}
        </div>
      ) : null}

      <Field
        id={`${fieldId}-model`}
        label="Model ID"
        error={errors.modelId}
      >
        <Input
          id={`${fieldId}-model`}
          autoComplete="off"
          aria-invalid={errors.modelId ? true : undefined}
          value={form.modelId}
          onChange={(event) => set('modelId', event.target.value)}
        />
      </Field>

      {visibility.reasoningEffort ? (
        <Field id={`${fieldId}-effort`} label="Reasoning effort">
          <Select
            id={`${fieldId}-effort`}
            className="w-full"
            options={REASONING_EFFORT_OPTIONS}
            value={form.reasoningEffort}
            onValueChange={(value) => set('reasoningEffort', value as ReasoningEffortChoice)}
          />
        </Field>
      ) : null}

      <details className="grid gap-4 border-t border-rule pt-5">
        <summary className="cursor-pointer text-sm font-semibold text-ink">Advanced</summary>
        <div className="grid gap-4 pt-2">
          <Field
            id={`${fieldId}-max-tokens`}
            label="Max output tokens"
            error={errors.maxOutputTokens}
          >
            <Input
              id={`${fieldId}-max-tokens`}
              inputMode="numeric"
              autoComplete="off"
              aria-invalid={errors.maxOutputTokens ? true : undefined}
              value={form.maxOutputTokens}
              onChange={(event) => set('maxOutputTokens', event.target.value)}
            />
          </Field>
          {visibility.strictTools ? (
            <CheckboxField
              id={`${fieldId}-strict-tools`}
              label="Strict tool schemas"
              checked={form.strictTools}
              onChange={(checked) => set('strictTools', checked)}
            />
          ) : null}
          {visibility.cachePoints ? (
            <CheckboxField
              id={`${fieldId}-cache-points`}
              label="Prompt cache points"
              checked={form.cachePoints}
              onChange={(checked) => set('cachePoints', checked)}
            />
          ) : null}
          <div className="grid gap-4 md:grid-cols-3">
            <Field id={`${fieldId}-price-in`} label="Input price per million tokens" error={errors.priceInput}>
              <Input
                id={`${fieldId}-price-in`}
                inputMode="decimal"
                autoComplete="off"
                aria-invalid={errors.priceInput ? true : undefined}
                value={form.priceInput}
                onChange={(event) => set('priceInput', event.target.value)}
              />
            </Field>
            <Field
              id={`${fieldId}-price-cached`}
              label="Cached input price per million tokens"
              error={errors.priceCachedInput}
            >
              <Input
                id={`${fieldId}-price-cached`}
                inputMode="decimal"
                autoComplete="off"
                aria-invalid={errors.priceCachedInput ? true : undefined}
                value={form.priceCachedInput}
                onChange={(event) => set('priceCachedInput', event.target.value)}
              />
            </Field>
            <Field id={`${fieldId}-price-out`} label="Output price per million tokens" error={errors.priceOutput}>
              <Input
                id={`${fieldId}-price-out`}
                inputMode="decimal"
                autoComplete="off"
                aria-invalid={errors.priceOutput ? true : undefined}
                value={form.priceOutput}
                onChange={(event) => set('priceOutput', event.target.value)}
              />
            </Field>
          </div>
        </div>
      </details>

      </> : null}

      {testError ? (
        <div className="rounded-none border border-negative bg-raised px-4 py-3 text-sm text-ink" role="alert">
          {testError}
        </div>
      ) : null}
      {testResult ? <TestResultView result={testResult} /> : null}
      {saveError ? (
        <div className="rounded-none border border-negative bg-raised px-4 py-3 text-sm text-ink" role="alert">
          {saveError}
        </div>
      ) : null}

      <DialogFooter className="flex-wrap gap-2">
        <Button type="button" variant="ghost" onClick={onCancel}>
          {cancelLabel}
        </Button>
        <Button type="button" variant="outline" disabled={isTesting || !providerSelected} onClick={() => void handleTest()}>
          {isTesting ? 'Testing...' : 'Test connection'}
        </Button>
        <Button type="submit" disabled={isSaving || !providerSelected}>
          {isSaving ? 'Saving...' : 'Save model'}
        </Button>
      </DialogFooter>
    </form>
  )
}

function TestResultView({ result }: { result: ModelProviderTestResponse }) {
  if (!result.ok) {
    return (
      <div className="rounded-none border border-negative bg-raised px-4 py-3 text-sm text-ink" role="alert">
        {result.error ?? 'The model did not pass the connection test.'}
      </div>
    )
  }
  return (
    <div className="flex items-start gap-2 text-sm text-ink" role="status">
      <StatusDot status="positive" className="mt-1.5" />
      <p>
        Connected in {result.latency_ms} ms. The model answered
        {result.model_echo ? ` as ${result.model_echo}` : ''} and called the test tool.
      </p>
    </div>
  )
}

function Field({
  id,
  label,
  hint,
  error,
  children,
}: {
  id: string
  label: string
  hint?: string
  error?: string
  children: ReactNode
}) {
  return (
    <div className="grid gap-2">
      <label className="text-sm font-medium text-ink" htmlFor={id}>
        {label}
      </label>
      {children}
      {hint ? <p className="text-sm text-muted">{hint}</p> : null}
      {error ? <p className="text-sm text-negative">{error}</p> : null}
    </div>
  )
}

function CheckboxField({
  id,
  label,
  checked,
  onChange,
}: {
  id: string
  label: string
  checked: boolean
  onChange: (checked: boolean) => void
}) {
  return (
    <div className="flex items-center gap-2">
      <input
        id={id}
        type="checkbox"
        className="size-4 accent-[var(--ink)]"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
      />
      <label className="text-sm text-ink" htmlFor={id}>
        {label}
      </label>
    </div>
  )
}
