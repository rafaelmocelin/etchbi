import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { defineConfig } from '@playwright/test'

const rootDir = path.dirname(fileURLToPath(import.meta.url))

/**
 * Fast, hermetic UX-remediation harness. API calls are intercepted by its
 * fixtures, so this server is only Vite's static frontend and cannot use
 * Bedrock, backend credentials, or production-like fixture data.
 */
export default defineConfig({
  testDir: './e2e/ux-remediation',
  outputDir: './e2e/artifacts/ux-remediation/test-results',
  timeout: 30_000,
  expect: {
    timeout: 5_000,
    toHaveScreenshot: { maxDiffPixelRatio: 0.01 },
  },
  retries: 0,
  workers: 1,
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  reporter: [['list'], ['html', { outputFolder: './e2e/artifacts/ux-remediation/html-report', open: 'never' }]],
  use: {
    baseURL: 'http://127.0.0.1:4173',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
    video: 'retain-on-failure',
  },
  webServer: {
    command: 'pnpm exec vite --host 127.0.0.1 --port 4173',
    cwd: rootDir,
    url: 'http://127.0.0.1:4173',
    reuseExistingServer: false,
    env: {
      // Disable bootstrap authentication while retaining the owning Workspace
      // for the legacy public-share route under test.
      VITE_BOOTSTRAP_USER_ID: '',
      VITE_BOOTSTRAP_WORKSPACE_ID: 'ws-alpha',
    },
  },
  projects: [
    // Wave 0's removed projects remain represented by their checked-in snapshot
    // artifacts. Future acceptance uses the desktop-only ADR 0012 contract.
    { name: 'desktop-1440', use: { viewport: { width: 1440, height: 900 } } },
  ],
})
