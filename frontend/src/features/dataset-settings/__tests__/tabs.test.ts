import { describe, expect, it } from 'vitest'
import { parseTab, DEFAULT_TAB } from '@/features/dataset-settings/lib/tabs'

describe('parseTab', () => {
  it('returns schema for #schema', () => {
    expect(parseTab('#schema')).toBe('schema')
  })

  it('returns semantic for #semantic', () => {
    expect(parseTab('#semantic')).toBe('semantic')
  })

  it('returns access for #access', () => {
    expect(parseTab('#access')).toBe('access')
  })

  it('returns default for unknown hash', () => {
    expect(parseTab('#unknown')).toBe(DEFAULT_TAB)
  })

  it('returns default for empty string', () => {
    expect(parseTab('')).toBe(DEFAULT_TAB)
  })

  it('returns default for undefined', () => {
    expect(parseTab(undefined)).toBe(DEFAULT_TAB)
  })

  it('returns default for null', () => {
    expect(parseTab(null)).toBe(DEFAULT_TAB)
  })

  it('strips the # before comparing', () => {
    expect(parseTab('#schema')).toBe('schema')
    expect(parseTab('schema')).toBe('schema')
  })
})
