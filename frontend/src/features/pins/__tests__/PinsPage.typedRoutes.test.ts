import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const PINS_PAGE_PATH = resolve(dirname(fileURLToPath(import.meta.url)), '../PinsPage.tsx')
const PINS_PAGE_SOURCE = readFileSync(PINS_PAGE_PATH, 'utf-8')
const RAW_PRODUCT_PATH =
  /(['"`])\/(?:datasets|connections|workspace|admin|login|accept-invite)(?:\/|\?|\1|\$\{)/g

function rawProductPaths(source: string): string[] {
  return [...source.matchAll(RAW_PRODUCT_PATH)].map((match) => match[0])
}

describe('PinsPage typed-route policy', () => {
  it('recognizes the raw literal forms this bounded source-level tripwire protects', () => {
    expect(rawProductPaths('navigate("/datasets")')).toEqual(['"/datasets"'])
    expect(rawProductPaths('navigate(`/datasets/${datasetId}/chat`)')).toEqual(['`/datasets/'])
    expect(rawProductPaths("navigate(routePath('datasets'))")).toEqual([])
  })

  it('builds locally generated product destinations through routePath()', () => {
    expect(rawProductPaths(PINS_PAGE_SOURCE)).toEqual([])
  })
})
