import { useEffect, useState, type ReactNode } from 'react'

import {
  DatasetSettingsApiError,
  listDatasetAccess,
  revokeDatasetAccess,
  setDatasetAccess,
  type DatasetAccessMember,
  type DatasetSettingsRecord,
} from '@/features/dataset-settings/api'

type CapKey = keyof Pick<DatasetSettingsRecord, 'can_view_trace' | 'can_edit_semantic_layer'>

type CapEntry = {
  key: CapKey
  label: string
  description: string
  icon: ReactNode
}

const CAPS: CapEntry[] = [
  {
    key: 'can_view_trace',
    label: 'View trace',
    description:
      'Open the trace debugger on any assistant message to see exactly what the agent did.',
    icon: <TraceIcon />,
  },
  {
    key: 'can_edit_semantic_layer',
    label: 'Edit semantic layer',
    description: 'Modify table narrative, per-column context, metrics, and glossary entries.',
    icon: <SemanticEditIcon />,
  },
]

export function AccessTab({ dataset }: { dataset: DatasetSettingsRecord }) {
  const [memberState, setMemberState] = useState<{
    datasetId: string
    members: DatasetAccessMember[] | null
  }>({
    datasetId: dataset.id,
    members: dataset.can_manage_access ? null : [],
  })
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [pendingMemberId, setPendingMemberId] = useState<string | null>(null)
  const members =
    memberState.datasetId === dataset.id
      ? memberState.members
      : dataset.can_manage_access
        ? null
        : []

  useEffect(() => {
    if (!dataset.can_manage_access) {
      return
    }

    let cancelled = false

    void listDatasetAccess(dataset.id)
      .then((loaded) => {
        if (!cancelled) {
          setMemberState({ datasetId: dataset.id, members: loaded })
          setErrorMessage(null)
        }
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setMemberState({ datasetId: dataset.id, members: [] })
          setErrorMessage(readErrorMessage(error))
        }
      })

    return () => {
      cancelled = true
    }
  }, [dataset.can_manage_access, dataset.id])

  function updateMemberDraft(
    memberId: string,
    next: Partial<Pick<DatasetAccessMember, 'can_view' | 'can_chat'>>,
  ) {
    setMemberState((current) => ({
      datasetId: current.datasetId,
      members:
        current.members?.map((member) =>
          member.id === memberId ? { ...member, ...next } : member,
        ) ?? current.members,
    }))
  }

  // Toggling View off revokes outright (chat can never survive without view).
  // Toggling View on writes through, guarding chat to false for viewers —
  // the same guard the old explicit-Save path applied.
  async function handleViewToggle(member: DatasetAccessMember) {
    const previous = { can_view: member.can_view, can_chat: member.can_chat }
    setPendingMemberId(member.id)
    setErrorMessage(null)

    if (member.can_view) {
      updateMemberDraft(member.id, { can_view: false, can_chat: false })
      try {
        await revokeDatasetAccess(dataset.id, member.id)
      } catch (error) {
        updateMemberDraft(member.id, previous)
        setErrorMessage(readErrorMessage(error))
      } finally {
        setPendingMemberId(null)
      }
      return
    }

    updateMemberDraft(member.id, { can_view: true })
    try {
      const updated = await setDatasetAccess(dataset.id, member.id, {
        can_view: true,
        can_chat: member.role === 'viewer' ? false : member.can_chat,
      })
      updateMemberDraft(member.id, { can_view: updated.can_view, can_chat: updated.can_chat })
    } catch (error) {
      updateMemberDraft(member.id, previous)
      setErrorMessage(readErrorMessage(error))
    } finally {
      setPendingMemberId(null)
    }
  }

  // Toggling Chat on implies View on. Toggling Chat off leaves View untouched.
  // Both write through with the same viewer guard as the View handler.
  async function handleChatToggle(member: DatasetAccessMember) {
    if (member.role === 'viewer') {
      return
    }

    const previous = { can_view: member.can_view, can_chat: member.can_chat }
    const nextChat = !member.can_chat
    const nextView = nextChat ? true : member.can_view
    setPendingMemberId(member.id)
    setErrorMessage(null)
    updateMemberDraft(member.id, { can_view: nextView, can_chat: nextChat })

    try {
      const updated = await setDatasetAccess(dataset.id, member.id, {
        can_view: nextView,
        can_chat: nextChat,
      })
      updateMemberDraft(member.id, { can_view: updated.can_view, can_chat: updated.can_chat })
    } catch (error) {
      updateMemberDraft(member.id, previous)
      setErrorMessage(readErrorMessage(error))
    } finally {
      setPendingMemberId(null)
    }
  }

  return (
    <div className="grid gap-[18px]">
      <section>
        <div className="ds-eyebrow" style={{ marginBottom: 11 }}>
          What you can do here
        </div>
        <div className="grid grid-cols-3 gap-3">
          {CAPS.map(({ key, label, description, icon }) => {
            const granted = dataset[key]
            return (
              <div
                key={key}
                className="flex flex-col gap-[9px] border border-[var(--rule)] bg-[var(--raised)]"
                style={{ padding: '15px 16px' }}
              >
                <div className="flex items-center gap-[9px]">
                  <span className="grid h-[26px] w-[26px] shrink-0 place-items-center ds-inline-56">
                    {icon}
                  </span>
                  <span className="text-[length:var(--text-ui)] font-[var(--text-emphasis-weight)] text-[var(--ink)]">
                    {label}
                  </span>
                  <div className="flex-1" />
                  <span
                    className="ds-access-grant grid h-[18px] w-[18px] place-items-center"
                    data-granted={granted ? '1' : '0'}
                  >
                    {granted ? <CheckGlyph /> : <DashGlyph />}
                  </span>
                  <span className="sr-only">{granted ? 'Granted' : 'Not granted'}</span>
                </div>
                <p className="text-[length:var(--text-meta)] leading-[var(--text-ui-line)] text-[var(--muted)]">
                  {description}
                </p>
              </div>
            )
          })}
        </div>
      </section>

      <section
        className="flex items-center gap-[14px] border border-[var(--rule)] bg-[var(--raised)]"
        style={{ padding: '15px 18px' }}
      >
        <span className="grid h-8 w-8 shrink-0 place-items-center ds-inline-57">
          <RefreshIcon />
        </span>
        <div className="min-w-0">
          <div className="text-[length:var(--text-ui)] font-[var(--text-emphasis-weight)] text-[var(--ink)]">
            Automatic refresh
          </div>
          <div className="mt-0.5 text-[length:var(--text-meta)] text-[var(--muted)]">
            {dataset.dataset_refresh_paused
              ? 'Drift detection and Kept Answer refresh are paused for this Dataset.'
              : 'Drift detection runs on schedule; Kept Answers refresh on their cadence.'}
          </div>
        </div>
        <div className="flex-1" />
        <span
          className="ds-refresh-state text-[length:var(--text-small)] font-[var(--text-ui-weight)]"
          data-active={dataset.dataset_refresh_paused ? '0' : '1'}
        >
          {dataset.dataset_refresh_paused ? 'Paused' : 'Active'}
        </span>
        {/*
          Read-only status indicator (deliberate deviation from the comp's
          togglePause button): dataset_refresh_paused has no PATCH endpoint,
          so this is a plain span, not a button — not focusable, not
          clickable, and invisible to assistive tech. The "Active"/"Paused"
          text above already carries the state for screen readers.
        */}
        <span
          aria-hidden="true"
          className="ds-switch"
          data-on={dataset.dataset_refresh_paused ? '0' : '1'}
        >
          <i />
        </span>
      </section>

      {dataset.can_manage_access ? (
        <section className="overflow-hidden border border-[var(--rule)]">
          <div className="border-b border-[var(--rule)]" style={{ padding: '14px 18px' }}>
            <div className="text-[length:var(--text-ui)] font-[var(--text-emphasis-weight)] text-[var(--ink)]">
              Member access
            </div>
            <p className="mt-0.5 text-[length:var(--text-meta)] text-[var(--muted)]">
              Members with view access can read dataset conversations. Chat access lets them ask
              questions. Viewers cannot open conversations. Only report editors can read the
              conversation used to build a report.
            </p>
          </div>

          {errorMessage ? (
            <div
              className="border-b border-[var(--rule)] text-[length:var(--text-ui)] text-[var(--negative)]"
              style={{ padding: '12px 18px' }}
            >
              {errorMessage}
            </div>
          ) : null}

          {members === null ? (
            <div
              className="text-[length:var(--text-ui)] text-[var(--ink-soft)]"
              style={{ padding: '14px 18px' }}
            >
              Loading member access...
            </div>
          ) : members.length === 0 ? (
            <div
              className="text-[length:var(--text-ui)] text-[var(--ink-soft)]"
              style={{ padding: '14px 18px' }}
            >
              No non-admin workspace members yet.
            </div>
          ) : (
            <>
              <div
                className="grid items-center gap-[14px] border-b border-[var(--rule)]"
                style={{ gridTemplateColumns: '1fr 120px 90px 90px', padding: '10px 18px' }}
              >
                <span className="ds-hcell">Member</span>
                <span className="ds-hcell">Role</span>
                <span className="ds-hcell text-center">View</span>
                <span className="ds-hcell text-center">Conversations</span>
              </div>
              {members.map((member) => {
                const isPending = pendingMemberId === member.id
                const chatDisabled = member.role === 'viewer'

                return (
                  <div
                    key={member.id}
                    className="grid items-center gap-[14px] border-b border-[var(--rule)] last:border-b-0"
                    style={{ gridTemplateColumns: '1fr 120px 90px 90px', padding: '13px 18px' }}
                  >
                    <div className="flex min-w-0 items-center gap-[11px]">
                      <span
                        aria-hidden="true"
                        className="grid h-8 w-8 shrink-0 place-items-center text-[length:var(--text-meta)] font-[var(--text-emphasis-weight)] ds-inline-58"
                      >
                        {initialsFor(member.display_name)}
                      </span>
                      <div className="min-w-0">
                        <div className="truncate text-[length:var(--text-ui)] font-[var(--text-emphasis-weight)] text-[var(--ink)]">
                          {member.display_name}
                        </div>
                        <div className="ds-access-member-email truncate text-[length:var(--text-meta)] text-[var(--muted)]">
                          {member.email}
                        </div>
                      </div>
                    </div>
                    <span>
                      <span
                        className="dx-pill ds-inline-59"
                        data-tone="ghost"
                        style={{ height: 21 }}
                      >
                        {capitalize(member.role)}
                      </span>
                    </span>
                    <span className="flex justify-center">
                      <button
                        aria-checked={member.can_view}
                        aria-label={`View access for ${member.email}`}
                        className="ds-switch"
                        data-on={member.can_view ? '1' : '0'}
                        disabled={isPending}
                        role="switch"
                        type="button"
                        onClick={() => void handleViewToggle(member)}
                      >
                        <i />
                      </button>
                    </span>
                    <span className="flex justify-center">
                      <button
                        aria-checked={member.can_chat}
                        aria-label={`Chat access for ${member.email}`}
                        className="ds-switch"
                        data-lock={chatDisabled ? '1' : undefined}
                        data-on={member.can_chat ? '1' : '0'}
                        disabled={isPending || chatDisabled}
                        role="switch"
                        type="button"
                        onClick={() => void handleChatToggle(member)}
                      >
                        <i />
                      </button>
                    </span>
                  </div>
                )
              })}
            </>
          )}
        </section>
      ) : null}
    </div>
  )
}

