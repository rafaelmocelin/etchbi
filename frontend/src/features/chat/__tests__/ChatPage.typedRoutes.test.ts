import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const CHAT_PAGE_PATH = resolve(dirname(fileURLToPath(import.meta.url)), '../ChatPage.tsx')
const CHAT_PAGE_SOURCE = readFileSync(CHAT_PAGE_PATH, 'utf-8')
// A deliberately bounded source tripwire, not a JavaScript parser. Behavioral
// ChatPage tests prove which RouteId each action chooses; this check prevents
// raw product-root literals from quietly returning to the migrated module.
const RAW_PRODUCT_PATH = /(['"`])\/(?:datasets|connections|workspace|admin|login|accept-invite)(?:\/|\?|\1|\$\{)/g

describe('ChatPage typed-route policy', () => {
  it('recognizes the hand-built literal forms it is designed to forbid', () => {
    const examples = [
      "navigate('/datasets')",
      'navigate(`/datasets/${datasetId}/chat`)',
      '<Link to="/connections" />',
    ]

    for (const example of examples) {
      expect([...example.matchAll(RAW_PRODUCT_PATH)]).toHaveLength(1)
    }
  })

  it('builds in-product destinations through routePath()', () => {
    expect([...CHAT_PAGE_SOURCE.matchAll(RAW_PRODUCT_PATH)].map((match) => match[0])).toEqual([])
  })
})
