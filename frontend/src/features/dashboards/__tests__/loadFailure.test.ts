import { describe, expect, it } from 'vitest'

import { DashboardsApiError } from '@/features/dashboards/api'
import {
  classifyDashboardLoadFailure,
  invalidatesRenderedDashboard,
} from '@/features/dashboards/loadFailure'

/** Anything the load `try` can reject with that is NOT a `DashboardsApiError`
 * still has to land in a kind. A dropped socket is the realistic one. */
function droppedSocket(): unknown {
  return new TypeError('Failed to fetch')
}

describe('classifyDashboardLoadFailure', () => {
  it('classifies a 403 as forbidden for an authenticated load', () => {
    expect(
      classifyDashboardLoadFailure(new DashboardsApiError(403, 'getDashboard: 403'), {
        shareToken: false,
      }),
    ).toEqual({ kind: 'forbidden', message: 'getDashboard: 403' })
  })

  it('classifies a 403 as forbidden for a share-token load too', () => {
    // The share path has always treated 403 exactly like the authenticated
    // path: only 404 is the dead-share signal.
    expect(
      classifyDashboardLoadFailure(new DashboardsApiError(403, 'getDashboard: 403'), {
        shareToken: true,
      }),
    ).toEqual({ kind: 'forbidden', message: 'getDashboard: 403' })
  })

  it('routes a 404 under a share token to the existing share-unavailable state', () => {
    expect(
      classifyDashboardLoadFailure(new DashboardsApiError(404, 'getDashboard: 404'), {
        shareToken: true,
      }),
    ).toBe('share-unavailable')
  })

  it('classifies a 404 without a share token as missing', () => {
    expect(
      classifyDashboardLoadFailure(new DashboardsApiError(404, 'getDashboard: 404'), {
        shareToken: false,
      }),
    ).toEqual({ kind: 'missing', message: 'getDashboard: 404' })
  })

  it('classifies a 422 as an invalid address', () => {
    expect(
      classifyDashboardLoadFailure(new DashboardsApiError(422, 'getDashboard: 422'), {
        shareToken: false,
      }),
    ).toEqual({ kind: 'invalid', message: 'getDashboard: 422' })
  })

  it('classifies a 500 as retryable', () => {
    expect(
      classifyDashboardLoadFailure(new DashboardsApiError(500, 'getDashboard: 500'), {
        shareToken: false,
      }),
    ).toEqual({ kind: 'retryable', message: 'getDashboard: 500' })
  })

  it('classifies a 401 as retryable, not as its own session kind', () => {
    // Deliberate: this route's 401 carries `code: "membership_revoked"`, which
    // `isSessionInvalidCode` recognises, so `authFetch` fires central session
    // recovery before this classifier ever sees the rejection. A `session`
    // kind here would be unreachable code.
    expect(
      classifyDashboardLoadFailure(new DashboardsApiError(401, 'getDashboard: 401'), {
        shareToken: false,
      }),
    ).toEqual({ kind: 'retryable', message: 'getDashboard: 401' })
  })

  it('classifies a dropped socket as retryable rather than missing', () => {
    expect(classifyDashboardLoadFailure(droppedSocket(), { shareToken: false })).toEqual({
      kind: 'retryable',
      message: 'Failed to fetch',
    })
  })

  it('classifies a dropped socket under a share token as retryable, not a dead share', () => {
    expect(classifyDashboardLoadFailure(droppedSocket(), { shareToken: true })).toEqual({
      kind: 'retryable',
      message: 'Failed to fetch',
    })
  })

  it('classifies null and undefined as retryable with a fallback message', () => {
    expect(classifyDashboardLoadFailure(null, { shareToken: false })).toEqual({
      kind: 'retryable',
      message: 'Could not load dashboard.',
    })
    expect(classifyDashboardLoadFailure(undefined, { shareToken: true })).toEqual({
      kind: 'retryable',
      message: 'Could not load dashboard.',
    })
  })

  it('reads the status off any rejection carrying one, not only the api class', () => {
    // Duck-typed on purpose — see the module docstring.
    expect(
      classifyDashboardLoadFailure(
        { status: 404, message: 'Dashboard not found for workspace' },
        { shareToken: false },
      ),
    ).toEqual({ kind: 'missing', message: 'Dashboard not found for workspace' })
  })

  it('falls back to retryable when the status is not a number', () => {
    expect(
      classifyDashboardLoadFailure({ status: '404', message: 'weird' }, { shareToken: false }),
    ).toEqual({ kind: 'retryable', message: 'weird' })
  })

  it('uses the fallback message when the rejection carries an empty one', () => {
    expect(
      classifyDashboardLoadFailure({ status: 500, message: '' }, { shareToken: false }),
    ).toEqual({ kind: 'retryable', message: 'Could not load dashboard.' })
  })
})

describe('invalidatesRenderedDashboard', () => {
  // UX-018 — "Secondary failure cannot erase primary usable content". The
  // question this answers is NOT "was this bad?" but "would continuing to show
  // what is already on screen be WRONG?".
  it('does not invalidate on a retryable failure', () => {
    // The polling / transient case: a background reload that 500s or drops its
    // socket says nothing about the dashboard the reader is looking at.
    expect(
      invalidatesRenderedDashboard({ kind: 'retryable', message: 'getDashboard: 500' }),
    ).toBe(false)
  })

  it('invalidates on forbidden, missing, and invalid', () => {
    // Access revoked, the row deleted or moved out of the workspace, or an
    // address that cannot name a dashboard: keeping stale content on screen
    // would assert something no longer true.
    expect(
      invalidatesRenderedDashboard({ kind: 'forbidden', message: 'getDashboard: 403' }),
    ).toBe(true)
    expect(
      invalidatesRenderedDashboard({ kind: 'missing', message: 'getDashboard: 404' }),
    ).toBe(true)
    expect(
      invalidatesRenderedDashboard({ kind: 'invalid', message: 'getDashboard: 422' }),
    ).toBe(true)
  })
})
