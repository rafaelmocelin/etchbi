import { describe, expect, it } from 'vitest'

import {
  autosaveFailureMessage,
  blockerGuidance,
  defaultCsvExportSource,
  derivePublicationStatus,
  draftChangeLabels,
  isPublishDisabled,
  publishRefusalGuidance,
  recipeChangeSummary,
  restoreConfirmationCopy,
  sourceOutageAckCopy,
  titleAcceptanceDescription,
  titleAcceptancePrompt,
  unacknowledgedGaps,
  type PublishBlocker,
  type PublishReadiness,
} from '../publication'

const BASE_READINESS: PublishReadiness = {
  dashboard_version: 3,
  can_publish: true,
  title: 'Q1 revenue',
  title_accepted: true,
  blockers: [],
  gaps: [],
  source_outage: { required: false, tile_ids: [], oldest_cached_at: null, max_age_seconds: 0 },
  published_version: null,
  has_unpublished_changes: false,
  draft_changes: [],
  recipe_changes: [],
}

describe('derivePublicationStatus', () => {
  it('reads never-published as a draft', () => {
    expect(derivePublicationStatus({ published_version: null })).toEqual({
      label: 'Draft — not published',
      tone: 'draft',
    })
  })

  it('reads a clean publication as Published vN', () => {
    expect(
      derivePublicationStatus({ published_version: 3, has_unpublished_changes: false }),
    ).toEqual({ label: 'Published v3', tone: 'published' })
  })

  it('reads a dirty draft over a publication as unpublished changes', () => {
    expect(
      derivePublicationStatus({ published_version: 3, has_unpublished_changes: true }),
    ).toEqual({ label: 'Unpublished changes', tone: 'unpublished-changes' })
  })

  it('treats a null has_unpublished_changes (viewer) as clean', () => {
    expect(
      derivePublicationStatus({ published_version: 2, has_unpublished_changes: null }),
    ).toEqual({ label: 'Published v2', tone: 'published' })
  })
})

describe('draftChangeLabels', () => {
  it('maps known kinds to reader-facing labels', () => {
    expect(draftChangeLabels(['title', 'layout', 'controls'])).toEqual([
      'Title',
      'Layout',
      'Filters and controls',
    ])
  })

  it('falls back to the raw kind for anything unrecognized', () => {
    expect(draftChangeLabels(['mystery' as never])).toEqual(['mystery'])
  })
})

describe('recipeChangeSummary', () => {
  it('returns null when nothing changed', () => {
    expect(recipeChangeSummary([])).toBeNull()
  })

  it('names the draft-adoption signal for revised tiles', () => {
    expect(
      recipeChangeSummary([
        { tile_id: 't1', tile_title: 'Revenue', reason: 'recipe_revised' },
        { tile_id: 't2', tile_title: 'Signups', reason: 'recipe_revised' },
      ]),
    ).toBe('2 views use a newer answer version than the published report')
  })

  it('uses singular phrasing for exactly one revised view', () => {
    expect(
      recipeChangeSummary([{ tile_id: 't1', tile_title: 'Revenue', reason: 'recipe_revised' }]),
    ).toBe('1 view uses a newer answer version than the published report')
  })

  it('combines revised, added, and removed counts', () => {
    expect(
      recipeChangeSummary([
        { tile_id: 't1', tile_title: 'Revenue', reason: 'recipe_revised' },
        { tile_id: 't2', tile_title: 'Signups', reason: 'added' },
        { tile_id: 't3', tile_title: 'Churn', reason: 'removed' },
      ]),
    ).toBe(
      '1 view uses a newer answer version than the published report; 1 new view; 1 view removed',
    )
  })
})

describe('blockerGuidance', () => {
  it('maps title_required to focusing the title', () => {
    expect(blockerGuidance('title_required')).toEqual({
      actionKind: 'focus-title',
      actionLabel: 'Add a title',
    })
  })

  it('maps result_not_current to a refresh action', () => {
    expect(blockerGuidance('result_not_current')).toEqual({
      actionKind: 'refresh-view',
      actionLabel: 'Refresh view',
    })
  })

  it('maps invalid_artifact to opening the view', () => {
    expect(blockerGuidance('invalid_artifact')).toEqual({
      actionKind: 'open-or-remove-artifact',
      actionLabel: 'Open this view',
    })
  })

  it('gives cached_result_too_old an explanation with no action', () => {
    expect(blockerGuidance('cached_result_too_old')).toEqual({
      actionKind: 'explain-cache-age',
      actionLabel: null,
    })
  })

  it('has no guidance for an unrecognized code', () => {
    expect(blockerGuidance('some_new_code')).toEqual({ actionKind: null, actionLabel: null })
  })
})

