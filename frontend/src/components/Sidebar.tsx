import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { NavLink, Link } from 'react-router-dom'
import {
  Database,
  Plug,
  KeyRound,
  Link2,
  Briefcase,
  GitBranch,
  LayoutGrid,
  MessageSquare,
  Bookmark,
  LayoutDashboard,
  Settings,
  User,
  Check,
  ChevronDown,
  ChevronRight,
  ChevronLeft,
  MoreVertical,
  LogOut,
  SlidersHorizontal,
  Palette,
} from 'lucide-react'

import type { AuthSession, Membership } from '@/features/auth/api'
import { listMemberships } from '@/features/auth/api'
import { AccountSecurityDialog } from '@/features/auth/AccountSecurityDialog'
import { McpTokensDialog } from '@/features/auth/McpTokensDialog'
import { isRoutePatternAllowed, routePath } from '@/lib/routePolicy'
import { useCapabilities } from '@/lib/useCapabilities'
import { useDatasetContext } from '@/lib/useDatasetContext'
import { useSidebarCounts } from '@/lib/useSidebarCounts'
import { useWorkspaceSwitch } from '@/lib/useWorkspaceSwitch'
import { workspaceSwitchErrorCopy } from '@/lib/workspaceSwitch'
import {
  useWorkspaceSwitchGuard,
  type WorkspaceSwitchGuard,
} from '@/lib/workspaceSwitchGuard'
import { DatasetSwitcherPopover } from '@/components/DatasetSwitcherPopover'
import { Button } from '@/components/ui/button'
import { EtchBILogo } from '@/components/EtchBILogo'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'


interface SidebarProps {
  activePath: string
  collapsed?: boolean
  onToggle?: () => void
  workspaceName?: string
  userEmail?: string
  /** Display-only — the raw backend role string (`admin`/`member`/`viewer`).
   * Shown alongside the Workspace name; presentation logic must still branch
   * on capabilities, never on this. */
  role?: string
  /**
   * UX-004: the caller's real session. `null`/`undefined` (the dev
   * bootstrap-auth fallback, or a caller that hasn't wired this yet) hides
   * the account-area Workspace switcher entirely — there is no live cookie
   * behind bootstrap auth for `/api/auth/memberships` to resolve against,
   * and nothing to switch between in that mode anyway.
   */
  session?: AuthSession | null
  onSignOut?: () => void | Promise<void>
  /** Called once a switch's session has rehydrated — see
   * `useWorkspaceSwitch`'s `onSessionRehydrated`. Required for the switcher
   * to render (no-op otherwise; see `session` above). */
  onWorkspaceSwitched?: (session: AuthSession) => void
  /** Called after the target destination navigation has been requested. */
  onWorkspaceSwitchCompleted?: (session: AuthSession, destination: string) => void
  /** Server-controlled ADR 0011 rollout gate. */
  workspaceSwitchingEnabled?: boolean
  /** One-shot focus handoff from App after a Workspace-keyed shell remount. */
  focusWorkspaceMenuOnMount?: boolean
  onWorkspaceMenuFocused?: () => void
}

function capitalizeRole(role: string): string {
  return role.length === 0 ? role : role.charAt(0).toUpperCase() + role.slice(1)
}

function navClass({ isActive }: { isActive: boolean }) {
  return ['sidebar-item', isActive ? 'active' : ''].filter(Boolean).join(' ')
}

function itemStyle(collapsed: boolean): React.CSSProperties {
  return {
    display: 'flex',
    alignItems: 'center',
    gap: collapsed ? 0 : 10,
    justifyContent: collapsed ? 'center' : 'flex-start',
    padding: collapsed ? '8px 0' : '7px 10px',
    width: '100%',
  }
}

interface CollapsibleGroupProps {
  label: string
  collapsed: boolean
  /** True when this group contains the currently active route — it renders
   * open regardless of the manual toggle state, so a permitted active route
   * never hides inside a collapsed group (UX-006 Slice B item 2). */
  forceOpen?: boolean
  children: React.ReactNode
}

