import { describe, expect, it } from 'vitest'

import { changeEngine, databaseSettings, engineLabel } from '../connectionEngine'

describe('Database defaults', () => {
  it('moves untouched ports with the engine and resets the TLS choice', () => {
    expect(changeEngine('postgresql', '5432', 'starrocks')).toEqual({
      engine: 'starrocks', portText: '9030', tls: true,
    })
    expect(changeEngine('starrocks', '', 'postgresql')).toEqual({
      engine: 'postgresql', portText: '5432', tls: true,
    })
  })

  it('keeps a custom port, including a local forwarded port', () => {
    expect(changeEngine('postgresql', '59030', 'starrocks')?.portText).toBe('59030')
  })

  it.each(['', 'file', 'toString', 'unknown', 'postgresql'])('ignores an invalid or unchanged engine %s', (value) => {
    expect(changeEngine('postgresql', '5432', value)).toBeNull()
  })

  it('keeps file imports separate from the list of live database engines', () => {
    expect(engineLabel('file')).toBe('File import')
    expect(databaseSettings('file').identifier_quote).toBe('"')
    expect(databaseSettings('starrocks').postgres_url).toBe(false)
  })
})