function initialsFor(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean)
  if (parts.length === 0) {
    return '?'
  }
  if (parts.length === 1) {
    return parts[0]!.slice(0, 2).toUpperCase()
  }
  return `${parts[0]![0]}${parts[parts.length - 1]![0]}`.toUpperCase()
}

function capitalize(value: string): string {
  return value.length === 0 ? value : `${value[0]!.toUpperCase()}${value.slice(1)}`
}

function readErrorMessage(error: unknown): string {
  if (error instanceof DatasetSettingsApiError) {
    return error.message
  }
  if (error instanceof Error) {
    return error.message
  }
  return 'Unable to update dataset access.'
}

function TraceIcon() {
  return (
    <svg
      aria-hidden="true"
      fill="none"
      height={15}
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
      strokeWidth={1.9}
      viewBox="0 0 24 24"
      width={15}
    >
      <path d="M9 18l6-6-6-6" />
    </svg>
  )
}

function SemanticEditIcon() {
  return (
    <svg
      aria-hidden="true"
      fill="none"
      height={15}
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
      strokeWidth={1.9}
      viewBox="0 0 24 24"
      width={15}
    >
      <path d="M12 20h9" />
      <path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z" />
    </svg>
  )
}

function RefreshIcon() {
  return (
    <svg
      aria-hidden="true"
      fill="none"
      height={16}
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
      strokeWidth={1.9}
      viewBox="0 0 24 24"
      width={16}
    >
      <path d="M3 12a9 9 0 0 1 15-6.7L21 8" />
      <path d="M21 3v5h-5M21 12a9 9 0 0 1-15 6.7L3 16" />
      <path d="M3 21v-5h5" />
    </svg>
  )
}

function CheckGlyph() {
  return (
    <svg
      aria-hidden="true"
      fill="none"
      height={11}
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
      strokeWidth={3}
      viewBox="0 0 24 24"
      width={11}
    >
      <path d="M5 12l5 5L20 6" />
    </svg>
  )
}

function DashGlyph() {
  return (
    <svg
      aria-hidden="true"
      fill="none"
      height={11}
      stroke="currentColor"
      strokeLinecap="round"
      strokeWidth={3}
      viewBox="0 0 24 24"
      width={11}
    >
      <path d="M5 12h14" />
    </svg>
  )
}
