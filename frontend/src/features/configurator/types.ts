export interface ProfileStep {
  kind: 'step'
  stepId: string
  queryId?: string
  label: string
  purpose?: string
  sql?: string
  state: 'running' | 'done' | 'failed'
  rowCount?: number
  durationMs?: number
  errorMessage?: string
  resultSample?: Record<string, unknown>[]
}

export interface TraceCommentary {
  kind: 'commentary'
  id: string
  text: string
}

export type TraceItem = ProfileStep | TraceCommentary

export interface ClarificationQuestion {
  id: string
  role: 'ai' | 'user'
  text: string
  options: string[]
}
