import { useCallback, useEffect, useRef, useState } from 'react'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { SectionLabel } from '@/components/ui/section-label'
import { Select } from '@/components/ui/select'
import { StatusDot } from '@/components/ui/status-dot'
import {
  getAuditLogExportUrl,
  getModelProvider,
  listPendingInvitations,
  listAuditLog,
  patchWorkspaceTagging,
  resetModelProvider,
  revokeInvitation,
  revokeWorkspaceMember,
  getWorkspaceSettings,
  type AuditLogEntry,
  type ModelProviderResponse,
  type PendingInvitation,
  type WorkspaceRole,
  WorkspaceSettingsApiError,
  type WorkspaceSettingsResponse,
  updateWorkspaceMemberRole,
} from '@/features/workspace-settings/api'
import { AuditActivityList } from '@/features/workspace-settings/AuditActivityList'
import { InviteMemberDialog } from '@/features/workspace-settings/InviteMemberDialog'
import { ModelCheckPanel } from '@/features/workspace-settings/ModelCheckPanel'
import { ModelProviderDialog } from '@/features/workspace-settings/ModelProviderDialog'
import {
  LOCKED_MODEL_MESSAGE,
  MODEL_LABEL_COPY,
  modelConfigKey,
  providerLabel,
  sourceLabel,
  updatedSentence,
} from '@/features/workspace-settings/modelProviderForm'
import { useCapabilities } from '@/lib/useCapabilities'

function formatTimestamp(value: string): string {
  return new Date(value).toLocaleDateString()
}

type ModelSectionState =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready'; config: ModelProviderResponse }

function ModelSummary({
  config,
  onResetRequested,
}: {
  config: ModelProviderResponse
  onResetRequested: () => void
}) {
  const label = MODEL_LABEL_COPY[config.label]
  return (
    <>
      <dl className="grid gap-6 md:grid-cols-3">
        <div>
          <dt>
            <SectionLabel>Model ID</SectionLabel>
          </dt>
          <dd className="admin-code mt-2 text-sm font-medium text-ink">{config.model_id}</dd>
        </div>
        <div>
          <dt>
            <SectionLabel>Provider</SectionLabel>
          </dt>
          <dd className="mt-2 text-sm font-medium text-ink">{providerLabel(config)}</dd>
        </div>
        <div>
          <dt>
            <SectionLabel>Source</SectionLabel>
          </dt>
          <dd className="mt-2 text-sm font-medium text-ink">{sourceLabel(config.source)}</dd>
        </div>
      </dl>

      <div className="grid gap-3 border-t border-rule pt-6">
        <div>
          <SectionLabel>Accuracy</SectionLabel>
          <p className="mt-2 flex items-center gap-2 text-sm font-medium text-ink">
            <StatusDot status={label.tone} />
            {label.title}
          </p>
          <p className="mt-1 text-sm text-ink-soft">{label.meaning}</p>
        </div>
        <p className="text-sm text-ink-soft">{config.data_flow}</p>
        <p className="text-sm text-muted">{updatedSentence(config)}</p>
      </div>

      {config.locked ? (
        <p className="border-t border-rule pt-6 text-sm text-ink-soft">{LOCKED_MODEL_MESSAGE}</p>
      ) : config.source === 'workspace' ? (
        <div className="border-t border-rule pt-6">
          <Button type="button" variant="ghost" onClick={onResetRequested}>
            Reset to install default
          </Button>
        </div>
      ) : null}
    </>
  )
}

