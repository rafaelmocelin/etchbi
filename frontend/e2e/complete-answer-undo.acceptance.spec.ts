import { expect, test } from '@playwright/test'
import { mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'

import {
  ADD_BOTH_PROMPT,
  ADD_BOTH_RECEIPT,
  acceptanceEnv,
  awaitCompletedAssistant,
  expectAddedViewsInSourceOrder,
  loadOperations,
  loadReport,
  loadTurns,
  loadViewDataTexts,
  placedOrder,
  signIn,
  viewSnapshot,
} from './complete-answer-helpers'

const { workspaceId, datasetId, conversationId, evidenceDir } = acceptanceEnv()
const reportId = process.env.ETCHBI_ACCEPTANCE_REPORT_ID
if (!reportId) throw new Error('ETCHBI_ACCEPTANCE_REPORT_ID (the baseline report from the main spec) is required')

test('Undo Add both from the live report canvas and preserve the unrelated view', async ({ page }) => {
  await mkdir(evidenceDir, { recursive: true })
  const results: Record<string, unknown> = {}
  try {
    await signIn(page)
    await page.goto(`/datasets/${datasetId}/conversations/${conversationId}`)

    // The main spec ends with its own Add undone, so the baseline view is the only one left.
    const before = await loadReport(page, workspaceId, reportId)
    expect(before.layout, 'baseline report should hold only its unrelated view').toHaveLength(1)
    const unrelatedBefore = viewSnapshot(before.layout[0]!)
    const controlsBefore = before.controls
    const initialIds = [before.layout[0]!.i]
    const operationsBefore = await loadOperations(page, workspaceId, reportId)
    const beforeIds = new Set(operationsBefore.map((operation) => operation.id))
    const knownTurns = new Set((await loadTurns(page, workspaceId, conversationId)).map((turn) => turn.id))

    await page.getByRole('button', { name: /Add all answer visuals to the report/ }).click()
    const addTurns = await awaitCompletedAssistant(page, workspaceId, conversationId, ADD_BOTH_PROMPT, knownTurns)
    expect(addTurns.assistant.content).toBe(ADD_BOTH_RECEIPT)
    expect(addTurns.assistant.operation_ids).toHaveLength(1)
    const addOperationId = addTurns.assistant.operation_ids[0]!

    const operationsAfterAdd = await loadOperations(page, workspaceId, reportId)
    const newOperations = operationsAfterAdd.filter((operation) => !beforeIds.has(operation.id))
    expect(newOperations.map((operation) => operation.id)).toEqual([addOperationId])

    const afterAdd = await loadReport(page, workspaceId, reportId)
    expect(afterAdd.layout).toHaveLength(3)
    const added = placedOrder(afterAdd.layout.filter((item) => !initialIds.includes(item.i)))
    expectAddedViewsInSourceOrder(added, await loadViewDataTexts(page, workspaceId, reportId, added))
    expect(viewSnapshot(afterAdd.layout.find((item) => item.i === initialIds[0])!)).toEqual(unrelatedBefore)
    results.add = { turn_id: addTurns.assistant.id, operation_id: addOperationId, added_view_ids: added.map((item) => item.i) }

    const undoResponse = page.waitForResponse(
      (response) => response.request().method() === 'POST' && response.url().endsWith(`/operations/${addOperationId}/undo`),
    )
    await page.getByRole('button', { name: 'Undo', exact: true }).click()
    const response = await undoResponse
    expect(response.status()).toBe(200)

    const after = await loadReport(page, workspaceId, reportId)
    expect(after.layout).toHaveLength(1)
    expect(viewSnapshot(after.layout[0]!)).toEqual(unrelatedBefore)
    expect(after.controls).toEqual(controlsBefore)
    const operationsAfterUndo = await loadOperations(page, workspaceId, reportId)
    expect(operationsAfterUndo.find((operation) => operation.id === addOperationId)?.status).toBe('undone')
    results.undo = {
      status: response.status(),
      operation_id: addOperationId,
      remaining_layout_count: after.layout.length,
      unrelated_view_unchanged: true,
      controls_unchanged: true,
    }
    await page.screenshot({ path: path.join(evidenceDir, 'report-after-undo.png'), fullPage: true })
    results.outcome = 'PASS'
  } finally {
    results.finished_at = new Date().toISOString()
    await writeFile(path.join(evidenceDir, 'assertions.json'), JSON.stringify(results, null, 2) + '\n')
  }
})
