import { useId, useRef, useState, type FormEvent } from 'react'
import { ArrowRight, RefreshCw } from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import type {
  ConnectionTestResult,
  CreateConnectionInput,
  DatabaseEngine,
} from '@/features/connections/api'
import {
  ConnectionsApiError,
  createConnection,
  fetchPrivilegeSnippet,
  testConnectionDraft,
} from '@/features/connections/api'
import { ConnectionTestVerdict } from '@/features/connections/ConnectionTestVerdict'
import { ConnectionTlsField } from '@/features/connections/ConnectionTlsField'
import { diagnoseConnection } from '@/features/connections/connectionDiagnosis'
import {
  changeEngine,
  databaseSettings,
  ENGINE_OPTIONS,
  engineLabel,
  grantRequest,
  tlsFields,
} from '@/features/connections/connectionEngine'
import { parseConnectionString } from '@/features/connections/connectionString'
import { routePath } from '@/lib/routePolicy'

type ConnectionForm = CreateConnectionInput & { engine: DatabaseEngine; tls: boolean }

function buildEmptyForm(): ConnectionForm {
  return {
    name: '',
    host: '',
    port: databaseSettings().default_port,
    database_name: '',
    username: '',
    password: '',
    engine: 'postgresql',
    tls: databaseSettings().verified_tls_option,
  }
}

function errorMessageOf(error: unknown): string {
  if (error instanceof ConnectionsApiError) return error.message
  if (error instanceof Error) return error.message
  return 'Failed to save connection.'
}

const EMPTY_TEST_RESULT: Omit<ConnectionTestResult, 'ok' | 'health' | 'error_detail'> = {
  latency_ms: null,
  server_version: null,
  is_read_only: false,
  table_count: null,
  readable_schemas: [],
  error_code: null,
}

/**
 * Screen 1b/1c — "Add a connection" is a full page, not a modal (comp: "one
 * page, two moves"). A test result is answered in place, next to the fields
 * you'd change to fix it, and "Save" only lights up once a read-only test
 * has actually passed. Rotating an existing connection's credentials stays a
 * dialog (`RotateCredentialsDialog`) — only *creating* a new connection
 * needed the room this page has for the paste-a-string shortcut and the
 * "save and pick a table" branch into the dataset flow.
 */
