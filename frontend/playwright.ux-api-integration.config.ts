import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { defineConfig } from '@playwright/test'

const frontendDir = path.dirname(fileURLToPath(import.meta.url))
const repoDir = path.resolve(frontendDir, '..')

/**
 * Disposable browser-to-real-API security acceptance for UX remediation.
 * Unlike the hermetic UI harness, requests are not intercepted.
 */
export default defineConfig({
  testDir: './e2e/ux-api-integration',
  outputDir: './e2e/artifacts/ux-api-integration/test-results',
  timeout: 60_000,
  retries: 0,
  workers: 1,
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  reporter: [
    ['list'],
    [
      'html',
      {
        outputFolder: './e2e/artifacts/ux-api-integration/html-report',
        open: 'never',
      },
    ],
  ],
  use: {
    baseURL: 'http://127.0.0.1:8001',
    viewport: { width: 1440, height: 900 },
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  webServer: {
    command: 'uv run --project backend python -m backend.cli api --host 127.0.0.1 --port 8001',
    cwd: repoDir,
    url: 'http://127.0.0.1:8001/health',
    reuseExistingServer: false,
    env: {
      ETCHBI_ENVIRONMENT: 'test',
    },
  },
  projects: [
    {
      name: 'desktop-1440',
      use: { viewport: { width: 1440, height: 900 } },
    },
  ],
})