describe('titleAcceptancePrompt', () => {
  function withTitleBlocker(message: string, title: string): PublishReadiness {
    const blocker: PublishBlocker = {
      code: 'title_required',
      tile_id: null,
      tile_title: null,
      message,
    }
    return { ...BASE_READINESS, title, title_accepted: false, blockers: [blocker] }
  }

  it('returns null when there is no title_required blocker', () => {
    expect(titleAcceptancePrompt(BASE_READINESS)).toBeNull()
  })

  it('blanks the field for an empty/placeholder title, hinting the placeholder text', () => {
    const readiness = withTitleBlocker('Name this report before publishing.', 'Untitled report')
    expect(titleAcceptancePrompt(readiness)).toEqual({
      value: '',
      placeholder: 'Untitled report',
    })
  })

  it('falls back to a generic placeholder when the title is truly empty', () => {
    const readiness = withTitleBlocker('Name this report before publishing.', '')
    expect(titleAcceptancePrompt(readiness)).toEqual({
      value: '',
      placeholder: 'Name this report…',
    })
  })

  it('prefills the real title when it just has not been accepted', () => {
    const readiness = withTitleBlocker(
      'Confirm the report title before publishing.',
      'Agent-suggested title',
    )
    expect(titleAcceptancePrompt(readiness)).toEqual({
      value: 'Agent-suggested title',
      placeholder: 'Name this report…',
    })
  })

  // The backend's structured `title_status` is the preferred signal — no
  // longer inferring state by pattern-matching a blocker's message text,
  // which broke the moment that copy changed (the live P9 defect).
  describe('driven by title_status', () => {
    it('renders no prompt when accepted, even if a stray title_required blocker is present', () => {
      const readiness: PublishReadiness = {
        ...BASE_READINESS,
        title: 'Q1 revenue',
        title_status: 'accepted',
        blockers: [
          { code: 'title_required', tile_id: null, tile_title: null, message: 'unexpected text' },
        ],
      }
      expect(titleAcceptancePrompt(readiness)).toBeNull()
    })

    it('blanks the field for needs_name regardless of blocker message text', () => {
      const readiness: PublishReadiness = {
        ...BASE_READINESS,
        title: 'Untitled report',
        title_status: 'needs_name',
        blockers: [
          { code: 'title_required', tile_id: null, tile_title: null, message: 'some other copy' },
        ],
      }
      expect(titleAcceptancePrompt(readiness)).toEqual({
        value: '',
        placeholder: 'Untitled report',
      })
    })

    it('prefills the title for needs_confirmation regardless of blocker message text', () => {
      const readiness: PublishReadiness = {
        ...BASE_READINESS,
        title: 'Agent-suggested title',
        title_status: 'needs_confirmation',
        blockers: [
          { code: 'title_required', tile_id: null, tile_title: null, message: 'some other copy' },
        ],
      }
      expect(titleAcceptancePrompt(readiness)).toEqual({
        value: 'Agent-suggested title',
        placeholder: 'Name this report…',
      })
    })

    it('falls back to the legacy blocker-message logic when title_status is absent', () => {
      const readiness = withTitleBlocker('Name this report before publishing.', 'Untitled report')
      expect(readiness.title_status).toBeUndefined()
      expect(titleAcceptancePrompt(readiness)).toEqual({
        value: '',
        placeholder: 'Untitled report',
      })
    })
  })
})

describe('titleAcceptanceDescription', () => {
  it('prefers the blocker message when present', () => {
    const readiness = { ...BASE_READINESS, title_status: 'needs_name' as const, blockers: [
      { code: 'title_required', tile_id: null, tile_title: null, message: 'Custom backend copy.' },
    ] }
    expect(titleAcceptanceDescription(readiness)).toBe('Custom backend copy.')
  })

  it('falls back to a status-specific default when no blocker matches', () => {
    expect(
      titleAcceptanceDescription({ ...BASE_READINESS, title_status: 'needs_confirmation' }),
    ).toBe('Confirm the report title before publishing.')
    expect(
      titleAcceptanceDescription({ ...BASE_READINESS, title_status: 'needs_name' }),
    ).toBe('Name this report before publishing.')
  })
})

