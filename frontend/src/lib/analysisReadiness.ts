export type AnalysisReadinessDecision = 'allow' | 'allow_admin_test' | 'block'
export type AnalysisReadinessKind = 'allow' | 'empty' | 'blocked'

export interface AnalysisReadiness {
  decision: AnalysisReadinessDecision
  kind: AnalysisReadinessKind
  message: string
  next_actions: string[]
  test_mode: boolean
}

export function ordinaryAnalysisBlockMessage(
  readiness: AnalysisReadiness | null | undefined,
): string | null {
  if (readiness?.decision === 'block') {
    return readiness.message
  }
  return null
}

export function analysisTestMode(
  readiness: AnalysisReadiness | null | undefined,
): AnalysisReadiness | null {
  if (readiness?.decision === 'allow_admin_test') {
    return readiness
  }
  return null
}
