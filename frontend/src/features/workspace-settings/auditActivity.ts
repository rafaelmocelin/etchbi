import type { AuditLogEntry } from './api'

const actions = new Map(Object.entries({
  'connection.created': 'Added a connection',
  'connection.credentials_rotated': 'Updated connection credentials',
  'connection.deleted': 'Removed a connection',
  'connection.removal_blocked': 'Connection removal blocked',
  'dashboard.visibility_changed': 'Changed the Report audience',
  'dashboard.viewer_granted': 'Granted Report access',
  'dashboard.viewer_revoked': 'Revoked Report access',
  'dashboard.share_link_created': 'Created a Report link',
  'dashboard.share_link_revoked': 'Revoked a Report link',
  'dashboard.published': 'Published a Report',
  'dashboard.version_restored': 'Restored a Report version as a draft',
  'dashboard.publication_revoked': 'Withdrew a published Report',
  'dataset.access_granted': 'Granted Dataset access',
  'dataset.access_revoked': 'Revoked Dataset access',
  'dataset.file_imported': 'Imported a Dataset',
  'dataset.file_replaced': 'Replaced a Dataset file',
  'model_provider.changed': 'Changed the workspace model settings',
  'model_provider.reset': 'Reset the workspace model settings',
  'workspace.invitation_accepted': 'Accepted an invitation',
  'workspace.invitation_created': 'Created an invitation',
  'workspace.invitation_revoked': 'Revoked an invitation',
  'workspace.member_role_changed': 'Changed a workspace role',
  'workspace.member_revoked': 'Revoked workspace access',
  'workspace.sample_dataset_provisioned': 'Added the sample Dataset',
  'workspace.tagging_changed': 'Changed workspace tagging',
}))

function action({ event_type: event, payload }: AuditLogEntry): string {
  if (event === 'job.retry_requested') {
    return payload.kind === 'refresh_published_report'
      ? 'Queued a retry for a published Report'
      : 'Queued a job retry'
  }
  if (event === 'job.cancelled') return 'Cancelled a queued job'
  if (event === 'dashboard.published_refreshed') {
    if (payload.status === 'failed') return 'Published Report refresh failed'
    if (payload.status === 'refreshed') return 'Refreshed a published Report'
    return 'Published Report refresh'
  }
  if (event === 'dashboard.exported') {
    if (payload.format === 'pdf') return 'Exported a Report as PDF'
    if (payload.format === 'csv') return 'Exported Report data as CSV'
    return 'Exported a Report'
  }
  return actions.get(event) ?? event
}

const utc = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC',
  hour: '2-digit', minute: '2-digit', second: '2-digit',
})

export function auditActivity(entry: AuditLogEntry) {
  const date = new Date(entry.created_at)
  const version = entry.payload.report_version
  const showVersion = entry.target_type === 'report' && typeof version === 'number'
  const role = entry.payload.new_role
  const showRole = entry.event_type === 'workspace.member_role_changed'
    && (role === 'viewer' || role === 'member' || role === 'admin')
  return {
    title: action(entry) + (showRole ? ' to ' + role : ''),
    version: showVersion ? 'Version ' + version : null,
    time: Number.isNaN(date.getTime()) ? entry.created_at : utc.format(date) + ' UTC',
    actor: entry.actor_display_name || entry.actor_email || (entry.actor_user_id ? 'Unknown user' : 'System'),
    // Only display intended identity fields. Other payloads may include private data.
    recipient: /^(workspace\.(invitation_|member_)|dataset\.access_)/.test(entry.event_type)
      && typeof entry.payload.email === 'string' ? entry.payload.email : null,
  }
}
