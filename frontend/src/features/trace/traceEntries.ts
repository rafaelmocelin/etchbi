import type { TraceEntry, TraceToolError } from '@/features/trace/api'

/** The model's narration, in order: entries that carry text. */
export function traceNarration(entries: readonly TraceEntry[]): string[] {
  return entries.flatMap((entry) =>
    typeof entry.text === 'string' && entry.text.length > 0 ? [entry.text] : [],
  )
}

/** The errors EtchBI sent back to the model, in the order it sent them. */
export function traceToolErrors(entries: readonly TraceEntry[]): TraceToolError[] {
  return entries.flatMap((entry) => {
    const toolError = entry.tool_error
    if (!toolError || typeof toolError.error !== 'string') return []
    return [
      {
        tool: typeof toolError.tool === 'string' ? toolError.tool : 'unknown tool',
        error: toolError.error,
        input: typeof toolError.input === 'string' ? toolError.input : '',
      },
    ]
  })
}
