import type { DashboardShareViewer } from '../../api'
import { linkReminder, reportAudience } from '../reportAudience'

const viewer: DashboardShareViewer = {
  id: 'reader',
  display_name: 'Sam',
  email: 'sam@example.test',
  role: 'viewer',
  has_dataset_access: true,
  has_viewer_grant: false,
}
const privateReport = { visibility: 'private', published: true, hasLiveLink: false } as const

it('distinguishes individual, Dataset and link access, including the audience after saving', () => {
  const named = { ...viewer, has_viewer_grant: true }
  expect(reportAudience(named, privateReport, 'dataset')).toEqual({
    now: 'Can read by name.',
    afterSave: 'Can read through Dataset access.',
  })
  expect(reportAudience(viewer, privateReport, 'private')).toEqual({
    now: 'No direct access.',
    afterSave: null,
  })
  const byLink = { ...privateReport, hasLiveLink: true }
  expect(reportAudience(viewer, byLink, 'private').now).toBe('Can read with a workspace link.')
  expect(reportAudience(named, byLink, 'private').now).toBe('Can read by name.')
  expect(linkReminder(0)).toBeNull()
  expect(linkReminder(1)).toContain('One active workspace link.')
  expect(linkReminder(3)).toContain('3 active workspace links.')
})

it('makes the existing editing right clear when removing a named grant', () => {
  const team = { ...privateReport, visibility: 'dataset' } as const
  const member = { ...viewer, role: 'member' } as const
  expect(reportAudience(member, team, 'private')).toEqual({
    now: 'Can edit through Dataset access.',
    afterSave: 'No direct access.',
  })
  expect(reportAudience({ ...member, has_viewer_grant: true }, team, 'private')).toEqual({
    now: 'Can edit through Dataset access.',
    afterSave: 'Can read by name.',
  })
})

it('distinguishes waiting for publication from waiting for Dataset access', () => {
  const draft = { ...privateReport, published: false }
  const named = { ...viewer, has_viewer_grant: true }
  expect(reportAudience(named, draft, 'private').now).toBe('Can read after publication.')
  expect(reportAudience(viewer, draft, 'dataset').afterSave).toBe('Can read after publication.')
  const paused = { ...named, has_dataset_access: false }
  expect(reportAudience(paused, privateReport, 'dataset')).toEqual({
    now: 'Grant paused. It resumes if Dataset access returns.',
    afterSave: null,
  })
  expect(reportAudience({ ...named, has_dataset_access: undefined }, draft, 'private').now)
    .toBe('Dataset access is required.')
})
