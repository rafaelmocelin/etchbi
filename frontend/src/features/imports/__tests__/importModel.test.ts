import { describe, expect, it } from 'vitest'

import {
  MAX_FILE_BYTES, defaultDatasetName, fileImportPath, fileOverview, formatImportedAt,
  importDestination, importRouteSelection, previewCellText, previewSelection, previewSummary,
  quickReportChoice, reportChoices, validateImportFile,
  type ImportPreview, type ImportResult,
} from '../importModel'

describe('approved files', () => {
  it('carries a saved label only for a matching format before an explicit choice', () => {
    const source = {
      format: 'pdf', selection_label: 'Page 2, table 1', name: 'Stock', row_count: 3,
      imported_at: '2026-10-01', digest: 'before', as_of: null,
    }
    expect(previewSelection('inventory.PDF', source)).toBe('Page 2, table 1')
    expect(previewSelection('inventory.pdf', source, 0)).toBe(0)
    expect(previewSelection('inventory.xlsx', source)).toBe(0)
    expect(previewSelection('inventory.csv', source)).toBe(0)
    expect(previewSelection('inventory.xlsx', { ...source, format: 'xlsx', selection_label: '0' })).toBe('0')
    expect(previewSelection('inventory.pdf')).toBe(0)
  })

  it('keeps import routes separate from connection prefills and editor routes', () => {
    expect(importRouteSelection('?source=db&replace=a')).toBeNull()
    expect(fileImportPath('d')).toBe('/datasets/new?source=file&replace=d')
    expect(importRouteSelection('?source=file&replace=d')).toEqual({ replaceId: 'd' })
    const saved: ImportResult = {
      dataset_id: 'abc', configurator_state: 'ready', report_id: null, refresh_queued: 0,
    }
    expect(importDestination(saved)).toBe('/datasets/abc/settings')
    expect(importDestination({ ...saved, configurator_state: 'pending' })).toBe('/datasets/abc/configure')
    expect(importDestination({ ...saved, report_id: 'x' })).toBe('/datasets/abc/reports/x?view=draft')
  })

  it('accepts only supported, bounded files and preserves embedded periods in names', () => {
    for (const suffix of ['csv', 'tsv', 'XLSX', 'PDF', 'etchbi.json']) {
      const name = 'Sales.2026.' + suffix
      expect(validateImportFile({ name, size: MAX_FILE_BYTES })).toBeNull()
      expect(defaultDatasetName(name, null)).toBe('Sales.2026')
    }
    expect(validateImportFile({ name: 'a.xlsm', size: 1 })).toMatch(/XLSX/)
    expect(validateImportFile({ name: 'a.pdf', size: 0 })).toMatch(/empty/)
    expect(validateImportFile({ name: 'a.csv', size: MAX_FILE_BYTES + 1 })).toMatch(/10 MiB/)
  })

  it('omits stale numeric selections for row counts and offers only usable measures', () => {
    const text = { name: 'name', data_type: 'text' }
    const amount = { name: 'sales', data_type: 'numeric' }
    expect(reportChoices([text], 'count', '').aggregateOptions.map(item => item.value)).toEqual(['', 'count'])
    const fields = reportChoices([text, amount], 'sum', 'sales')
    expect(fields.measureOptions).toEqual([{ label: 'sales', value: 'sales' }])
    expect(fields.groupOptions.map(item => item.value)).toEqual(['', 'name'])
    expect(quickReportChoice('count', 'name', 'sales')).toEqual({ aggregate: 'count', x: 'name' })
    expect(quickReportChoice('sum', 'name', 'sales')).toEqual({ aggregate: 'sum', x: 'name', y: 'sales' })
    expect(quickReportChoice('sum', '', '')).toBeNull()
    expect(quickReportChoice('invalid', '', '')).toBeNull()
  })

  it('distinguishes rows in the preview from total rows and preserves nulls and zeroes', () => {
    const preview: ImportPreview = {
      format: 'tsv', selection: 0, digest: 'v', options: [], warnings: [], report: null,
      columns: [{ name: 'value', data_type: 'bigint' }], rows: [[0], [1]], row_count: 20,
    }
    expect(previewSummary(preview)).toBe('20 rows · 1 column · First 2 rows shown')
    expect([null, 0, false, '003'].map(previewCellText)).toEqual(['Missing', '0', 'false', '003'])
    expect(fileOverview({
      format: 'etchbi', selection_label: null, row_count: 1, name: 'd', as_of: '2026-11-12',
      imported_at: '2026-11-12T22:00:00Z', digest: '123',
    })).toContain('.etchbi.json · 1 row · As of 2026-11-12 · Imported ')
    expect(formatImportedAt('unknown')).toBe('unknown')
  })
})

it('needs two separate measures for a rate and never submits stale denominators', () => {
  const click = { name: 'clicks', data_type: 'bigint' }
  const views = { name: 'views', data_type: 'bigint' }
  const site = { name: 'site', data_type: 'text' }
  const single = reportChoices([click, site], 'count', '')
  expect(single.aggregateOptions.map(x => x.value)).not.toContain('ratio')
  const fields = reportChoices([click, views, site], 'ratio', 'clicks', 'views')
  expect(fields.aggregateOptions.map(x => x.value)).toContain('ratio')
  expect(fields.denominatorOptions.map(x => x.value)).toEqual(['views'])
  expect(fields.groupOptions.map(x => x.value)).toEqual(['', 'site'])
  expect(quickReportChoice('ratio', 'site', 'clicks')).toBeNull()
  expect(quickReportChoice('ratio', 'site', 'clicks', 'clicks')).toBeNull()
  expect(quickReportChoice('ratio', 'views', 'clicks', 'views')).toBeNull()
  expect(quickReportChoice('sum', 'site', 'clicks', 'views')).toEqual({
    aggregate: 'sum', x: 'site', y: 'clicks',
  })
})
