import { describe, expect, it } from 'vitest'

import {
  analysisTestMode,
  ordinaryAnalysisBlockMessage,
  type AnalysisReadiness,
} from '@/lib/analysisReadiness'

import { memberAnalysisBlockedMessage } from '../api'

const blocked: AnalysisReadiness = {
  decision: 'block',
  kind: 'blocked',
  message: 'This Dataset is not ready for analysis until configuration is finished.',
  next_actions: ['Confirm timezone.'],
  test_mode: false,
}

const empty: AnalysisReadiness = {
  decision: 'block',
  kind: 'empty',
  message: 'This Dataset has no semantic layer yet. Finish configuration before analysis.',
  next_actions: ['Open the Configurator and complete critical facts.'],
  test_mode: false,
}

const adminTest: AnalysisReadiness = {
  ...blocked,
  decision: 'allow_admin_test',
  test_mode: true,
}

describe('memberAnalysisBlockedMessage', () => {
  it('does not block when the server allows analysis', () => {
    expect(
      memberAnalysisBlockedMessage({
        decision: 'allow',
        kind: 'allow',
        message: '',
        next_actions: [],
        test_mode: false,
      }),
    ).toBeNull()
    expect(memberAnalysisBlockedMessage(undefined)).toBeNull()
  })

  it('blocks members when stored validation is blocked', () => {
    expect(memberAnalysisBlockedMessage(blocked)).toMatch(/not ready for analysis/i)
    expect(ordinaryAnalysisBlockMessage(empty)).toMatch(/no semantic layer/i)
  })

  it('lets a configurator continue in labeled test mode', () => {
    expect(memberAnalysisBlockedMessage(adminTest)).toBeNull()
    expect(analysisTestMode(adminTest)?.test_mode).toBe(true)
  })
})
