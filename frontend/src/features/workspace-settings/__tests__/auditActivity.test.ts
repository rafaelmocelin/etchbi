import { describe, expect, it } from 'vitest'

import type { AuditLogEntry } from '../api'
import { auditActivity } from '../auditActivity'

const entry: AuditLogEntry = {
  id: 'e', actor_user_id: 'a', actor_email: null, actor_display_name: null,
  event_type: 'dashboard.exported', target_type: 'report', target_id: 'r',
  payload: { format: 'csv', report_version: 3, email: 'private', controls: 'restricted' },
  created_at: '2026-08-31T23:01:03-02:00',
}

describe('audit activity', () => {
  it('shows the UTC date and export version without leaking unrelated payload fields', () => {
    expect(auditActivity(entry)).toEqual({
      title: 'Exported Report data as CSV', version: 'Version 3', time: '1 Sept 2026, 01:01:03 UTC',
      actor: 'Unknown user', recipient: null,
    })
  })
  it.each([
    ['failed', 'Published Report refresh failed'],
    ['refreshed', 'Refreshed a published Report'],
    ['unknown', 'Published Report refresh'],
  ])('names a %s refresh without exposing internal details', (status, title) => {
    const result = auditActivity({
      ...entry, event_type: 'dashboard.published_refreshed', payload: { status, error: 'restricted' },
    })
    expect(result.title).toBe(title)
    expect(JSON.stringify(result)).not.toContain('restricted')
  })
  it('distinguishes the affected member from the person changing a role', () => {
    const result = auditActivity({
      ...entry, event_type: 'workspace.member_role_changed', target_type: 'workspace_member',
      actor_email: 'admin@example.test', payload: { email: 'sam@example.test', new_role: 'viewer' },
    })
    expect(result).toMatchObject({
      actor: 'admin@example.test', recipient: 'sam@example.test', title: 'Changed a workspace role to viewer',
    })
  })
  it.each([
    ['job.retry_requested', 'refresh_published_report', 'Queued a retry for a published Report'],
    ['job.retry_requested', 'refresh_pin', 'Queued a job retry'],
    ['job.cancelled', 'other', 'Cancelled a queued job'],
  ])('names the operator action for %s without showing job contents', (event, kind, title) => {
    const result = auditActivity({
      ...entry, target_type: 'job', event_type: event, actor_email: 'owner@example.test',
      payload: { kind, manual_retries: 1, error: 'restricted' },
    })
    expect(result).toMatchObject({ title, actor: 'owner@example.test', version: null })
    expect(JSON.stringify(result)).not.toContain('restricted')
  })
  it('preserves an unfamiliar action and time', () => {
    expect(auditActivity({ ...entry, event_type: 'future_event', created_at: 'unavailable' }))
      .toMatchObject({ title: 'future_event', time: 'unavailable' })
  })
})