describe('publishRefusalGuidance', () => {
  it('treats a 409 as a version conflict regardless of body', () => {
    expect(publishRefusalGuidance(409, null)).toEqual({
      kind: 'version_conflict',
      message: 'The draft changed — review again.',
      tileId: null,
    })
  })

  it('routes unacknowledged_gaps to the gaps section', () => {
    expect(
      publishRefusalGuidance(422, { code: 'unacknowledged_gaps', message: 'Ack the gaps' }),
    ).toEqual({ kind: 'gaps', message: 'Ack the gaps', tileId: null })
  })

  it('routes source_outage_ack_required to the outage section', () => {
    expect(
      publishRefusalGuidance(422, { code: 'source_outage_ack_required', message: 'Ack outage' }),
    ).toEqual({ kind: 'source_outage', message: 'Ack outage', tileId: null })
  })

  it('routes a per-tile blocker code to the blocker section with its tile id', () => {
    expect(
      publishRefusalGuidance(422, {
        code: 'result_not_current',
        message: 'Stale',
        tile_id: 'tile-7',
      }),
    ).toEqual({ kind: 'blocker', message: 'Stale', tileId: 'tile-7' })
  })

  it('falls back to unknown for an unrecognized code', () => {
    expect(publishRefusalGuidance(422, { code: 'something_else', message: 'huh' })).toEqual({
      kind: 'unknown',
      message: 'huh',
      tileId: null,
    })
  })

  it('falls back to a generic message when detail is missing entirely', () => {
    expect(publishRefusalGuidance(500, null)).toEqual({
      kind: 'unknown',
      message: 'Could not publish this report.',
      tileId: null,
    })
  })
})

describe('unacknowledgedGaps', () => {
  it('filters out gaps whose key is already acknowledged', () => {
    const gaps = [
      { key: 'a', title: 'A', message: 'skip A' },
      { key: 'b', title: 'B', message: 'skip B' },
    ]
    expect(unacknowledgedGaps(gaps, new Set(['a']))).toEqual([gaps[1]])
  })
})

describe('isPublishDisabled', () => {
  it('disables when readiness has not loaded', () => {
    expect(isPublishDisabled(null, new Set(), false)).toBe(true)
  })

  it('disables when any blocker is present', () => {
    const readiness: PublishReadiness = {
      ...BASE_READINESS,
      blockers: [{ code: 'title_required', tile_id: null, tile_title: null, message: 'x' }],
    }
    expect(isPublishDisabled(readiness, new Set(), false)).toBe(true)
  })

  it('disables when a gap is not acknowledged', () => {
    const readiness: PublishReadiness = {
      ...BASE_READINESS,
      gaps: [{ key: 'g1', title: null, message: 'a gap' }],
    }
    expect(isPublishDisabled(readiness, new Set(), false)).toBe(true)
    expect(isPublishDisabled(readiness, new Set(['g1']), false)).toBe(false)
  })

  it('disables when a required source outage is not acknowledged', () => {
    const readiness: PublishReadiness = {
      ...BASE_READINESS,
      source_outage: {
        required: true,
        tile_ids: ['t1'],
        oldest_cached_at: null,
        max_age_seconds: 100,
      },
    }
    expect(isPublishDisabled(readiness, new Set(), false)).toBe(true)
    expect(isPublishDisabled(readiness, new Set(), true)).toBe(false)
  })

  it('enables when clean', () => {
    expect(isPublishDisabled(BASE_READINESS, new Set(), false)).toBe(false)
  })
})

describe('sourceOutageAckCopy', () => {
  it('returns null when no outage is required', () => {
    expect(
      sourceOutageAckCopy({
        required: false,
        tile_ids: [],
        oldest_cached_at: null,
        max_age_seconds: 0,
      }),
    ).toBeNull()
  })

  it('names the cached-results date and affected view count when required', () => {
    const copy = sourceOutageAckCopy({
      required: true,
      tile_ids: ['t1', 't2'],
      oldest_cached_at: '2026-09-01T00:00:00Z',
      max_age_seconds: 3600,
    })
    expect(copy).toContain('2 views')
    expect(copy).toContain('cached results from')
  })
})

describe('restoreConfirmationCopy', () => {
  it('returns null when the draft is clean', () => {
    expect(restoreConfirmationCopy(false)).toBeNull()
  })

  it('warns about replacing the draft and mentions undo when dirty', () => {
    const copy = restoreConfirmationCopy(true)
    expect(copy).toContain('replaces your current draft')
    expect(copy).toContain('undo')
  })
})

describe('defaultCsvExportSource', () => {
  it('defaults editors to the draft', () => {
    expect(defaultCsvExportSource(true)).toBe('draft')
  })

  it('defaults viewers to the published version', () => {
    expect(defaultCsvExportSource(false)).toBe('published')
  })
})

describe('autosaveFailureMessage', () => {
  it('includes the status code when known', () => {
    expect(autosaveFailureMessage(500)).toBe(
      'Could not save automatically (500). Your edit is still here — try again.',
    )
  })

  it('falls back to a status-free message otherwise', () => {
    expect(autosaveFailureMessage(null)).toBe(
      'Could not save automatically. Your edit is still here — try again.',
    )
  })
})
