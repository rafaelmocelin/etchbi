import {
  canvasMenuItems,
  conflictCopy,
  HISTORY_UNAVAILABLE_COPY,
  reportLoadFailureCopy,
  REPORT_RELOAD_FAILURE_COPY,
  REVISION_CONFLICT_COPY,
  sessionControlsDirty,
  updatingNote,
  UPDATING_LAST_GOOD_COPY,
} from '../reportSurface'

describe('reportSurface', () => {
  it('keeps the canvas tile menu small and editor-gated', () => {
    expect(canvasMenuItems(false)).toEqual(['ask', 'why', 'refresh'])
    expect(canvasMenuItems(true)).toEqual(['ask', 'why', 'refresh', 'rename', 'swap', 'remove'])
  })

  it('treats viewer session selections as dirty against saved defaults', () => {
    expect(
      sessionControlsDirty(
        { filters: [{ column: 'region', values: ['EMEA'] }] },
        { filters: [{ column: 'site' }] },
      ),
    ).toBe(true)
    expect(
      sessionControlsDirty(
        { filters: [{ column: 'site', values: ['London'] }] },
        { filters: [{ column: 'site' }] },
      ),
    ).toBe(false)
  })

  it('names revision conflict and last-good updating copy', () => {
    expect(conflictCopy(true)).toBe(REVISION_CONFLICT_COPY)
    expect(conflictCopy(false)).toBeNull()
    expect(updatingNote(true)).toBe(UPDATING_LAST_GOOD_COPY)
    expect(updatingNote(false)).toBeNull()
  })

  it('keeps Report load messages distinct for terminal, initial and reload failures', () => {
    expect(reportLoadFailureCopy('forbidden')).toMatch(/do not have access/i)
    expect(reportLoadFailureCopy('missing')).toMatch(/could not be found/i)
    expect(reportLoadFailureCopy('retryable')).toMatch(/try again/i)
    expect(REPORT_RELOAD_FAILURE_COPY).toMatch(/last loaded/i)
    expect(HISTORY_UNAVAILABLE_COPY).toMatch(/operation history/i)
  })
})
