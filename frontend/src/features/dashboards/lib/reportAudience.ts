import type { DashboardShareViewer, DashboardVisibility } from '../api'

type Audience = {
  visibility: DashboardVisibility
  published: boolean
  hasLiveLink: boolean
}

function accessFor(
  person: DashboardShareViewer,
  { visibility, published, hasLiveLink }: Audience,
): string {
  if (person.has_dataset_access === false) {
    return 'Grant paused. It resumes if Dataset access returns.'
  }
  if (person.has_dataset_access === undefined && !published) {
    return 'Dataset access is required.'
  }
  const collaborative = visibility !== 'private'
  if (collaborative && person.role === 'member') {
    return 'Can edit through Dataset access.'
  }
  if (collaborative || person.has_viewer_grant) {
    if (!published) return 'Can read after publication.'
    return collaborative ? 'Can read through Dataset access.' : 'Can read by name.'
  }
  return published && hasLiveLink ? 'Can read with a workspace link.' : 'No direct access.'
}

/** Grant and link actions take effect immediately. Only visibility waits for Save. */
export function reportAudience(
  person: DashboardShareViewer,
  current: Audience,
  selected: DashboardVisibility,
) {
  const now = accessFor(person, current)
  const next = accessFor(person, { ...current, visibility: selected })
  return { now, afterSave: next === now ? null : next }
}

export function linkReminder(active: number): string | null {
  if (!active) return null
  const count = active === 1 ? 'One active workspace link.' : `${active} active workspace links.`
  return `${count} Anyone in your workspace with a link can still read the publication if you remove a grant or choose Private.`
}
