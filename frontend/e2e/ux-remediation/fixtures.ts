import { test as base } from '@playwright/test'

import { installUxRemediationApi, type UxRemediationApi } from './mock-api'

type UxFixtures = {
  ux: UxRemediationApi
  /**
   * UX-006 Slice D. The suite runs against `vite` in dev mode, so
   * `@/lib/capabilityGuard` is live in the browser: any request the UI issues
   * for a Workspace capability the session says it lacks logs
   * `ui_action_capability_mismatch`. Collected from the console rather than a
   * page global so it survives the navigations these journeys make, and
   * asserted empty in the suite's `afterEach` — which turns the guard from a
   * developer hint into an actual gate on every role journey.
   */
  capabilityMismatches: string[]
}

export const test = base.extend<UxFixtures>({
  capabilityMismatches: async ({ page }, runFixture) => {
    const seen: string[] = []
    page.on('console', (message) => {
      const text = message.text()
      if (text.includes('ui_action_capability_mismatch')) {
        seen.push(text)
      }
    })
    await runFixture(seen)
  },
  ux: async ({ page }, runFixture) => {
    const ux = await installUxRemediationApi(page)
    await runFixture(ux)
  },
})

export { expect } from '@playwright/test'