export function AddConnectionPage() {
  const fieldId = useId()
  const navigate = useNavigate()
  const passwordRef = useRef<HTMLInputElement | null>(null)
  const requestVersion = useRef(0)
  const hostRef = useRef<HTMLInputElement | null>(null)
  const portRef = useRef<HTMLInputElement | null>(null)
  const databaseRef = useRef<HTMLInputElement | null>(null)
  const usernameRef = useRef<HTMLInputElement | null>(null)

  const [connectionString, setConnectionString] = useState('')
  const [form, setForm] = useState<ConnectionForm>(buildEmptyForm)
  const [testResult, setTestResult] = useState<ConnectionTestResult | null>(null)
  const [isTesting, setIsTesting] = useState(false)
  const [isSaving, setIsSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [copiedGrantSql, setCopiedGrantSql] = useState(false)
  const [portText, setPortText] = useState(String(databaseSettings().default_port))
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})

  const canSave = testResult !== null && testResult.ok && testResult.is_read_only
  const settings = databaseSettings(form.engine)

  function validateForm(): Record<string, string> {
    const errors: Record<string, string> = {}
    if (!form.host.trim()) errors.host = 'Enter the database host.'
    const port = Number(portText)
    if (!portText.trim()) errors.port = 'Enter a port.'
    else if (!Number.isInteger(port) || port < 1 || port > 65535)
      errors.port = 'Enter a whole number from 1 to 65535.'
    if (!form.database_name.trim()) errors.database_name = 'Enter the database name.'
    if (!form.username.trim()) errors.username = 'Enter the database username.'
    return errors
  }

  function effectiveForm(): CreateConnectionInput {
    return {
      ...form,
      name: form.name.trim() || form.database_name.trim(),
      port: Number(portText),
    }
  }

  function focusFirstError(errors: Record<string, string>) {
    const first = ['host', 'port', 'database_name', 'username'].find((key) => errors[key])
    const refs: Record<string, { current: HTMLInputElement | null }> = {
      host: hostRef,
      port: portRef,
      database_name: databaseRef,
      username: usernameRef,
    }
    if (first) refs[first].current?.focus()
  }

  function clearTestState() {
    requestVersion.current += 1
    setTestResult(null)
    setIsTesting(false)
    setCopiedGrantSql(false)
    setSaveError(null)
    setFieldErrors({})
  }

  function updateField<K extends keyof ConnectionForm>(
    key: K,
    value: ConnectionForm[K],
  ) {
    setForm((current) => ({ ...current, [key]: value }))
    clearTestState()
  }

  function handleEngineChange(value: string) {
    const next = changeEngine(form.engine, portText, value)
    if (!next) return
    setPortText(next.portText)
    setForm((current) => ({
      ...current,
      engine: next.engine,
      tls_mode: undefined,
      tls_ca_pem: undefined,
      ...tlsFields(next.engine),
    }))
    setConnectionString('')
    clearTestState()
  }

  function handleConnectionStringChange(value: string) {
    setConnectionString(value)
    const parsed = parseConnectionString(value)
    clearTestState()
    if (parsed === null) return
    setPortText(String(parsed.port))
    setForm((current) => ({
      ...current,
      ...parsed,
      // A local exception must not carry over to the next pasted database.
      tls: settings.verified_tls_option,
      // A display name the admin already typed is never clobbered by a
      // later paste — only an empty field gets the derived default.
      name: current.name.trim() === '' ? (parsed.name ?? current.name) : current.name,
    }))
  }

  async function handleTest() {
    const errors = validateForm()
    setFieldErrors(errors)
    if (Object.keys(errors).length) {
      setTestResult(null)
      focusFirstError(errors)
      return
    }
    const version = ++requestVersion.current
    const request = effectiveForm()
    setIsTesting(true)
    setTestResult(null)
    setCopiedGrantSql(false)
    setSaveError(null)
    try {
      const result = await testConnectionDraft(request)
      if (version === requestVersion.current) setTestResult(result)
    } catch (error) {
      if (version === requestVersion.current)
        setTestResult({
          ...EMPTY_TEST_RESULT,
          ok: false,
          health: 'unreachable',
          error_detail: errorMessageOf(error),
        })
    } finally {
      if (version === requestVersion.current) setIsTesting(false)
    }
  }

  async function handleCopyGrantSql() {
    try {
      const sql = await fetchPrivilegeSnippet(grantRequest(form, testResult?.health))
      await navigator.clipboard.writeText(sql)
      setCopiedGrantSql(true)
    } catch {
      // Best-effort — the verdict panel already shows the failure.
    }
  }

  async function handleSave(pickTable: boolean) {
    if (!canSave || isSaving) return
    const errors = validateForm()
    setFieldErrors(errors)
    if (Object.keys(errors).length) {
      focusFirstError(errors)
      return
    }
    setIsSaving(true)
    setSaveError(null)
    try {
      const saved = await createConnection(effectiveForm())
      if (pickTable) {
        navigate({
          pathname: routePath('datasetNew'),
          search: `?${new URLSearchParams({ connection: saved.id }).toString()}`,
        })
      } else {
        navigate(routePath('connections'))
      }
    } catch (error) {
      setSaveError(errorMessageOf(error))
    } finally {
      setIsSaving(false)
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void handleSave(false)
  }

  const diagnosis =
    testResult &&
    diagnoseConnection({
      health: testResult.health,
      error_code: testResult.error_code,
      error_detail: testResult.error_detail,
      is_read_only: testResult.is_read_only,
      latency_ms: testResult.latency_ms,
      server_version: testResult.server_version,
      table_count: testResult.table_count,
      readable_schemas: testResult.readable_schemas,
      username: form.username,
      database_name: form.database_name,
      engine: form.engine,
    })

  return (
    <main aria-label="Add connection page" className="cxa-page">
      <div className="cxa-content">
        <div className="cxa-crumbs">
          <Link to={routePath('connections')}>Connections</Link>
          <span aria-hidden="true">/</span>
          <span className="cxa-crumbs-current">Add connection</span>
        </div>

        <h1 className="cxa-title">Add a connection</h1>
        <p className="cxa-sub">
          Connect with a read-only database account or{' '}
          <Link
            className="underline"
            to={{ pathname: routePath('datasetNew'), search: '?source=file' }}
          >
            import a file
          </Link>.
        </p>

        <form className="cxa-card" onSubmit={handleSubmit} noValidate>
          <p className="cxa-required-note">Required unless marked optional.</p>

          <section className="cxa-sec cxa-fields" aria-label="Connection details">
            <div className="cxa-field">
              <label className="cxa-lbl" htmlFor={`${fieldId}-engine`}>
                Database engine
              </label>
              <Select
                id={`${fieldId}-engine`}
                options={ENGINE_OPTIONS}
                value={form.engine}
                onValueChange={handleEngineChange}
              />
            </div>
            {settings.postgres_url && (
              <div className="cxa-field">
                <label className="cxa-lbl" htmlFor={`${fieldId}-dsn`}>
                  Connection string <span className="cxa-lbl-note">(optional)</span>
                </label>
                <Input
                  id={`${fieldId}-dsn`}
                  type="password"
                  autoComplete="off"
                  className="cxa-in cxa-in--mono"
                  aria-describedby={`${fieldId}-dsn-help${connectionString && !parseConnectionString(connectionString) ? ` ${fieldId}-dsn-error` : ''}`}
                  placeholder="postgresql://user:password@host:5432/database"
                  value={connectionString}
                  onChange={(event) => handleConnectionStringChange(event.target.value)}
                />
                <p className="cxa-help" id={`${fieldId}-dsn-help`}>
                  Paste one to fill the details below, or enter them manually. Example:
                  postgresql://user:password@host:5432/database
                </p>
                {connectionString && !parseConnectionString(connectionString) && (
                  <p id={`${fieldId}-dsn-error`} className="cxa-field-error">
                    Use a PostgreSQL URL with a host and database, or clear this field to enter
                    details manually.
                  </p>
                )}
              </div>
            )}

            <div className="cxa-grid2">
              <div className="cxa-field">
                <label className="cxa-lbl" htmlFor={`${fieldId}-host`}>
                  Host
                </label>
                <Input
                  id={`${fieldId}-host`}
                  className="cxa-in"
                  ref={hostRef}
                  required
                  aria-invalid={Boolean(fieldErrors.host)}
                  aria-describedby={
                    fieldErrors.host
                      ? `${fieldId}-host-error`
                      : settings.host_help ? `${fieldId}-host-help` : undefined
                  }
                  value={form.host}
                  onChange={(event) => updateField('host', event.target.value)}
                />
                {settings.host_help && (
                  <p className="cxa-help" id={`${fieldId}-host-help`}>
                    {settings.host_help}
                  </p>
                )}
                {fieldErrors.host && (
                  <p className="cxa-field-error" id={`${fieldId}-host-error`}>
                    {fieldErrors.host}
                  </p>
                )}
              </div>
              <div className="cxa-field">
                <label className="cxa-lbl" htmlFor={`${fieldId}-port`}>
                  Port
                </label>
                <Input
                  id={`${fieldId}-port`}
                  className="cxa-in"
                  ref={portRef}
                  type="text"
                  inputMode="numeric"
                  required
                  value={portText}
                  aria-invalid={Boolean(fieldErrors.port)}
                  aria-describedby={`${fieldId}-port-help${fieldErrors.port ? ` ${fieldId}-port-error` : ''}`}
                  onChange={(event) => {
                    setPortText(event.target.value)
                    updateField('port', Number(event.target.value))
                  }}
                />
                <p className="cxa-help" id={`${fieldId}-port-help`}>
                  {engineLabel(form.engine)} default port is {settings.default_port}.
                </p>
                {fieldErrors.port && (
                  <p className="cxa-field-error" id={`${fieldId}-port-error`}>
                    {fieldErrors.port}
                  </p>
                )}
              </div>
            </div>

            <div className="cxa-grid2">
              <div className="cxa-field">
                <label className="cxa-lbl" htmlFor={`${fieldId}-database`}>
                  Database
                </label>
                <Input
                  id={`${fieldId}-database`}
                  className="cxa-in"
                  ref={databaseRef}
                  required
                  aria-invalid={Boolean(fieldErrors.database_name)}
                  aria-describedby={
                    fieldErrors.database_name ? `${fieldId}-database-error` : undefined
                  }
                  value={form.database_name}
                  onChange={(event) => updateField('database_name', event.target.value)}
                />
                {fieldErrors.database_name && (
                  <p className="cxa-field-error" id={`${fieldId}-database-error`}>
                    {fieldErrors.database_name}
                  </p>
                )}
              </div>
              <div className="cxa-field">
                <label className="cxa-lbl" htmlFor={`${fieldId}-name`}>
                  Connection name <span className="cxa-lbl-note">(optional)</span>
                </label>
                <Input
                  id={`${fieldId}-name`}
                  className="cxa-in"
                  value={form.name}
                  aria-describedby={`${fieldId}-name-help`}
                  onChange={(event) => updateField('name', event.target.value)}
                />
                <p className="cxa-help" id={`${fieldId}-name-help`}>
                  A label in EtchBI. Defaults to the database name.
                </p>
              </div>
            </div>

            <div className="cxa-grid2">
              <div className="cxa-field">
                <label className="cxa-lbl" htmlFor={`${fieldId}-user`}>
                  Username
                </label>
                <Input
                  id={`${fieldId}-user`}
                  className="cxa-in"
                  ref={usernameRef}
                  required
                  aria-invalid={Boolean(fieldErrors.username)}
                  aria-describedby={fieldErrors.username ? `${fieldId}-username-error` : undefined}
                  value={form.username}
                  onChange={(event) => updateField('username', event.target.value)}
                />
                {fieldErrors.username && (
                  <p className="cxa-field-error" id={`${fieldId}-username-error`}>
                    {fieldErrors.username}
                  </p>
                )}
              </div>
              <div className="cxa-field">
                <label className="cxa-lbl" htmlFor={`${fieldId}-password`}>
                  Password (if required)
                </label>
                <Input
                  id={`${fieldId}-password`}
                  ref={passwordRef}
                  className="cxa-in"
                  type="password"
                  value={form.password}
                  aria-describedby={`${fieldId}-password-help`}
                  onChange={(event) => updateField('password', event.target.value)}
                />
                <p className="cxa-help" id={`${fieldId}-password-help`}>
                  Use the password for this database account.
                </p>
              </div>
            </div>
            {settings.verified_tls_option && (
              <ConnectionTlsField
                {...tlsFields(form.engine, form)}
                onChange={(fields) => {
                  setForm((current) => ({ ...current, ...tlsFields(current.engine, fields) }))
                  clearTestState()
                }}
              />
            )}
          </section>

          {diagnosis && (
            <section className="cxa-sec cxa-result" aria-label="Test result">
              <ConnectionTestVerdict
                diagnosis={diagnosis}
                copiedGrantSql={copiedGrantSql}
                onAction={(actionId) => {
                  if (actionId === 'reenter-password') {
                    updateField('password', '')
                    passwordRef.current?.focus()
                  } else if (actionId === 'copy-grant-sql') {
                    void handleCopyGrantSql()
                  }
                }}
              />
            </section>
          )}

          {canSave && (
            <p className="cxa-success-status" role="status" aria-live="polite">
              Connected · Read-only access verified
            </p>
          )}

          {saveError && (
            <p className="cxa-save-error" role="alert">
              {saveError}
            </p>
          )}

          {!canSave && (
            <p className="cxa-test-hint" role="status">
              Test the connection before saving.
            </p>
          )}
          <div className="cxa-footer">
            <Button
              variant="ghost"
              size={null}
              type="button"
              className={!canSave ? 'cxi-btn cxi-btn--brand' : 'cxi-btn'}
              disabled={isTesting}
              onClick={() => void handleTest()}
            >
              <RefreshCw aria-hidden="true" />
              {isTesting ? 'Testing…' : testResult ? 'Test again' : 'Test connection'}
            </Button>
            <div className="cxa-footer-spacer" />
            <Button variant="ghost" size={null} asChild className="cxi-btn">
              <Link to={routePath('connections')}>Cancel</Link>
            </Button>
            <Button
              variant="ghost"
              size={null}
              type="submit"
              className="cxi-btn"
              disabled={!canSave || isSaving}
            >
              {isSaving ? 'Saving…' : 'Save connection'}
            </Button>
            <Button
              variant="ghost"
              size={null}
              type="button"
              className={canSave ? 'cxi-btn cxi-btn--brand' : 'cxi-btn'}
              disabled={!canSave || isSaving}
              onClick={() => void handleSave(true)}
            >
              Save and pick a table
              <ArrowRight aria-hidden="true" />
            </Button>
          </div>
        </form>
      </div>
    </main>
  )
}
