import { execFileSync } from 'node:child_process'
import { mkdirSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { expect, test } from '@playwright/test'

type Fixture = {
  fixture_id: string
  workspace_ids: { primary: string }
  users: { admin: { id: string }; member: { id: string } }
  datasets: { viewer_view: string }
}

type JourneyResult = {
  admin_after_denied_delete: { soft_deleted_at: string | null; status: number }
  admin_delete_first: number
  admin_delete_second: number
  admin_final_get: { soft_deleted_at: string | null; status: number }
  admin_restore_first: number
  admin_restore_second: number
  member_delete: number
  member_get: number
  member_restore: number
}

const testDir = path.dirname(fileURLToPath(import.meta.url))
const repoDir = path.resolve(testDir, '../../..')
const reviewedEvidenceDir = path.join(repoDir, 'quality-reports/e2e-evidence/wave-1')
const fixtureEnvironment = {
  ...process.env,
  ETCHBI_ENVIRONMENT: 'test',
  ETCHBI_UX_FIXTURE_MUTATIONS: '1',
}

let fixture: Fixture

test.beforeAll(() => {
  fixture = JSON.parse(
    execFileSync(
      'uv',
      ['run', '--project', 'backend', 'python', '-m', 'backend.cli', 'ux-fixture', 'create'],
      { cwd: repoDir, encoding: 'utf8', env: fixtureEnvironment },
    ),
  ) as Fixture
})

test.afterAll(() => {
  if (!fixture) return
  execFileSync(
    'uv',
    [
      'run',
      '--project',
      'backend',
      'python',
      '-m',
      'backend.cli',
      'ux-fixture',
      'clear',
      fixture.fixture_id,
    ],
    { cwd: repoDir, encoding: 'utf8', env: fixtureEnvironment },
  )
})

test('wrong-Dataset Conversation lifecycle is non-enumerating and mutation-safe', async (
  { page },
  testInfo,
) => {
  await page.goto('/docs')
  const result = await page.evaluate(
    async ({ workspaceId, datasetId, adminId, memberId }) => {
      const headers = (userId: string) => ({
        'content-type': 'application/json',
        'x-user-id': userId,
        'x-workspace-id': workspaceId,
      })
      const request = async (userId: string, method: string, path: string) => {
        const response = await fetch(path, {
          method,
          headers: headers(userId),
        })
        return response
      }
      const created = await request(
        adminId,
        'POST',
        `/api/workspaces/${workspaceId}/datasets/${datasetId}/conversations`,
      )
      if (created.status !== 201) {
        throw new Error(`Could not create disposable Conversation: ${created.status}`)
      }
      const conversation = (await created.json()) as { id: string }
      const lifecyclePath = `/api/workspaces/${workspaceId}/conversations/${conversation.id}`

      const memberGet = await request(memberId, 'GET', lifecyclePath)
      const memberDelete = await request(memberId, 'DELETE', lifecyclePath)
      const adminAfterDeniedDelete = await request(adminId, 'GET', lifecyclePath)
      const activeAfterDeniedDelete = (await adminAfterDeniedDelete.json()) as {
        soft_deleted_at: string | null
      }
      const adminDeleteFirst = await request(adminId, 'DELETE', lifecyclePath)
      const adminDeleteSecond = await request(adminId, 'DELETE', lifecyclePath)
      const memberRestore = await request(memberId, 'POST', `${lifecyclePath}/restore`)
      const adminRestoreFirst = await request(adminId, 'POST', `${lifecyclePath}/restore`)
      const adminRestoreSecond = await request(adminId, 'POST', `${lifecyclePath}/restore`)
      const adminFinalGet = await request(adminId, 'GET', lifecyclePath)
      const activeAtEnd = (await adminFinalGet.json()) as {
        soft_deleted_at: string | null
      }

      return {
        member_get: memberGet.status,
        member_delete: memberDelete.status,
        admin_after_denied_delete: {
          status: adminAfterDeniedDelete.status,
          soft_deleted_at: activeAfterDeniedDelete.soft_deleted_at,
        },
        admin_delete_first: adminDeleteFirst.status,
        admin_delete_second: adminDeleteSecond.status,
        member_restore: memberRestore.status,
        admin_restore_first: adminRestoreFirst.status,
        admin_restore_second: adminRestoreSecond.status,
        admin_final_get: {
          status: adminFinalGet.status,
          soft_deleted_at: activeAtEnd.soft_deleted_at,
        },
      } satisfies JourneyResult
    },
    {
      workspaceId: fixture.workspace_ids.primary,
      datasetId: fixture.datasets.viewer_view,
      adminId: fixture.users.admin.id,
      memberId: fixture.users.member.id,
    },
  )

  expect(result).toEqual({
    member_get: 404,
    member_delete: 404,
    admin_after_denied_delete: { status: 200, soft_deleted_at: null },
    admin_delete_first: 204,
    admin_delete_second: 204,
    member_restore: 404,
    admin_restore_first: 200,
    admin_restore_second: 200,
    admin_final_get: { status: 200, soft_deleted_at: null },
  })

  const outputDir =
    process.env.ETCHBI_CAPTURE_UX_EVIDENCE === '1'
      ? reviewedEvidenceDir
      : testInfo.outputPath('evidence')
  mkdirSync(outputDir, { recursive: true })
  writeFileSync(
    path.join(outputDir, 'ux-002-browser-api-results.json'),
    `${JSON.stringify(
      {
        contract: 'UX-002 Conversation authorization',
        transport: 'Chromium fetch to the real FastAPI app; no route interception',
        viewport: '1440x900 desktop',
        result,
      },
      null,
      2,
    )}\n`,
  )
  await page.setContent(`
    <main style="box-sizing:border-box;width:100vw;min-height:100vh;padding:64px;background:#f7f4ee;color:#24211e;font:18px/1.5 system-ui">
      <p style="color:#a95735;font-weight:700;letter-spacing:.08em;text-transform:uppercase">Wave 1 · UX-002 · Desktop 1440×900</p>
      <h1 style="font-size:40px;margin:12px 0">Conversation authorization browser/API proof</h1>
      <p>Chromium called the real FastAPI app with a disposable two-Dataset fixture. Requests were not intercepted.</p>
      <pre style="margin-top:32px;padding:28px;border:1px solid #d7cfc3;border-radius:16px;background:white;white-space:pre-wrap">${JSON.stringify(result, null, 2)}</pre>
      <p style="margin-top:28px;font-weight:700">PASS: wrong-Dataset GET/Delete/Restore returned 404; denied Delete changed no state; Delete and Restore retries were idempotent.</p>
    </main>
  `)
  await page.screenshot({
    path: path.join(outputDir, 'ux-002-browser-api-1440x900.png'),
    fullPage: false,
  })
})
