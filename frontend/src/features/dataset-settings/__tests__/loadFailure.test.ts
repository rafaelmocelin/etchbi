import {
  classifyLoadFailure,
  type LoadFailure,
} from '@/features/dataset-settings/loadFailure'
import { DatasetSettingsApiError } from '@/features/dataset-settings/api'

function kindOf(error: unknown): LoadFailure['kind'] {
  return classifyLoadFailure(error).kind
}

describe('classifyLoadFailure', () => {
  it('maps 403 to forbidden — the actor is known, the dataset is not theirs to see', () => {
    expect(
      kindOf(
        new DatasetSettingsApiError(
          403,
          'PermissionDenied',
          'Missing dataset access: view',
        ),
      ),
    ).toBe('forbidden')
  })

  it('maps 404 to missing', () => {
    expect(
      kindOf(
        new DatasetSettingsApiError(404, 'HTTP_404', 'Dataset not found for workspace'),
      ),
    ).toBe('missing')
  })

  it('maps 422 to invalid — a malformed uuid never reaches a dependency', () => {
    expect(
      kindOf(new DatasetSettingsApiError(422, 'HTTP_422', 'value is not a valid uuid')),
    ).toBe('invalid')
  })

  it('maps 401 to session', () => {
    expect(
      kindOf(new DatasetSettingsApiError(401, 'HTTP_401', 'Not authenticated')),
    ).toBe('session')
  })

  it('maps a MissingEtag thrown on an otherwise successful 200 to retryable', () => {
    // readEtag throws with `response.status`, which on a successful body read
    // is 200. Keying on the status alone would otherwise silently fall through
    // to a non-retryable branch for a failure that a retry genuinely fixes.
    expect(
      kindOf(
        new DatasetSettingsApiError(
          200,
          'MissingEtag',
          'Response missing semantic-layer version token.',
        ),
      ),
    ).toBe('retryable')
  })

  it.each([409, 429, 500, 502, 503])('maps %i to retryable', (status) => {
    expect(kindOf(new DatasetSettingsApiError(status, `HTTP_${status}`, 'Boom'))).toBe(
      'retryable',
    )
  })

  it('maps a network TypeError to retryable, never to missing', () => {
    expect(kindOf(new TypeError('Failed to fetch'))).toBe('retryable')
  })

  it.each([null, undefined, 'a string', 42, {}])(
    'maps the non-status-bearing value %p to retryable',
    (value) => {
      expect(kindOf(value)).toBe('retryable')
    },
  )

  it('carries the server-supplied message through', () => {
    expect(
      classifyLoadFailure(
        new DatasetSettingsApiError(500, 'HTTP_500', 'Upstream pool exhausted'),
      ).message,
    ).toBe('Upstream pool exhausted')
  })

  it('falls back to a generic message when the failure carries none', () => {
    expect(classifyLoadFailure(null).message).toBe(
      'Unable to load semantic-layer settings.',
    )
  })

  it('classifies a duck-typed rejection with no prototype link to the api class', () => {
    // The page test suite mocks `@/features/dataset-settings/api`, so the
    // error instances it throws are a DIFFERENT class object than the one this
    // module could `instanceof` against. Status-shape duck typing is therefore
    // the only classification that holds across both the real and mocked
    // module — and it matches the existing 409 save path, which already
    // rejects with a bare `{ status, message }` object.
    expect(kindOf({ status: 404, message: 'Dataset not found for workspace' })).toBe(
      'missing',
    )
  })

  it('ignores a non-numeric status', () => {
    expect(kindOf({ status: '404', message: 'nope' })).toBe('retryable')
  })
})
