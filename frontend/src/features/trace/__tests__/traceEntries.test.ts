import { traceNarration, traceToolErrors } from '@/features/trace/traceEntries'

describe('trace entries', () => {
  const entries = [
    { text: 'I checked weekly revenue.', timeline_seq: 0 },
    {
      tool_error: {
        tool: 'submit_report',
        error: '`period` is not valid.',
        input: '{"period": "August"}',
      },
      timeline_seq: 1,
    },
    { text: '', timeline_seq: 2 },
  ]

  it('keeps narration and errors apart', () => {
    expect(traceNarration(entries)).toEqual(['I checked weekly revenue.'])
    expect(traceToolErrors(entries)).toEqual([
      { tool: 'submit_report', error: '`period` is not valid.', input: '{"period": "August"}' },
    ])
  })

  it('reads legacy entries that only carry text', () => {
    expect(traceToolErrors([{ text: 'Narration only.' }])).toEqual([])
  })
})