export function WorkspaceSettingsPage() {
  const [settings, setSettings] = useState<WorkspaceSettingsResponse | null>(null)
  const [pendingInvitations, setPendingInvitations] = useState<PendingInvitation[]>([])
  const [memberRoleDrafts, setMemberRoleDrafts] = useState<Record<string, WorkspaceRole>>({})
  const [isLoading, setIsLoading] = useState(true)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [pendingActionErrorMessage, setPendingActionErrorMessage] = useState<string | null>(null)
  const [memberActionErrorMessage, setMemberActionErrorMessage] = useState<string | null>(null)
  const [isRevokingInvitationId, setIsRevokingInvitationId] = useState<string | null>(null)
  const [isSavingMemberId, setIsSavingMemberId] = useState<string | null>(null)
  const [isRevokingMemberId, setIsRevokingMemberId] = useState<string | null>(null)
  const [auditLogEntries, setAuditLogEntries] = useState<AuditLogEntry[]>([])
  const [isAuditLogLoading, setIsAuditLogLoading] = useState(true)
  const [auditLogError, setAuditLogError] = useState<string | null>(null)
  const [auditLogNextBeforeId, setAuditLogNextBeforeId] = useState<string | null>(null)
  const [isLoadingOlderAuditLog, setIsLoadingOlderAuditLog] = useState(false)
  const [revokeConfirmMember, setRevokeConfirmMember] = useState<{
    id: string
    email: string
  } | null>(null)
  const [taggingError, setTaggingError] = useState<string | null>(null)
  const [modelState, setModelState] = useState<ModelSectionState>({ status: 'loading' })
  const [isModelDialogOpen, setIsModelDialogOpen] = useState(false)
  const [isResetModelConfirmOpen, setIsResetModelConfirmOpen] = useState(false)
  const [isResettingModel, setIsResettingModel] = useState(false)
  const [modelActionError, setModelActionError] = useState<string | null>(null)
  const isMountedRef = useRef(true)

  const { hasCapability } = useCapabilities()
  const canManageWorkspace = hasCapability('manage_workspace')
  const canViewAuditLog = hasCapability('view_audit_log')

  const applySettings = useCallback((settingsResponse: WorkspaceSettingsResponse) => {
    setSettings(settingsResponse)
    setMemberRoleDrafts(
      Object.fromEntries(
        settingsResponse.members.map((member) => [member.id, member.role]),
      ) as Record<string, WorkspaceRole>,
    )
  }, [])

  async function refreshMembers() {
    if (!isMountedRef.current) return
    const settingsResponse = await getWorkspaceSettings()
    if (!isMountedRef.current) return
    applySettings(settingsResponse)
  }

  const loadModelProvider = useCallback(async () => {
    if (!canManageWorkspace) return
    try {
      const config = await getModelProvider()
      if (!isMountedRef.current) return
      setModelState({ status: 'ready', config })
    } catch (error) {
      if (!isMountedRef.current) return
      setModelState({
        status: 'error',
        message: error instanceof Error ? error.message : 'Unable to load the workspace model.',
      })
    }
  }, [canManageWorkspace])

  const refreshAuditLog = useCallback(async () => {
    if (!canViewAuditLog) return
    setIsAuditLogLoading(true)
    try {
      const auditLogResponse = await listAuditLog()
      if (!isMountedRef.current) return
      setAuditLogEntries(auditLogResponse.items)
      setAuditLogNextBeforeId(auditLogResponse.next_before_id)
      setAuditLogError(null)
    } catch (error) {
      if (!isMountedRef.current) return
      if (error instanceof WorkspaceSettingsApiError && error.status === 403) {
        setAuditLogError('You do not have access to the audit log.')
      } else {
        setAuditLogError(
          error instanceof Error ? error.message : 'Unable to load audit log.',
        )
      }
    } finally {
      if (isMountedRef.current) setIsAuditLogLoading(false)
    }
  }, [canViewAuditLog])

  const load = useCallback(async () => {
    setIsLoading(true)
    setIsAuditLogLoading(canViewAuditLog)
    try {
      const [settingsResponse, pendingInvitationsResponse] = await Promise.all([
        getWorkspaceSettings(),
        listPendingInvitations(),
      ])
      if (!isMountedRef.current) return
      applySettings(settingsResponse)
      setPendingInvitations(pendingInvitationsResponse)
      setErrorMessage(null)
    } catch (error) {
      if (!isMountedRef.current) return
      if (error instanceof WorkspaceSettingsApiError && error.status === 403) {
        setErrorMessage('You do not have access to Workspace settings.')
      } else {
        setErrorMessage(
          error instanceof Error ? error.message : 'Unable to load workspace settings.',
        )
      }
    } finally {
      if (isMountedRef.current) setIsLoading(false)
    }

    await refreshAuditLog()
  }, [applySettings, canViewAuditLog, refreshAuditLog])

  async function handleLoadOlderAuditLog() {
    if (!canViewAuditLog || !auditLogNextBeforeId || isLoadingOlderAuditLog) return
    setIsLoadingOlderAuditLog(true)
    try {
      const response = await listAuditLog(auditLogNextBeforeId)
      if (!isMountedRef.current) return
      setAuditLogEntries((current) => {
        const seen = new Set(current.map((entry) => entry.id))
        const nextItems = response.items.filter((entry) => !seen.has(entry.id))
        return [...current, ...nextItems]
      })
      setAuditLogNextBeforeId(response.next_before_id)
    } finally {
      if (isMountedRef.current) setIsLoadingOlderAuditLog(false)
    }
  }

  function handleModelSaved(config: ModelProviderResponse) {
    setModelState({ status: 'ready', config })
    setModelActionError(null)
    setIsModelDialogOpen(false)
  }

  async function handleResetModel() {
    if (!canManageWorkspace) return
    setIsResettingModel(true)
    setModelActionError(null)
    try {
      const config = await resetModelProvider()
      if (!isMountedRef.current) return
      setModelState({ status: 'ready', config })
      setIsResetModelConfirmOpen(false)
    } catch (error) {
      if (!isMountedRef.current) return
      setIsResetModelConfirmOpen(false)
      setModelActionError(error instanceof Error ? error.message : 'Unable to reset the model.')
    } finally {
      if (isMountedRef.current) setIsResettingModel(false)
    }
  }

  async function handleRevokeInvitation(invitationId: string) {
    if (!canManageWorkspace) return
    setIsRevokingInvitationId(invitationId)
    setPendingActionErrorMessage(null)

    try {
      await revokeInvitation(invitationId)
      if (!isMountedRef.current) return
      setPendingInvitations((current) =>
        current.filter((invitation) => invitation.id !== invitationId),
      )
    } catch (error) {
      if (!isMountedRef.current) return
      setPendingActionErrorMessage(
        error instanceof Error ? error.message : 'Unable to revoke invitation.',
      )
    } finally {
      if (isMountedRef.current) setIsRevokingInvitationId(null)
    }
  }

  async function handleRoleChange(memberId: string, role: WorkspaceRole) {
    if (!canManageWorkspace) return
    setIsSavingMemberId(memberId)
    setMemberActionErrorMessage(null)

    try {
      await updateWorkspaceMemberRole(memberId, role)
      if (!isMountedRef.current) return
      await refreshMembers()
    } catch (error) {
      if (!isMountedRef.current) return
      setMemberActionErrorMessage(
        error instanceof Error ? error.message : 'Unable to update member role.',
      )
    } finally {
      if (isMountedRef.current) setIsSavingMemberId(null)
    }
  }

  async function handleRevokeMember(memberId: string) {
    if (!canManageWorkspace) return
    setIsRevokingMemberId(memberId)
    setMemberActionErrorMessage(null)

    try {
      await revokeWorkspaceMember(memberId)
      if (!isMountedRef.current) return
      await refreshMembers()
    } catch (error) {
      if (!isMountedRef.current) return
      setMemberActionErrorMessage(
        error instanceof Error ? error.message : 'Unable to revoke member access.',
      )
    } finally {
      if (isMountedRef.current) setIsRevokingMemberId(null)
    }
  }

  async function handleTaggingChange(newTagging: string) {
    if (!canManageWorkspace || !settings) return
    const previousTagging = settings.workspace.tagging
    setSettings({ ...settings, workspace: { ...settings.workspace, tagging: newTagging } })
    setTaggingError(null)
    try {
      const updated = await patchWorkspaceTagging(newTagging)
      if (!isMountedRef.current) return
      setSettings({ ...settings, workspace: updated })
    } catch (error) {
      if (!isMountedRef.current) return
      setSettings({ ...settings, workspace: { ...settings.workspace, tagging: previousTagging } })
      setTaggingError(error instanceof Error ? error.message : 'Unable to update tagging.')
    }
  }

  function handleInvitationCreated(invitation: PendingInvitation) {
    setPendingInvitations((current) => [invitation, ...current])
    setPendingActionErrorMessage(null)
  }

  useEffect(() => {
    isMountedRef.current = true
    const timeoutId = window.setTimeout(() => {
      void load()
      void loadModelProvider()
    }, 0)

    return () => {
      isMountedRef.current = false
      window.clearTimeout(timeoutId)
    }
  }, [load, loadModelProvider])

  return (
    <main
      aria-label="Workspace settings page"
      className="workspace-settings-page min-h-screen bg-paper px-6 py-8 text-ink md:px-10"
    >
      <section className="mx-auto flex max-w-7xl flex-col gap-6">
        <Card className="overflow-visible rounded-none border-0 bg-transparent shadow-none">
            <CardHeader className="border-b border-rule bg-paper">
            <div className="flex flex-col gap-4 md:flex-row md:items-start md:justify-between">
              <div className="space-y-2">
                <SectionLabel>
                  Workspace administration
                </SectionLabel>
                <CardTitle className="admin-page-title" role="heading" aria-level={1}>
                  {settings?.workspace.name ?? 'Workspace settings'}
                </CardTitle>
                <CardDescription className="max-w-3xl text-base text-ink-soft">
                  Review workspace identity and current members before invitation and access changes.
                </CardDescription>
              </div>
              {canManageWorkspace && (
                <InviteMemberDialog disabled={isLoading} onCreated={handleInvitationCreated} />
              )}
            </div>
          </CardHeader>
          <CardContent className="grid gap-6 pt-6 md:grid-cols-3">
            {errorMessage ? (
              <div
                className="rounded-none border border-negative bg-raised px-4 py-3 text-sm text-ink md:col-span-3"
                role="alert"
              >
                {errorMessage}
              </div>
            ) : null}

            {isLoading ? (
              <div className="rounded-none border border-dashed border-rule bg-raised px-6 py-12 text-center text-ink-soft md:col-span-3">
                Loading workspace settings...
              </div>
            ) : settings ? (
              <>
                <div>
                  <SectionLabel>Slug</SectionLabel>
                  <p className="admin-code mt-2 text-sm font-medium text-ink">{settings.workspace.slug}</p>
                </div>
                <div>
                  <SectionLabel>Tagging</SectionLabel>
                  {(() => {
                    if (canManageWorkspace) {
                      return (
                        <>
                          <div
                            role="group"
                            aria-label="Workspace tagging"
                            className="mt-2 flex gap-1"
                          >
                            {(['internal', 'external'] as const).map((option) => (
                              <button
                                key={option}
                                type="button"
                                aria-pressed={settings.workspace.tagging === option}
                                onClick={() => void handleTaggingChange(option)}
                                className={`rounded-none px-3 py-1 text-sm font-medium capitalize transition-colors ${
                                  settings.workspace.tagging === option
                                    ? 'bg-ink text-paper'
                                    : 'bg-raised text-ink-soft hover:text-ink'
                                }`}
                              >
                                {option.charAt(0).toUpperCase() + option.slice(1)}
                              </button>
                            ))}
                          </div>
                          {taggingError ? (
                            <p className="mt-1 text-xs text-negative">{taggingError}</p>
                          ) : null}
                        </>
                      )
                    }
                    return (
                      <p
                        aria-label="Workspace tagging"
                        className="mt-2 text-sm font-medium capitalize text-ink"
                      >
                        {settings.workspace.tagging}
                      </p>
                    )
                  })()}
                </div>
                <div>
                  <SectionLabel>Created</SectionLabel>
                  <p className="mt-2 text-sm font-medium text-ink">
                    {formatTimestamp(settings.workspace.created_at)}
                  </p>
                </div>
              </>
            ) : null}
          </CardContent>
        </Card>

        {canManageWorkspace ? (
          <Card className="overflow-hidden border-rule bg-paper">
            <CardHeader className="border-b border-rule bg-paper">
              <div className="flex flex-col gap-4 md:flex-row md:items-start md:justify-between">
                <div className="space-y-2">
                  <SectionLabel>Model</SectionLabel>
                  <CardTitle className="admin-section-title" role="heading" aria-level={2}>
                    Workspace model
                  </CardTitle>
                  <CardDescription className="text-base text-ink-soft">
                    The model that answers questions for this workspace.
                  </CardDescription>
                </div>
                {modelState.status === 'ready' && !modelState.config.locked ? (
                  <Button type="button" variant="outline" onClick={() => setIsModelDialogOpen(true)}>
                    Edit model
                  </Button>
                ) : null}
              </div>
            </CardHeader>
            <CardContent className="grid gap-6 pt-6">
              {modelActionError ? (
                <div className="rounded-none border border-negative bg-raised px-4 py-3 text-sm text-ink" role="alert">
                  {modelActionError}
                </div>
              ) : null}
              {modelState.status === 'loading' ? (
                <div className="rounded-none border border-dashed border-rule bg-raised px-6 py-12 text-center text-ink-soft">
                  Loading the workspace model...
                </div>
              ) : modelState.status === 'error' ? (
                <div className="rounded-none border border-negative bg-raised px-4 py-3 text-sm text-ink" role="alert">
                  {modelState.message}
                </div>
              ) : (
                <ModelSummary
                  config={modelState.config}
                  onResetRequested={() => setIsResetModelConfirmOpen(true)}
                />
              )}
              {/* Remount when the saved model changes, so the checks reload and an
                  earlier check is no longer shown as the current model's. */}
              <ModelCheckPanel
                key={modelState.status === 'ready' ? modelConfigKey(modelState.config) : 'pending'}
                onCheckFinished={() => void loadModelProvider()}
              />
            </CardContent>
          </Card>
        ) : null}

        <Card className="overflow-hidden border-rule bg-paper">
          <CardHeader className="border-b border-rule bg-paper">
            <SectionLabel>Invitations</SectionLabel>
            <CardTitle className="admin-section-title" role="heading" aria-level={2}>
              Pending invites
            </CardTitle>
            <CardDescription className="text-base text-ink-soft">
              To replace a lost link, revoke the pending invite and create a new one.
            </CardDescription>
          </CardHeader>
          <CardContent className="pt-6">
            {pendingActionErrorMessage ? (
              <div className="mb-4 rounded-none border border-negative bg-raised px-4 py-3 text-sm text-ink">
                {pendingActionErrorMessage}
              </div>
            ) : null}

            {isLoading ? (
              <div className="rounded-none border border-dashed border-rule bg-raised px-6 py-12 text-center text-ink-soft">
                Loading pending invitations...
              </div>
            ) : pendingInvitations.length === 0 ? (
              <div className="border-t border-rule px-6 py-12 text-center text-ink-soft">
                No pending invitations.
              </div>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead>Email</TableHead>
                    <TableHead>Role</TableHead>
                    <TableHead>Created</TableHead>
                    <TableHead>Expires</TableHead>
                    {canManageWorkspace ? (
                      <TableHead className="text-right">Action</TableHead>
                    ) : null}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {pendingInvitations.map((invitation) => (
                    <TableRow key={invitation.id}>
                      <TableCell className="font-medium text-ink">{invitation.email}</TableCell>
                      <TableCell>
                        <Badge variant="secondary" className="capitalize">
                          {invitation.role}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-ink-soft">
                        {formatTimestamp(invitation.created_at)}
                      </TableCell>
                      <TableCell className="text-ink-soft">
                        {formatTimestamp(invitation.expires_at)}
                      </TableCell>
                      {canManageWorkspace ? (
                        <TableCell className="text-right">
                          <Button
                            type="button"
                            variant="ghost"
                            disabled={isRevokingInvitationId === invitation.id}
                            aria-label={`Revoke ${invitation.email}`}
                            onClick={() => void handleRevokeInvitation(invitation.id)}
                          >
                            {isRevokingInvitationId === invitation.id ? 'Revoking...' : 'Revoke'}
                          </Button>
                        </TableCell>
                      ) : null}
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </CardContent>
        </Card>

        <Card className="overflow-hidden border-rule bg-paper">
          <CardHeader className="border-b border-rule bg-paper">
            <SectionLabel>Members</SectionLabel>
            <CardTitle className="admin-section-title" role="heading" aria-level={2}>
              Current access
            </CardTitle>
            <CardDescription className="text-base text-ink-soft">
              Live membership data for the active workspace.
            </CardDescription>
          </CardHeader>
          <CardContent className="pt-6">
            {memberActionErrorMessage ? (
              <div className="mb-4 rounded-none border border-negative bg-raised px-4 py-3 text-sm text-ink">
                {memberActionErrorMessage}
              </div>
            ) : null}

            {isLoading ? (
              <div className="rounded-none border border-dashed border-rule bg-raised px-6 py-12 text-center text-ink-soft">
                Loading members...
              </div>
            ) : settings && settings.members.length === 0 ? (
                <div className="border-t border-rule px-6 py-12 text-center text-ink-soft">
                No workspace members found.
              </div>
            ) : settings ? (
              <Table>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead>Member</TableHead>
                    <TableHead>Email</TableHead>
                    <TableHead>Role</TableHead>
                    <TableHead>Joined</TableHead>
                    {canManageWorkspace ? (
                      <TableHead className="text-right">Access controls</TableHead>
                    ) : null}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {settings.members.map((member) => (
                    <TableRow key={member.id}>
                      <TableCell className="font-medium text-ink">
                        {member.display_name}
                      </TableCell>
                      <TableCell className="text-ink-soft">{member.email}</TableCell>
                      <TableCell>
                        <Badge variant="secondary" className="capitalize">
                          {member.role}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-ink-soft">
                        {formatTimestamp(member.joined_at)}
                      </TableCell>
                      {canManageWorkspace ? (
                        <TableCell className="text-right">
                          <div className="flex flex-col items-end gap-2 md:flex-row md:justify-end">
                          <label className="sr-only" htmlFor={`member-role-${member.id}`}>
                            Role for {member.email}
                          </label>
                          <Select
                            id={`member-role-${member.id}`}
                            aria-label={`Role for ${member.email}`}
                            className="min-w-32"
                            options={[
                              { value: 'admin', label: 'Admin' },
                              { value: 'member', label: 'Member' },
                              { value: 'viewer', label: 'Viewer' },
                            ]}
                            value={memberRoleDrafts[member.id] ?? member.role}
                            onValueChange={(role) =>
                              setMemberRoleDrafts((current) => ({
                                ...current,
                                [member.id]: role as WorkspaceRole,
                              }))
                            }
                          />
                          <Button
                            type="button"
                            variant="outline"
                            disabled={
                              isSavingMemberId === member.id ||
                              isRevokingMemberId === member.id ||
                              (memberRoleDrafts[member.id] ?? member.role) === member.role
                            }
                            aria-label={`Save role for ${member.email}`}
                            onClick={() =>
                              void handleRoleChange(
                                member.id,
                                memberRoleDrafts[member.id] ?? member.role,
                              )
                            }
                          >
                            {isSavingMemberId === member.id ? 'Saving...' : 'Save role'}
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            disabled={
                              isSavingMemberId === member.id ||
                              isRevokingMemberId === member.id
                            }
                            aria-label={`Revoke access for ${member.email}`}
                            onClick={() =>
                              setRevokeConfirmMember({
                                id: member.id,
                                email: member.email,
                              })
                            }
                          >
                            {isRevokingMemberId === member.id ? 'Revoking...' : 'Revoke access'}
                          </Button>
                          </div>
                        </TableCell>
                      ) : null}
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ) : null}
          </CardContent>
        </Card>
        {canViewAuditLog ? (
          <Card className="overflow-hidden border-rule bg-paper">
          <CardHeader className="border-b border-rule bg-paper">
            <div className="flex flex-col gap-4 md:flex-row md:items-start md:justify-between">
              <div className="space-y-2">
                <SectionLabel>Governance</SectionLabel>
                <CardTitle className="admin-section-title" role="heading" aria-level={2}>
                  Audit log
                </CardTitle>
                <CardDescription className="text-base text-ink-soft">
                  Review access, sharing and exports. Open an event for its IDs.
                </CardDescription>
              </div>
              <div className="flex flex-wrap gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={isAuditLogLoading || isLoadingOlderAuditLog}
                  onClick={() => void refreshAuditLog()}
                >
                  Refresh log
                </Button>
                <Button asChild variant="outline" size="sm">
                  <a href={getAuditLogExportUrl()} download>Export CSV</a>
                </Button>
              </div>
            </div>
          </CardHeader>
          <CardContent className="pt-6">
            {auditLogError ? (
              <div className="rounded-none border border-dashed border-rule bg-raised px-6 py-12 text-center text-ink-soft">
                {auditLogError}
              </div>
            ) : isAuditLogLoading ? (
              <div className="rounded-none border border-dashed border-rule bg-raised px-6 py-12 text-center text-ink-soft">
                Loading audit log...
              </div>
            ) : auditLogEntries.length === 0 ? (
              <div className="rounded-none border border-dashed border-rule bg-raised px-6 py-12 text-center text-ink-soft">
                No recent audit log events.
              </div>
            ) : (
              <>
                <AuditActivityList entries={auditLogEntries} />
                {auditLogNextBeforeId !== null && (
                  <div className="mt-4 flex justify-center">
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={handleLoadOlderAuditLog}
                      disabled={isLoadingOlderAuditLog}
                      className="text-ink-soft"
                    >
                      {isLoadingOlderAuditLog ? 'Loading...' : 'Load older'}
                    </Button>
                  </div>
                )}
              </>
            )}
          </CardContent>
          </Card>
        ) : null}
      </section>
      {canManageWorkspace && modelState.status === 'ready' && !modelState.config.locked ? (
        <ModelProviderDialog
          open={isModelDialogOpen}
          onOpenChange={setIsModelDialogOpen}
          current={modelState.config}
          onSaved={handleModelSaved}
        />
      ) : null}
      {canManageWorkspace ? (
        <Dialog
          open={isResetModelConfirmOpen}
          onOpenChange={(open) => {
            if (!open) setIsResetModelConfirmOpen(false)
          }}
        >
          <DialogContent className="workspace-settings-dialog">
            <DialogHeader>
              <DialogTitle>Reset to install default</DialogTitle>
              <DialogDescription>
                This removes the workspace model and any saved key. Answers will use the install
                default model.
              </DialogDescription>
            </DialogHeader>
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => setIsResetModelConfirmOpen(false)}
              >
                Cancel
              </Button>
              <Button
                type="button"
                variant="destructive"
                disabled={isResettingModel}
                onClick={() => void handleResetModel()}
              >
                {isResettingModel ? 'Resetting...' : 'Reset model'}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      ) : null}
      {canManageWorkspace ? (
        <Dialog
          open={revokeConfirmMember !== null}
          onOpenChange={(open) => {
            if (!open) setRevokeConfirmMember(null)
          }}
        >
          <DialogContent className="workspace-settings-dialog">
          <DialogHeader>
            <DialogTitle>Revoke workspace access</DialogTitle>
            <DialogDescription>
              Are you sure you want to revoke access for{' '}
              <span className="font-medium text-ink">
                {revokeConfirmMember?.email}
              </span>
              ? They will lose access to all datasets, dashboards, and conversations in
              this workspace.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={() => setRevokeConfirmMember(null)}
            >
              Cancel
            </Button>
            <Button
              type="button"
              onClick={() => {
                if (revokeConfirmMember) {
                  void handleRevokeMember(revokeConfirmMember.id)
                }
                setRevokeConfirmMember(null)
              }}
            >
              Revoke access
            </Button>
          </DialogFooter>
          </DialogContent>
        </Dialog>
      ) : null}
    </main>
  )
}
