import { execFile, execFileSync } from 'node:child_process'
import { rmSync } from 'node:fs'
import { readFile } from 'node:fs/promises'
import { promisify } from 'node:util'
import path from 'node:path'

import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// Vite dev and Vitest also run from fresh checkouts without a production build.
import './scripts/build-engines.mjs'

const apiTarget = process.env.ETCHBI_DEV_API_TARGET || 'http://localhost:8000'

export default defineConfig({
  plugins: [
    react(),
    {
      name: 'etchbi-offline-download',
      apply: 'serve',
      configureServer(server) {
        // Serve the same standalone download as production without injecting
        // Vite's networked development client into its content security policy.
        let built: Promise<Buffer> | undefined
        server.middlewares.use('/etchbi-report.html', (_request, response, next) => {
          built ??= promisify(execFile)(process.execPath, ['scripts/build-portable.mjs'], { cwd: import.meta.dirname })
            .then(() => readFile(path.join(import.meta.dirname, 'dist/etchbi-report.html')))
          built.then(html => {
            response.setHeader('Content-Type', 'text/html; charset=utf-8')
            response.setHeader('Content-Disposition', 'attachment; filename="etchbi-report.html"')
            response.end(html)
          }).catch(error => { built = undefined; next(error) })
        })
      },
    },
    {
      name: 'etchbi-local-runtime-identity',
      apply: 'serve',
      configureServer(server) {
        // Local startup attestation only; never sent to the browser or API.
        let record: string | undefined
        try {
          record = execFileSync(
            'uv',
            [
              'run',
              '--project',
              'backend',
              'python',
              '-m',
              'backend.shared.runtime_preflight',
              'frontend',
              '--pid',
              String(process.pid),
              '--api-target',
              apiTarget,
            ],
            {
              cwd: path.resolve(import.meta.dirname, '..'),
              encoding: 'utf8',
              timeout: 15000,
              stdio: ['ignore', 'pipe', 'ignore'],
            },
          ).trim()
        } catch {
          server.config.logger.warn(
            'Runtime identity unavailable; acceptance preflight will report UNKNOWN.',
          )
        }
        const cleanup = () => {
          if (record) rmSync(record, { force: true })
        }
        server.httpServer?.once('close', cleanup)
        process.once('exit', cleanup)
      },
    },
  ],
  resolve: {
    alias: {
      '@': path.resolve(import.meta.dirname, './src'),
    },
  },
  server: {
    proxy: {
      '/api': apiTarget,
      '/mcp': apiTarget,
      '/.well-known/oauth-': apiTarget,
      '/health': apiTarget,
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: './src/test/setup.ts',
    // Vitest owns unit/component tests under src/. The Playwright browser gate
    // lives in e2e/ and runs via `make e2e-live` (playwright test), not vitest.
    include: ['src/**/*.{test,spec}.{ts,tsx}'],
    // Pinned to a deliberately non-UTC zone. Times we render to humans ("
    // Unreachable since 14:02") must be in the viewer's own clock, and a suite
    // running in UTC cannot tell a correct local render from a UTC one — it
    // was exactly that blind spot that shipped a three-hour-off outage time.
    env: { TZ: 'America/Sao_Paulo' },
  },
})
