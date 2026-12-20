import { useEffect, useId, useRef, useState, type FormEvent } from 'react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import type {
  ConnectionSummary,
  ConnectionTestResult,
  UpdateConnectionInput,
} from '@/features/connections/api'
import {
  ConnectionsApiError,
  fetchPrivilegeSnippet,
  testConnectionDraft,
  updateConnection,
} from '@/features/connections/api'
import { ConnectionTestVerdict } from '@/features/connections/ConnectionTestVerdict'
import { ConnectionTlsField } from '@/features/connections/ConnectionTlsField'
import { diagnoseConnection } from '@/features/connections/connectionDiagnosis'
import { databaseSettings, grantRequest, tlsFields, type TlsFields } from '@/features/connections/connectionEngine'

/**
 * Rotates the credentials of an existing connection — opened from a row's
 * "credentials" action or the "Update password" remedy on a failing row.
 * Creating a brand-new connection is no longer this dialog's job: that flow
 * is now the full `/connections/new` page (comp 1b/1c), which has room for
 * the paste-a-connection-string field and the "save and pick a table" branch
 * a small dialog never had space for. This one stays a dialog because
 * rotating credentials is a quick, single-purpose action on an object that
 * already exists — same test-first flow, but fields are pre-filled and the
 * password starts blank since we never see the stored value.
 */
export interface RotateCredentialsTarget {
  connection: ConnectionSummary
}

interface RotateCredentialsDialogProps {
  /** `null` closes the dialog. */
  target: RotateCredentialsTarget | null
  onOpenChange: (open: boolean) => void
  onSaved: (connection: ConnectionSummary) => void
}

interface RotateForm extends TlsFields {
  host: string
  port: number
  database_name: string
  username: string
  password: string
}

function formFromConnection(connection: ConnectionSummary): RotateForm {
  return {
    host: connection.host,
    port: connection.port,
    database_name: connection.database_name,
    username: connection.username,
    // Never populated from the stored value — rotating credentials means
    // typing the new password, which also doubles as what gets tested.
    password: '',
    ...(databaseSettings(connection.engine).verified_tls_option && tlsFields(connection.engine, connection)),
  }
}

