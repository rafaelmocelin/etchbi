import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'

import { EtchBILogo } from '@/components/EtchBILogo'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import type { AuthSession } from '@/features/auth/api'
import { PASSWORD_RULE_HINT } from '@/features/auth/passwordPolicy'
import { createSetup, findSampleReport, getSetupStatus, SetupApiError } from '@/features/setup/api'
import {
  EMPTY_SETUP_FORM,
  hasSetupErrors,
  modelStepIsNeeded,
  setupFailureMessage,
  setupRequestFrom,
  shouldLeaveSetupForLogin,
  validateSetupForm,
  type SetupFormErrors,
  type SetupFormField,
  type SetupFormValues,
  type SetupStep,
} from '@/features/setup/setupForm'
import { ModelProviderEditor } from '@/features/workspace-settings/ModelProviderDialog'
import { getModelProvider, type ModelProviderResponse } from '@/features/workspace-settings/api'
import { routePath } from '@/lib/routePolicy'

interface SetupPageProps {
  /** Same activation boundary as login: the new session becomes the active one. */
  onLogin: (session: AuthSession, destination?: string) => void
}

export function SetupPage({ onLogin }: SetupPageProps) {
  const navigate = useNavigate()
  const [values, setValues] = useState<SetupFormValues>(EMPTY_SETUP_FORM)
  const [showErrors, setShowErrors] = useState(false)
  const [step, setStep] = useState<SetupStep>('account')
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [provider, setProvider] = useState<ModelProviderResponse | null>(null)
  const [providerLoadFailed, setProviderLoadFailed] = useState(false)
  const modelHeadingRef = useRef<HTMLHeadingElement>(null)
  // Set when the account form is submitted and cleared only if that create
  // fails. Read by the status check below, which may resolve after a submit.
  const flowStartedRef = useRef(false)
  const workspaceId = useRef<string | null>(null)
  const [finishing, setFinishing] = useState(false)

  const errors: SetupFormErrors = showErrors ? validateSetupForm(values) : {}

  useEffect(() => {
    let cancelled = false
    getSetupStatus()
      .then((status) => {
        if (cancelled) return
        if (shouldLeaveSetupForLogin(status, flowStartedRef.current)) {
          navigate(routePath('login'), { replace: true })
        }
      })
      .catch(() => {
        // A failed status check leaves the form in place; the create call
        // reports its own errors.
      })
    return () => {
      cancelled = true
    }
  }, [navigate])

  useEffect(() => {
    if (step === 'model') modelHeadingRef.current?.focus()
  }, [step])

  function setField(field: SetupFormField, value: string) {
    setValues((current) => ({ ...current, [field]: value }))
  }

  function finishSetup() {
    setFinishing(true)
  }

  useEffect(() => {
    if (!finishing || !workspaceId.current) return
    const controller = new AbortController()
    function leave(path = routePath('datasets')) {
      if (controller.signal.aborted) return
      controller.abort()
      window.clearTimeout(timeout)
      navigate(path, { replace: true })
    }

    // A slow sample lookup must never hold up access to the workspace.
    const timeout = window.setTimeout(() => leave(), 1500)
    void findSampleReport(workspaceId.current, controller.signal)
      .then((report) => leave(report ? routePath('dashboardDetail', report) : undefined))
      .catch(() => leave())
    return () => {
      controller.abort()
      window.clearTimeout(timeout)
    }
  }, [finishing, navigate])

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setShowErrors(true)
    if (hasSetupErrors(validateSetupForm(values))) return

    flowStartedRef.current = true
    setIsSubmitting(true)
    setErrorMessage(null)
    let session: AuthSession
    try {
      session = await createSetup(setupRequestFrom(values))
    } catch (error) {
      flowStartedRef.current = false
      setIsSubmitting(false)
      setErrorMessage(
        error instanceof SetupApiError
          ? setupFailureMessage(error.status, error.detail, values.password)
          : setupFailureMessage(null, null),
      )
      return
    }

    setValues(EMPTY_SETUP_FORM)
    workspaceId.current = session.workspace_id
    onLogin(session)
    await continueAfterAccount()
  }

  /**
   * The session is active now, so the workspace's model provider can be read.
   * A usable provider skips the model step; anything else shows it. If the
   * read fails, the step still shows, with a way past it.
   */
  async function continueAfterAccount() {
    try {
      const loaded = await getModelProvider()
      if (!modelStepIsNeeded(loaded)) {
        finishSetup()
        return
      }
      setProvider(loaded)
    } catch {
      setProviderLoadFailed(true)
    }
    setStep('model')
    setIsSubmitting(false)
  }

  if (step === 'model') {
    return (
      <SetupShell width="model">
        <div style={{ display: 'grid', gap: 8 }}>
          <EtchBILogo />
          <p className="setup-step-label">Step 2 of 2</p>
          <h1 ref={modelHeadingRef} tabIndex={-1} className="auth-heading">
            Connect a model
          </h1>
          <p className="auth-supporting-copy">
            EtchBI uses your own model key, which never leaves this install except to call your
            model provider.
          </p>
        </div>

        {provider === null || providerLoadFailed ? (
          <div className="setup-model-form">
            <Banner variant="warning" className="auth-alert" role="status">
              We couldn't load the model settings. Set up the model later in Workspace settings.
            </Banner>
            <div className="setup-actions">
              <Button type="button" variant="outline" onClick={finishSetup}>
                Set up later
              </Button>
            </div>
          </div>
        ) : (
          <div className="setup-model-form">
            <ModelProviderEditor
              current={provider}
              requireProviderSelection
              cancelLabel="Set up later"
              onCancel={finishSetup}
              onSaved={finishSetup}
            />
          </div>
        )}
      </SetupShell>
    )
  }

  return (
    <SetupShell width="account">
      <div style={{ display: 'grid', gap: 8 }}>
        <EtchBILogo />
        <p className="setup-step-label">Step 1 of 2</p>
        <h1 className="auth-heading">Set up EtchBI</h1>
        <p className="auth-supporting-copy">Create the admin account for this install.</p>
      </div>

      <form onSubmit={handleSubmit} noValidate className="auth-sign-in-form">
        <SetupField
          id="setup-workspace-name"
          label="Workspace name"
          error={errors.workspaceName}
        >
          <Input
            id="setup-workspace-name"
            autoComplete="organization"
            value={values.workspaceName}
            aria-invalid={errors.workspaceName ? true : undefined}
            aria-describedby={errors.workspaceName ? 'setup-workspace-name-error' : undefined}
            onChange={(event) => setField('workspaceName', event.target.value)}
            className="auth-input"
          />
        </SetupField>

        <SetupField id="setup-display-name" label="Your name" error={errors.displayName}>
          <Input
            id="setup-display-name"
            autoComplete="name"
            value={values.displayName}
            aria-invalid={errors.displayName ? true : undefined}
            aria-describedby={errors.displayName ? 'setup-display-name-error' : undefined}
            onChange={(event) => setField('displayName', event.target.value)}
            className="auth-input"
          />
        </SetupField>

        <SetupField id="setup-email" label="Email" error={errors.email}>
          <Input
            id="setup-email"
            type="email"
            autoComplete="email"
            value={values.email}
            aria-invalid={errors.email ? true : undefined}
            aria-describedby={errors.email ? 'setup-email-error' : undefined}
            onChange={(event) => setField('email', event.target.value)}
            className="auth-input"
          />
        </SetupField>

        <SetupField
          id="setup-password"
          label="Password"
          hint={PASSWORD_RULE_HINT}
          error={errors.password}
        >
          <Input
            id="setup-password"
            type="password"
            autoComplete="new-password"
            value={values.password}
            aria-invalid={errors.password ? true : undefined}
            aria-describedby={
              errors.password ? 'setup-password-error' : 'setup-password-hint'
            }
            onChange={(event) => setField('password', event.target.value)}
            className="auth-input"
          />
        </SetupField>

        <SetupField
          id="setup-confirm-password"
          label="Confirm password"
          error={errors.confirmPassword}
        >
          <Input
            id="setup-confirm-password"
            type="password"
            autoComplete="new-password"
            value={values.confirmPassword}
            aria-invalid={errors.confirmPassword ? true : undefined}
            aria-describedby={
              errors.confirmPassword ? 'setup-confirm-password-error' : undefined
            }
            onChange={(event) => setField('confirmPassword', event.target.value)}
            className="auth-input"
          />
        </SetupField>

        {errorMessage ? (
          <Banner variant="negative" role="alert" className="auth-alert">
            {errorMessage}
          </Banner>
        ) : null}

        <Button type="submit" disabled={isSubmitting} className="auth-primary-button">
          {isSubmitting ? 'Creating account...' : 'Create admin account'}
        </Button>
      </form>
    </SetupShell>
  )
}

function SetupShell({ width, children }: { width: 'account' | 'model'; children: ReactNode }) {
  return (
    <main aria-label="Setup page" className="auth-page setup-page">
      <section
        className={
          width === 'model' ? 'auth-surface setup-surface-model' : 'auth-surface setup-surface-account'
        }
      >
        {children}
      </section>
    </main>
  )
}

function SetupField({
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
  // The hint and error sit outside the <label>, so they do not become part of
  // the field's accessible name.
  return (
    <div style={{ display: 'grid', gap: 6 }}>
      <label htmlFor={id} className="auth-field-label">
        {label}
      </label>
      {children}
      {hint && !error ? (
        <p id={`${id}-hint`} className="setup-field-hint">
          {hint}
        </p>
      ) : null}
      {error ? (
        <p id={`${id}-error`} className="setup-field-error">
          {error}
        </p>
      ) : null}
    </div>
  )
}