function CollapsibleGroup({
  label,
  collapsed: sidebarCollapsed,
  forceOpen = false,
  children,
}: CollapsibleGroupProps) {
  const [manuallyOpened, setManuallyOpened] = useState(false)
  const open = forceOpen || manuallyOpened

  if (sidebarCollapsed) {
    return <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>{children}</div>
  }

  return (
    <div>
      <button
        className="sidebar-collapsible-trigger"
        onClick={() => setManuallyOpened((v) => !v)}
        aria-expanded={open}
      >
        <span>{label}</span>
        {open ? <ChevronDown size={14} aria-hidden /> : <ChevronRight size={14} aria-hidden />}
      </button>
      {open && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>{children}</div>
      )}
    </div>
  )
}

function CountBadge({ count }: { count: number }) {
  if (count === 0) return null
  return (
    <span
      aria-label={`${count} items`}
      className="sidebar-count"
    >
      {count}
    </span>
  )
}

export function Sidebar({
  activePath,
  collapsed = false,
  onToggle,
  workspaceName,
  userEmail,
  role,
  session = null,
  onSignOut,
  onWorkspaceSwitched,
  onWorkspaceSwitchCompleted,
  workspaceSwitchingEnabled = false,
  focusWorkspaceMenuOnMount = false,
  onWorkspaceMenuFocused,
}: SidebarProps) {
  const datasetCtx = useDatasetContext()
  const { hasCapability } = useCapabilities()
  const counts = useSidebarCounts(
    datasetCtx?.datasetId ?? null,
    hasCapability,
    datasetCtx?.canChat === true,
  )

  // UX-004: the account-area Workspace switcher. Memberships are fetched
  // lazily on menu open (same convention as `DatasetSwitcherPopover`) rather
  // than on every Sidebar mount, so a session that never opens this menu
  // never issues the request.
  const [menuOpen, setMenuOpen] = useState(false)
  const [signOut, setSignOut] = useState<'idle' | 'pending' | 'failed'>('idle')
  const [tokensOpen, setTokensOpen] = useState(false)
  const [securityOpen, setSecurityOpen] = useState(false)
  const workspaceMenuTriggerRef = useRef<HTMLButtonElement>(null)
  useLayoutEffect(() => {
    if (!focusWorkspaceMenuOnMount || workspaceMenuTriggerRef.current === null) return
    workspaceMenuTriggerRef.current.focus()
    onWorkspaceMenuFocused?.()
  }, [focusWorkspaceMenuOnMount, onWorkspaceMenuFocused])
  const [memberships, setMemberships] = useState<Membership[] | null>(null)
  const [membershipLoadError, setMembershipLoadError] = useState(false)
  const workspaceSwitchGuard = useWorkspaceSwitchGuard()
  const activeWorkspaceSwitchGuardRef = useRef(workspaceSwitchGuard)
  useLayoutEffect(() => {
    activeWorkspaceSwitchGuardRef.current = workspaceSwitchGuard
    return () => {
      if (activeWorkspaceSwitchGuardRef.current === workspaceSwitchGuard) {
        activeWorkspaceSwitchGuardRef.current = null
      }
    }
  }, [workspaceSwitchGuard])
  const [pendingWorkspaceSwitch, setPendingWorkspaceSwitch] = useState<{
    membership: Membership
    guard: WorkspaceSwitchGuard
  } | null>(null)
  const [isGuardedSwitchConfirming, setIsGuardedSwitchConfirming] = useState(false)
  const isMountedRef = useRef(true)
  useEffect(() => {
    isMountedRef.current = true
    return () => {
      isMountedRef.current = false
    }
  }, [])
  const canSwitchWorkspace =
    workspaceSwitchingEnabled && session !== null && onWorkspaceSwitched !== undefined
  const { isSwitching, error: switchError, switchTo, clearError } = useWorkspaceSwitch(
    onWorkspaceSwitched ?? (() => {}),
    onWorkspaceSwitchCompleted,
  )

  function loadWorkspaceMemberships() {
    setMemberships(null)
    setMembershipLoadError(false)
    listMemberships()
      .then(setMemberships)
      .catch(() => setMembershipLoadError(true))
  }

  function handleMenuOpenChange(next: boolean) {
    setMenuOpen(next)
    if (next && canSwitchWorkspace) {
      clearError()
      loadWorkspaceMemberships()
    }
  }

  async function signOutFromMenu() {
    if (signOut === 'pending') return
    setSignOut('pending')
    try {
      await onSignOut?.()
      setSignOut('idle')
      setMenuOpen(false)
    } catch {
      setSignOut('failed')
    }
  }

  function handleWorkspaceSelection(membership: Membership) {
    if (membership.is_current) return
    if (workspaceSwitchGuard !== null) {
      workspaceSwitchGuard.pause()
      setPendingWorkspaceSwitch({ membership, guard: workspaceSwitchGuard })
      return
    }
    void switchTo(membership.workspace_id)
  }

  function cancelPendingWorkspaceSwitch() {
    if (isGuardedSwitchConfirming) return
    const pending = pendingWorkspaceSwitch
    const activeGuard = activeWorkspaceSwitchGuardRef.current
    if (pending && activeGuard?.scopeId === pending.guard.scopeId) {
      activeGuard.resume()
    }
    setPendingWorkspaceSwitch(null)
  }

  async function confirmPendingWorkspaceSwitch() {
    const pending = pendingWorkspaceSwitch
    if (pending === null || isGuardedSwitchConfirming) return
    setIsGuardedSwitchConfirming(true)
    const outcome = await switchTo(pending.membership.workspace_id)
    if (outcome === 'rejected') {
      const activeGuard = activeWorkspaceSwitchGuardRef.current
      if (activeGuard?.scopeId === pending.guard.scopeId) {
        activeGuard.resume()
      }
    }
    if (isMountedRef.current) {
      setPendingWorkspaceSwitch(null)
      setIsGuardedSwitchConfirming(false)
    }
  }

  const workspaceGroupItems = [
    { pattern: '/connections', to: routePath('connections'), icon: <Plug size={16} aria-hidden />, label: 'Connections' },
  ].filter((item) => isRoutePatternAllowed(item.pattern, hasCapability))
  const workspaceGroupActive = workspaceGroupItems.some((item) => activePath.startsWith(item.to))

  const adminGroupItems = [
    { pattern: '/admin/jobs', to: routePath('adminJobs'), icon: <Briefcase size={16} aria-hidden />, label: 'Jobs' },
    {
      pattern: '/admin/widget-catalog',
      to: routePath('adminWidgetCatalog'),
      icon: <LayoutGrid size={16} aria-hidden />,
      label: 'Widget catalog',
    },
    { pattern: '/admin/versions', to: routePath('adminVersions'), icon: <GitBranch size={16} aria-hidden />, label: 'Versions' },
  ].filter((item) => isRoutePatternAllowed(item.pattern, hasCapability))
  const adminGroupActive = adminGroupItems.some((item) => activePath.startsWith(item.to))

  const canViewDatasetSettings = isRoutePatternAllowed(
    '/datasets/:datasetId/settings',
    hasCapability,
  )
  const canManageWorkspace = isRoutePatternAllowed('/workspace/settings', hasCapability)

  return (
    <aside
      aria-label="Workspace sidebar"
      className={['sidebar-shell', collapsed ? 'is-collapsed' : ''].filter(Boolean).join(' ')}
      style={{
        width: collapsed ? 56 : 260,
        // A flex item's `min-width` defaults to `auto`, i.e. its min-content —
        // which is the expanded nav's width. Without pinning it, the collapsed
        // `width: 56` was silently ignored and the rail stayed 260px wide.
        minWidth: collapsed ? 56 : undefined,
        maxWidth: collapsed ? 56 : undefined,
        flexShrink: 0,
        display: 'flex',
        flexDirection: 'column',
        transition: 'width 120ms ease',
        overflow: 'hidden',
      }}
    >
      {/* Brand header */}
      <div
        className="sidebar-brand"
        style={{
          padding: collapsed ? '16px 8px' : '16px 18px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: collapsed ? 'center' : 'space-between',
          gap: collapsed ? 2 : 8,
          flexShrink: 0,
        }}
      >
        <Link
          to={routePath('datasets')}
          aria-label="EtchBI home"
          className="sidebar-logo-link"
          style={{ display: 'flex', alignItems: 'center', gap: 8 }}
        >
          <EtchBILogo compact={collapsed} />
        </Link>

        {onToggle && (
          <button
            onClick={onToggle}
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            className="sidebar-toggle"
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              width: 20,
              height: 20,
              cursor: 'pointer',
              padding: 0,
              flexShrink: 0,
              transition: 'color 120ms ease',
            }}
          >
            {collapsed ? <ChevronRight size={14} aria-hidden /> : <ChevronLeft size={14} aria-hidden />}
          </button>
        )}
      </div>

      {/* Dataset zone — always rendered; placeholder when no dataset active */}
      <div
        className="sidebar-dataset-zone"
        style={{
          padding: collapsed ? '0 8px 4px' : '0 8px 8px',
          flexShrink: 0,
        }}
      >
        {datasetCtx ? (
          <>
            {/* Dataset chip — opens dataset switcher popover */}
            {!collapsed && (
              <DatasetSwitcherPopover
                datasetId={datasetCtx.datasetId}
                datasetName={datasetCtx.name}
                schemaVersion={datasetCtx.schema_version}
                hasDrift={datasetCtx.hasDrift}
              />
            )}

            {/* Dataset destinations are filtered to what this session can reach. */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
              {[
                {
                  pattern: '/datasets/:datasetId/conversations',
                  to: routePath('datasetChat', { datasetId: datasetCtx.datasetId }),
                  icon: <MessageSquare size={16} aria-hidden />,
                  label: 'Conversations',
                  count: counts.conversations,
                  resourceAllowed: datasetCtx.canChat,
                },
                {
                  pattern: '/datasets/:datasetId/kept-answers',
                  to: routePath('datasetPins', { datasetId: datasetCtx.datasetId }),
                  icon: <Bookmark size={16} aria-hidden />,
                  label: 'Kept Answers',
                  count: counts.pins,
                  resourceAllowed: true,
                },
                {
                  pattern: '/datasets/:datasetId/reports',
                  to: routePath('datasetDashboards', { datasetId: datasetCtx.datasetId }),
                  icon: <LayoutDashboard size={16} aria-hidden />,
                  label: 'Reports',
                  count: counts.dashboards,
                  resourceAllowed: true,
                },
              ]
                .filter(
                  ({ pattern, resourceAllowed }) =>
                    resourceAllowed && isRoutePatternAllowed(pattern, hasCapability),
                )
                .map(({ to, icon, label, count }) => (
                  <NavLink
                    key={to}
                    to={to}
                    aria-label={label}
                    className={navClass}
                    style={itemStyle(collapsed)}
                  >
                    {icon}
                    {!collapsed && <span>{label}</span>}
                    {!collapsed && <CountBadge count={count} />}
                  </NavLink>
                ))}
            </div>

            {/* Settings remains separated visually, but its visibility comes
                from the same route-policy table as every other nav item. */}
            {canViewDatasetSettings && (
              <>
                {!collapsed && <div className="sidebar-divider" />}
                <NavLink
                  to={routePath('datasetSettings', { datasetId: datasetCtx.datasetId })}
                  aria-label="Settings"
                  className={navClass}
                  style={itemStyle(collapsed)}
                >
                  <Settings size={16} aria-hidden />
                  {!collapsed && <span>Settings</span>}
                </NavLink>
              </>
            )}
          </>
        ) : (
          /* Placeholder when no dataset selected */
          !collapsed && (
            <Link
              to={routePath('datasets')}
              className="sidebar-placeholder"
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 6,
                padding: '7px 10px',
                transition: 'color 120ms ease',
              }}
            >
              <Database size={14} aria-hidden />
              Pick a dataset →
            </Link>
          )
        )}
      </div>

      {/* Workspace group — Connections. Hidden entirely when nothing inside
          it is permitted (there is no role today without VIEW_CONNECTIONS,
          but the group still disappears rather than show empty if that ever
          changes). Opens by default when its own route is active, so a
          permitted active route is never hidden inside a collapsed group. */}
      {workspaceGroupItems.length > 0 && (
        <div style={{ padding: '4px 8px', flexShrink: 0 }}>
          <CollapsibleGroup label="Workspace" collapsed={collapsed} forceOpen={workspaceGroupActive}>
            {workspaceGroupItems.map(({ to, icon, label }) => (
              <NavLink key={to} to={to} aria-label={label} className={navClass} style={itemStyle(collapsed)}>
                {icon}
                {!collapsed && <span>{label}</span>}
              </NavLink>
            ))}
          </CollapsibleGroup>
        </div>
      )}

      {/* Admin group — Jobs, Widget catalog, Versions. Filtered to what this
          role can reach; hidden entirely for Member/Viewer, who hold none of
          MANAGE_WORKSPACE/MANAGE_DATASETS (UX-006 Slice B). */}
      {adminGroupItems.length > 0 && (
        <div style={{ padding: '0 8px 4px', flexShrink: 0 }}>
          <CollapsibleGroup label="Admin" collapsed={collapsed} forceOpen={adminGroupActive}>
            {adminGroupItems.map(({ to, icon, label }) => (
              <NavLink key={to} to={to} aria-label={label} className={navClass} style={itemStyle(collapsed)}>
                {icon}
                {!collapsed && <span>{label}</span>}
              </NavLink>
            ))}
          </CollapsibleGroup>
        </div>
      )}

      {/* The spacer that pins the footer to the bottom of the column.
          It has to be unconditional. It used to be `flex: 1` on the Admin
          group's own wrapper — but that group is hidden for every Member and
          Viewer (they hold none of MANAGE_WORKSPACE/MANAGE_DATASETS), so for
          them nothing in the column grew and the identity footer floated up
          under "Workspace" with dead space beneath it. Admins never saw it,
          which is why it survived: the fixture actor in the visual baseline is
          a member, and the baseline had simply ratified the broken layout. */}
      <div style={{ flex: 1 }} aria-hidden />

      {/* Footer */}
      <footer
        className="sidebar-footer"
        style={{
          padding: collapsed ? '8px 0' : '8px 10px',
          flexShrink: 0,
        }}
      >
        <DropdownMenu open={menuOpen} onOpenChange={handleMenuOpenChange}>
          <DropdownMenuTrigger asChild>
            <button
              ref={workspaceMenuTriggerRef}
              aria-label="Workspace menu"
              title={workspaceName}
              className="sidebar-workspace-trigger"
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 8,
                width: '100%',
                padding: collapsed ? '6px 0' : '6px 6px',
                justifyContent: collapsed ? 'center' : 'flex-start',
                cursor: 'pointer',
              }}
            >
              <div
                className="sidebar-avatar"
                style={{
                  width: 28,
                  height: 28,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  flexShrink: 0,
                }}
              >
                <User size={14} aria-hidden />
              </div>
              {!collapsed && (
                <>
                  <div style={{ minWidth: 0, flex: 1, textAlign: 'left' }}>
                    <div
                      className="sidebar-workspace-name"
                      style={{
                        whiteSpace: 'nowrap',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                      }}
                    >
                      {workspaceName ?? 'Workspace'}
                    </div>
                    {(userEmail || role) && (
                      <div
                        className="sidebar-workspace-meta"
                        style={{
                          whiteSpace: 'nowrap',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                        }}
                      >
                        {userEmail}
                        {userEmail && role && ' · '}
                        {role && capitalizeRole(role)}
                      </div>
                    )}
                  </div>
                  <MoreVertical
                    size={14}
                    aria-hidden
                    className="sidebar-menu-more"
                    style={{ flexShrink: 0 }}
                  />
                </>
              )}
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent side="top" align="start">
            {session && (
              <DropdownMenuItem onSelect={() => setTokensOpen(true)}>
                <Link2 size={14} className="sidebar-menu-icon" aria-hidden />
                Connect an assistant
              </DropdownMenuItem>
            )}
            {session && (
              <DropdownMenuItem onSelect={() => setSecurityOpen(true)}>
                <KeyRound size={14} className="sidebar-menu-icon" aria-hidden />
                Account security
              </DropdownMenuItem>
            )}
            <DropdownMenuItem
              disabled={signOut === 'pending'}
              onSelect={(event) => {
                event.preventDefault()
                void signOutFromMenu()
              }}
            >
              <LogOut size={14} className="sidebar-menu-icon" aria-hidden />
              {signOut === 'pending' ? 'Signing out…' : 'Sign out'}
            </DropdownMenuItem>
            {signOut === 'failed' && (
              <div role="alert" className="sidebar-switch-error max-w-56 px-3 py-2">
                Could not confirm sign-out. Check your connection and try again.
              </div>
            )}
            {canManageWorkspace && (
              <>
                <DropdownMenuSeparator />
                <DropdownMenuItem asChild>
                  <Link to={routePath('workspaceSettings')}>
                    <SlidersHorizontal size={14} className="sidebar-menu-icon" aria-hidden />
                    Workspace settings
                  </Link>
                </DropdownMenuItem>
              </>
            )}
            <DropdownMenuItem onSelect={() => {}}>
              <Palette size={14} className="sidebar-menu-icon" aria-hidden />
              Theme
            </DropdownMenuItem>

            {/* UX-004: the named Workspace switcher. Hidden entirely under
                the dev bootstrap-auth fallback (no `session`) or when the
                caller hasn't wired `onWorkspaceSwitched` — see the `session`
                prop doc. Built on plain `DropdownMenuItem`s rather than a
                second custom listbox (contrast `DatasetSwitcherPopover`) so
                keyboard navigation (arrows, Home/End, typeahead, Escape)
                comes free from Radix instead of being reimplemented. */}
            {canSwitchWorkspace && (
              <>
                <DropdownMenuSeparator />
                <div role="group" aria-label="Switch workspace" className="sidebar-switch-group" style={{ padding: '2px 0' }}>
                  <div
                    className="sidebar-switch-label"
                    style={{
                      padding: '4px 10px 2px',
                    }}
                  >
                    Switch workspace
                  </div>
                  {membershipLoadError ? (
                    <div
                      role="alert"
                      className="sidebar-switch-error"
                      style={{
                        margin: '4px 6px',
                        padding: '8px 10px',
                      }}
                    >
                      <div>Couldn&rsquo;t load workspaces.</div>
                      <button
                        type="button"
                        onClick={loadWorkspaceMemberships}
                        className="sidebar-retry"
                      >
                        Try again
                      </button>
                    </div>
                  ) : memberships === null ? (
                    <div
                      className="sidebar-switch-message"
                      style={{
                        padding: '6px 10px',
                      }}
                    >
                      Loading…
                    </div>
                  ) : memberships.length <= 1 ? (
                    <div
                      className="sidebar-switch-message"
                      style={{
                        padding: '6px 10px',
                      }}
                    >
                      No other workspaces.
                    </div>
                  ) : (
                    memberships.map((membership) => (
                      <DropdownMenuItem
                        key={membership.workspace_id}
                        disabled={membership.is_current || isSwitching}
                        title={membership.workspace_name}
                        aria-current={membership.is_current}
                        onSelect={() => handleWorkspaceSelection(membership)}
                        style={{ display: 'flex', alignItems: 'center', gap: 8 }}
                      >
                        <span
                          style={{
                            flex: 1,
                            minWidth: 0,
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                          }}
                        >
                          {membership.workspace_name}
                        </span>{' '}
                        <span
                          className="sidebar-membership-role"
                          style={{ flexShrink: 0 }}
                        >
                          {capitalizeRole(membership.role)}
                        </span>
                        {membership.is_current && (
                          <Check size={14} aria-hidden style={{ flexShrink: 0 }} />
                        )}
                      </DropdownMenuItem>
                    ))
                  )}
                </div>
              </>
            )}
          </DropdownMenuContent>
        </DropdownMenu>

        {securityOpen && session && (
          <AccountSecurityDialog
            email={session.user_email}
            close={() => setSecurityOpen(false)}
            restoreFocus={() => workspaceMenuTriggerRef.current?.focus()}
          />
        )}
        {tokensOpen && session && (
          <McpTokensDialog
            key={`${session.user_id}:${session.workspace_id}:${session.capabilities_version}`}
            workspaceName={session.workspace_name}
            workspaceId={session.workspace_id}
            userId={session.user_id}
            close={() => setTokensOpen(false)}
            restoreFocus={() => workspaceMenuTriggerRef.current?.focus()}
          />
        )}
        <Dialog
          open={pendingWorkspaceSwitch !== null}
          onOpenChange={(open) => {
            if (!open) cancelPendingWorkspaceSwitch()
          }}
        >
          <DialogContent
            closeButtonDisabled={isGuardedSwitchConfirming}
            onCloseAutoFocus={(event) => {
              event.preventDefault()
              workspaceMenuTriggerRef.current?.focus()
            }}
          >
            <DialogHeader>
              <DialogTitle>{pendingWorkspaceSwitch?.guard.title}</DialogTitle>
              <DialogDescription>
                {pendingWorkspaceSwitch?.guard.description}{' '}
                {pendingWorkspaceSwitch
                  ? `Then EtchBI will switch to ${pendingWorkspaceSwitch.membership.workspace_name}.`
                  : null}
              </DialogDescription>
            </DialogHeader>
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                disabled={isGuardedSwitchConfirming}
                onClick={cancelPendingWorkspaceSwitch}
              >
                Keep editing
              </Button>
              <Button
                type="button"
                disabled={isGuardedSwitchConfirming}
                onClick={() => void confirmPendingWorkspaceSwitch()}
              >
                {isGuardedSwitchConfirming
                  ? 'Switching…'
                  : pendingWorkspaceSwitch?.guard.confirmLabel}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>

        {/* Deliberately OUTSIDE the dropdown: Radix unmounts
            `DropdownMenuContent` on close, and closing the menu right after
            a selection is exactly what should happen on a successful
            switch. A rejected switch (UX-004 item 7) needs its message
            visible regardless of whether the menu stayed open — this banner
            renders as long as `switchError` is set, independent of
            `menuOpen`. */}
        {canSwitchWorkspace && switchError && (
          <div
            role="alert"
            className="sidebar-switch-error"
            style={{
              marginTop: 6,
              padding: '6px 10px',
              ...(collapsed
                ? {
                    position: 'fixed',
                    left: 64,
                    bottom: 16,
                    width: 280,
                    marginTop: 0,
                    zIndex: 50,
                  }
                : {}),
            }}
          >
            {workspaceSwitchErrorCopy(switchError.code)}
          </div>
        )}
      </footer>
    </aside>
  )
}