function errorMessageOf(error: unknown): string {
  if (error instanceof ConnectionsApiError) return error.message
  if (error instanceof Error) return error.message
  if (
    typeof error === 'object' &&
    error !== null &&
    'message' in error &&
    typeof (error as { message: unknown }).message === 'string'
  ) {
    return (error as { message: string }).message
  }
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

export function RotateCredentialsDialog({
  target,
  onOpenChange,
  onSaved,
}: RotateCredentialsDialogProps) {
  const fieldId = useId()
  const [form, setForm] = useState<RotateForm>(() =>
    target ? formFromConnection(target.connection) : formFromConnection(EMPTY_CONNECTION_STUB),
  )
  const [testResult, setTestResult] = useState<ConnectionTestResult | null>(null)
  const [isTesting, setIsTesting] = useState(false)
  const [isSaving, setIsSaving] = useState(false)
  const [saveErrorMessage, setSaveErrorMessage] = useState<string | null>(null)
  const [saveErrorCode, setSaveErrorCode] = useState<string | null>(null)
  const [copiedGrantSql, setCopiedGrantSql] = useState(false)
  const passwordRef = useRef<HTMLInputElement | null>(null)
  const requestVersion = useRef(0)

  // Re-seed all local state whenever a new target is presented — covers
  // edit(A) -> edit(B), and re-opening after a prior attempt.
  useEffect(() => {
    requestVersion.current += 1
    if (target === null) return
    setForm(formFromConnection(target.connection))
    setTestResult(null)
    setIsTesting(false)
    setIsSaving(false)
    setSaveErrorMessage(null)
    setSaveErrorCode(null)
    setCopiedGrantSql(false)
  }, [target])

  if (target === null || target.connection.engine === 'file') return null

  const { connection } = target
  const engine = target.connection.engine ?? 'postgresql'
  const settings = databaseSettings(engine)
  const canSave = testResult !== null && testResult.ok && testResult.is_read_only

  function updateField<K extends keyof RotateForm>(key: K, value: RotateForm[K]) {
    setForm((current) => ({ ...current, [key]: value }))
    clearTestState()
  }

  function clearTestState() {
    requestVersion.current += 1
    // Editing any field stales out the last test — credentials changed, so
    // the previous verdict no longer applies and save re-locks.
    setTestResult(null)
    setIsTesting(false)
    setCopiedGrantSql(false)
    setSaveErrorMessage(null)
    setSaveErrorCode(null)
  }

  async function handleTest() {
    const version = ++requestVersion.current
    setIsTesting(true)
    setTestResult(null)
    setCopiedGrantSql(false)
    try {
      const result = await testConnectionDraft({
        ...form,
        name: connection.name,
        ...(connection.engine && { engine }),
      })
      if (version === requestVersion.current) setTestResult(result)
    } catch (error) {
      if (version === requestVersion.current) {
        setTestResult({
          ...EMPTY_TEST_RESULT,
          ok: false,
          health: 'unreachable',
          error_detail: errorMessageOf(error),
        })
      }
    } finally {
      if (version === requestVersion.current) setIsTesting(false)
    }
  }

  async function handleCopyGrantSql() {
    try {
      const sql = await fetchPrivilegeSnippet(
        grantRequest(
          {
            database_name: form.database_name,
            username: form.username,
            ...(connection.engine && { engine }),
          },
          testResult?.health,
        ),
      )
      await navigator.clipboard.writeText(sql)
      setCopiedGrantSql(true)
    } catch {
      // Best-effort — the panel already shows the failure; nothing further
      // to recover from a clipboard/network hiccup on the snippet itself.
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!canSave || isSaving) return
    setIsSaving(true)
    setSaveErrorMessage(null)
    setSaveErrorCode(null)
    try {
      const input: UpdateConnectionInput = { ...form }
      const saved = await updateConnection(connection.id, input)
      onSaved(saved)
      onOpenChange(false)
    } catch (error) {
      setSaveErrorMessage(errorMessageOf(error))
      setSaveErrorCode(error instanceof ConnectionsApiError ? error.code : null)
    } finally {
      setIsSaving(false)
    }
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
      engine,
    })

  return (
    <Dialog
      open
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onOpenChange(false)
      }}
    >
      <DialogContent className="cxi-dialog-content sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Update credentials for {connection.name}</DialogTitle>
          <DialogDescription>
            Enter the new credentials and test them before saving.
          </DialogDescription>
        </DialogHeader>

        <form className="cxi-wiz" onSubmit={(event) => void handleSubmit(event)}>
          <div className="grid gap-4">
            <div className="grid gap-4 md:grid-cols-2">
              <label className="grid gap-2 cxi-dialog-label" htmlFor={`${fieldId}-host`}>
                Host
                <Input
                  id={`${fieldId}-host`}
                  className="cxi-in"
                  value={form.host}
                  onChange={(event) => updateField('host', event.target.value)}
                />
              </label>
              <label className="grid gap-2 cxi-dialog-label" htmlFor={`${fieldId}-port`}>
                Port
                <Input
                  id={`${fieldId}-port`}
                  className="cxi-in"
                  type="number"
                  value={String(form.port)}
                  onChange={(event) =>
                    updateField('port', Number(event.target.value || settings.default_port))
                  }
                />
              </label>
            </div>

            <div className="grid gap-4 md:grid-cols-2">
              <label className="grid gap-2 cxi-dialog-label" htmlFor={`${fieldId}-database`}>
                Database
                <Input
                  id={`${fieldId}-database`}
                  className="cxi-in"
                  value={form.database_name}
                  onChange={(event) => updateField('database_name', event.target.value)}
                />
              </label>
              <label className="grid gap-2 cxi-dialog-label" htmlFor={`${fieldId}-username`}>
                Username
                <Input
                  id={`${fieldId}-username`}
                  className="cxi-in"
                  value={form.username}
                  onChange={(event) => updateField('username', event.target.value)}
                />
              </label>
            </div>

            <label className="grid gap-2 cxi-dialog-label" htmlFor={`${fieldId}-password`}>
              Password
              <Input
                id={`${fieldId}-password`}
                ref={passwordRef}
                className="cxi-in"
                type="password"
                value={form.password}
                onChange={(event) => updateField('password', event.target.value)}
              />
            </label>
            {settings.verified_tls_option && (
              <ConnectionTlsField
                {...tlsFields(engine, form)}
                onChange={(fields) => {
                  setForm((current) => ({ ...current, ...tlsFields(engine, fields) }))
                  clearTestState()
                }}
              />
            )}
          </div>

          <div className="flex items-center gap-3">
            <Button
              variant="ghost"
              size={null}
              type="button"
              className="cxi-btn"
              disabled={isTesting}
              onClick={() => void handleTest()}
            >
              {isTesting ? 'Testing…' : testResult ? 'Test again' : 'Test connection'}
            </Button>
          </div>

          {diagnosis && (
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
          )}

          {saveErrorMessage && (
            <div className="cxi-blast">
              <p className="cxi-blast-row">
                <span>{saveErrorMessage}</span>
              </p>
              {saveErrorCode === 'ReadOnlyRoleRequired' && (
                <div className="flex flex-wrap items-center gap-3">
                  <Button
                    variant="ghost"
                    size={null}
                    type="button"
                    className="cxi-btn"
                    onClick={() => void handleCopyGrantSql()}
                  >
                    Copy privilege snippet
                  </Button>
                  {copiedGrantSql && <p className="cxi-test-note">Snippet copied.</p>}
                </div>
              )}
            </div>
          )}

          <DialogFooter>
            <Button
              variant="ghost"
              size={null}
              type="button"
              className="cxi-btn"
              onClick={() => onOpenChange(false)}
            >
              Cancel
            </Button>
            <Button
              variant="ghost"
              size={null}
              type="submit"
              className="cxi-btn cxi-btn--brand"
              disabled={!canSave || isSaving}
            >
              {isSaving ? 'Saving…' : 'Save connection'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

// A stub used only to seed `useState`'s initializer when the dialog first
// mounts with `target === null` — the component itself returns `null` before
// this value could ever reach the DOM, but `useState` still needs a value of
// the right shape up front (hooks can't be called conditionally).
const EMPTY_CONNECTION_STUB: ConnectionSummary = {
  id: '',
  workspace_id: '',
  name: '',
  host: '',
  port: 5432,
  database_name: '',
  username: '',
  is_sample: false,
  dataset_count: 0,
  dashboard_count: 0,
  last_query_at: null,
  health: 'untested',
  latency_ms: null,
  checked_at: null,
  server_version: null,
  error_detail: null,
}
