import { expect, test, type Request } from '@playwright/test'
import { mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'

import {
  ADD_BOTH_PROMPT,
  ADD_BOTH_RECEIPT,
  BUILD_PROMPT,
  acceptanceEnv,
  apiPath,
  awaitCompletedAssistant,
  closeVisualMenu,
  expectAddedViewsInSourceOrder,
  findOwningDashboard,
  loadOperations,
  loadReport,
  loadTurns,
  loadViewDataTexts,
  parseEvents,
  placedOrder,
  signIn,
  viewSnapshot,
} from './complete-answer-helpers'

const { workspaceId, datasetId, conversationId, evidenceDir } = acceptanceEnv()
const answerRoute = `/datasets/${datasetId}/conversations/${conversationId}`
const libraryRoute = `/datasets/${datasetId}/kept-answers`
const DAILY = /Daily clicks · August 2026/
const MONTHLY = /Traffic, clicks and signups · August vs July 2026/
const KEEP_ANSWER_TURN_PATH = /\/conversations\/[^/]+\/turns\/[^/]+\/keep$/

test('complete Answer: individual Keep, whole-answer Keep, refresh, Add both with replay, and Undo', async ({ page }) => {
  await mkdir(evidenceDir, { recursive: true })
  const results: Record<string, unknown> = {}
  try {
    await signIn(page)
    await page.goto(answerRoute)
    await expect(page.getByRole('button', { name: /Keep answer · 2 visuals/ })).toBeVisible()
    await expect(page.getByText(DAILY).first()).toBeVisible()
    await expect(page.getByText(MONTHLY).first()).toBeVisible()
    await page.screenshot({ path: path.join(evidenceDir, 'live-answer-before-keep.png'), fullPage: true })

    // Phase 1: one visual first. Keeping one visual must not claim the whole Answer.
    await page.getByRole('button', { name: new RegExp(`Actions for ${DAILY.source}`) }).click()
    const visualKeepResponse = page.waitForResponse(
      (response) => response.request().method() === 'POST' && KEEP_ANSWER_TURN_PATH.test(new URL(response.url()).pathname),
    )
    await page.getByRole('menuitem', { name: 'Keep this visual' }).click()
    const visualKeep = await visualKeepResponse
    expect(visualKeep.status()).toBe(201)
    const visualKeepBody = (await visualKeep.json()) as { kind: string; pin_id: string }
    expect(visualKeepBody.kind).toBe('visual')
    results.individual_keep = { status: visualKeep.status(), kind: visualKeepBody.kind, pin_id: visualKeepBody.pin_id }

    await page.reload()
    await expect(page.getByRole('button', { name: /Keep answer · 2 visuals/ })).toBeVisible()
    await expect(page.getByText('Answer kept · 2 visuals')).toHaveCount(0)
    await page.getByRole('button', { name: new RegExp(`Actions for ${DAILY.source}`) }).click()
    await expect(page.getByRole('menuitem', { name: 'Kept' })).toBeVisible()
    await closeVisualMenu(page)
    let sourceTurn = (await loadTurns(page, workspaceId, conversationId)).find(
      (turn) => turn.role === 'assistant' && turn.visuals?.length === 2,
    )!
    expect(sourceTurn.kept_answer_id).toBeNull()
    expect(sourceTurn.kept_visual_ids).toEqual(['answer'])
    results.individual_reload = { kept_answer_id: sourceTurn.kept_answer_id, kept_visual_ids: sourceTurn.kept_visual_ids }
    await page.screenshot({ path: path.join(evidenceDir, 'independent-visual-kept.png'), fullPage: true })

    // Phase 2: whole-answer Keep reuses the individually kept visual and adds the other.
    const keepResponse = page.waitForResponse(
      (response) => response.request().method() === 'POST' && KEEP_ANSWER_TURN_PATH.test(new URL(response.url()).pathname),
    )
    await page.getByRole('button', { name: /Keep answer · 2 visuals/ }).click()
    const keep = await keepResponse
    expect(keep.status()).toBe(201)
    const kept = (await keep.json()) as {
      kind: string
      kept_answer_id: string
      visual_count: number
      items: Array<{ visual_id: string; pin_id: string }>
    }
    expect(kept.kind).toBe('answer')
    expect(kept.visual_count).toBe(2)
    expect(kept.items.map((item) => item.visual_id)).toEqual(['answer', 'monthly'])
    results.keep = { status: keep.status(), kept_answer_id: kept.kept_answer_id, visual_ids: kept.items.map((item) => item.visual_id) }
    await expect(page.getByText('Answer kept · 2 visuals')).toBeVisible()
    await page.screenshot({ path: path.join(evidenceDir, 'live-answer-kept.png'), fullPage: true })

    await page.reload()
    await expect(page.getByText('Answer kept · 2 visuals')).toBeVisible()
    sourceTurn = (await loadTurns(page, workspaceId, conversationId)).find(
      (turn) => turn.role === 'assistant' && turn.visuals?.length === 2,
    )!
    expect(sourceTurn.kept_answer_id).toBe(kept.kept_answer_id)
    // Whole-answer and per-visual state are independent: kept_visual_ids lists only the
    // visuals kept on their own (test_kept_answers_api.py asserts the same), so the
    // group's members do not mark their visuals as individually kept.
    expect(sourceTurn.kept_visual_ids).toEqual(['answer'])
    results.reload = { kept_answer_id: sourceTurn.kept_answer_id, kept_visual_ids: sourceTurn.kept_visual_ids }

    // Cross-workspace reads must not see the group.
    const foreignWorkspaceId = '99999999-9999-4999-8999-999999999999'
    const crossWorkspace = await page.request.get(apiPath(foreignWorkspaceId, `/kept-answers/${kept.kept_answer_id}`))
    expect([403, 404]).toContain(crossWorkspace.status())
    results.cross_workspace_read = crossWorkspace.status()

    // Library detail: deep link must open the saved Answer without a fallback.
    await page.goto(`${libraryRoute}?answer=${kept.kept_answer_id}`)
    const answerDialog = page.getByRole('dialog')
    await expect(answerDialog, 'deep link should open the saved Answer').toBeVisible({ timeout: 30_000 })
    await expect(answerDialog.getByTestId('saved-answer-narrative')).toContainText(/sessions|traffic|signups/i)
    await expect(answerDialog.locator('.saved-answer-visual')).toHaveCount(2)
    await expect(answerDialog.locator('.saved-answer-visual').nth(0).locator('h3').first()).toContainText(DAILY)
    await expect(answerDialog.locator('.saved-answer-visual').nth(1).locator('h3').first()).toContainText(MONTHLY)
    await page.screenshot({ path: path.join(evidenceDir, 'kept-answer-detail.png'), fullPage: true })
    await page.keyboard.press('Escape')

    // Refresh all runs every saved recipe without a model call and reports each member.
    const savedCards = page.locator('[data-testid="saved-answer-card"]')
    await expect(savedCards).toHaveCount(1)
    const refreshResponse = page.waitForResponse(
      (response) => response.request().method() === 'POST' && response.url().endsWith('/refresh'),
    )
    await savedCards.first().getByRole('button', { name: 'Refresh all' }).click()
    const refresh = await refreshResponse
    expect(refresh.status()).toBe(200)
    const refreshed = (await refresh.json()) as { status: string; items: Array<{ visual_id: string; status: string }> }
    expect(refreshed.status).toBe('refreshed')
    expect(refreshed.items.map((item) => item.status)).toEqual(['refreshed', 'refreshed'])
    results.refresh = { status: refreshed.status, items: refreshed.items.map(({ visual_id, status }) => ({ visual_id, status })) }

    // Per-visual state after reload: daily was kept on its own; monthly only inside the
    // group, so its own menu still offers Keep. The whole-answer state stays on the footer.
    await page.goto(answerRoute)
    await expect(page.getByText('Answer kept · 2 visuals')).toBeVisible()
    await page.getByRole('button', { name: new RegExp(`Actions for ${DAILY.source}`) }).click()
    await expect(page.getByRole('menuitem', { name: 'Kept' })).toBeVisible()
    await closeVisualMenu(page)
    await page.getByRole('button', { name: new RegExp(`Actions for ${MONTHLY.source}`) }).click()
    await expect(page.getByRole('menuitem', { name: 'Keep this visual' })).toBeVisible()
    await closeVisualMenu(page)
    results.individual_state_after_reload = { daily: 'Kept', monthly: 'Keep this visual' }

    // Phase 3: a baseline report with one unrelated view, from this composer submission.
    const knownBeforeBuild = new Set((await loadTurns(page, workspaceId, conversationId)).map((turn) => turn.id))
    await page.getByPlaceholder(/Ask anything about your data/).fill(BUILD_PROMPT)
    await page.getByRole('button', { name: 'Send' }).click()
    const build = await awaitCompletedAssistant(page, workspaceId, conversationId, BUILD_PROMPT, knownBeforeBuild)
    expect(build.assistant.operation_ids.length).toBeGreaterThan(0)
    const buildOperationId = build.assistant.operation_ids[0]!
    const baseline = await findOwningDashboard(page, workspaceId, datasetId, buildOperationId)
    const baselineReport = await loadReport(page, workspaceId, baseline.id)
    expect(baselineReport.layout).toHaveLength(1)
    const unrelatedBefore = viewSnapshot(baselineReport.layout[0]!)
    const controlsBefore = baselineReport.controls
    const operationsBeforeAdd = await loadOperations(page, workspaceId, baseline.id)
    const beforeAddOperationIds = new Set(operationsBeforeAdd.map((operation) => operation.id))
    expect(beforeAddOperationIds.has(buildOperationId)).toBe(true)
    results.baseline_report = {
      dashboard_id: baseline.id,
      build_turn_id: build.assistant.id,
      build_operation_id: buildOperationId,
      view_count: baselineReport.layout.length,
      operation_count_before_add: operationsBeforeAdd.length,
    }

    // Phase 4: Add both from the original Answer, exactly once through the UI.
    const knownBeforeAdd = new Set((await loadTurns(page, workspaceId, conversationId)).map((turn) => turn.id))
    let addRequest: { url: string; body: Record<string, unknown> } | undefined
    const onRequest = (request: Request) => {
      if (request.method() !== 'POST' || !request.url().includes('/messages')) return
      const body = request.postDataJSON() as Record<string, unknown> | undefined
      if (body?.add_to_report) addRequest = { url: request.url(), body }
    }
    page.on('request', onRequest)
    const addResponsePromise = page.waitForResponse(
      (response) =>
        response.request().method() === 'POST' &&
        response.url().includes('/messages') &&
        Boolean((response.request().postDataJSON() as { add_to_report?: unknown } | null)?.add_to_report),
    )
    await page.getByRole('button', { name: /Add all answer visuals to the report/ }).click()
    const addResponse = await addResponsePromise
    expect(addResponse.status()).toBe(200)
    page.off('request', onRequest)
    expect(addRequest?.body.request_id).toBeTruthy()

    const addTurns = await awaitCompletedAssistant(page, workspaceId, conversationId, ADD_BOTH_PROMPT, knownBeforeAdd)
    expect(addTurns.assistant.content).toBe(ADD_BOTH_RECEIPT)
    expect(addTurns.assistant.operation_ids).toHaveLength(1)
    const addOperationId = addTurns.assistant.operation_ids[0]!
    await expect(page.getByText(ADD_BOTH_RECEIPT).first()).toBeVisible({ timeout: 60_000 })

    // Identify the new operation from the receipt, not by counting. The baseline build's
    // operation is already in the snapshot and must not count as an Add.
    const operationsAfterAdd = await loadOperations(page, workspaceId, baseline.id)
    const addOperation = operationsAfterAdd.find((operation) => operation.id === addOperationId)!
    expect(addOperation.op_type).toBe('report_edited')
    expect(addOperation.summary).toBe(ADD_BOTH_RECEIPT)
    expect(addOperation.status).toBe('applied')
    const newOperations = operationsAfterAdd.filter((operation) => !beforeAddOperationIds.has(operation.id))
    expect(newOperations.map((operation) => operation.id)).toEqual([addOperationId])
    results.add_to_report = { status: addResponse.status(), request_id: addRequest!.body.request_id, turn_id: addTurns.assistant.id, operation_id: addOperationId }

    // Authenticated exact replay: same receipt, no new turns or operations.
    const turnIdsBeforeReplay = (await loadTurns(page, workspaceId, conversationId)).map((turn) => turn.id)
    const replay = await page.evaluate(
      async ({ url, body }) => {
        const response = await fetch(url, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) })
        const reader = response.body?.getReader()
        const decoder = new TextDecoder()
        let sse = ''
        if (reader) {
          while (true) {
            const { done, value } = await reader.read()
            if (done) break
            sse += decoder.decode(value, { stream: true })
            if (sse.includes('event: done') || sse.includes('event: error')) break
          }
          await reader.cancel().catch(() => undefined)
        }
        return { status: response.status, sse }
      },
      { url: new URL(addRequest!.url).pathname + new URL(addRequest!.url).search, body: addRequest!.body },
    )
    expect(replay.status).toBe(200)
    const replayDone = parseEvents(replay.sse).find((event) => event.name === 'done')
    expect(replayDone?.data).toMatchObject({
      turn_id: addTurns.assistant.id,
      operation_ids: addTurns.assistant.operation_ids,
    })
    expect((await loadTurns(page, workspaceId, conversationId)).map((turn) => turn.id)).toEqual(turnIdsBeforeReplay)
    expect(await loadOperations(page, workspaceId, baseline.id)).toHaveLength(operationsAfterAdd.length)
    results.replay = { status: replay.status, receipt: replayDone?.data }

    // The same request id with a different body is refused.
    const changedResponse = await page.evaluate(
      async ({ url, body }) => {
        const response = await fetch(url, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) })
        return { status: response.status }
      },
      {
        url: new URL(addRequest!.url).pathname + new URL(addRequest!.url).search,
        body: { ...addRequest!.body, content: 'Changed body under the same request id' },
      },
    )
    expect(changedResponse.status).toBe(409)
    results.changed_request = changedResponse

    // Structural check of the placed views: two new views, daily then monthly, layout order.
    const afterAdd = await loadReport(page, workspaceId, baseline.id)
    expect(afterAdd.layout).toHaveLength(3)
    const initialIds = [baselineReport.layout[0]!.i]
    const added = placedOrder(afterAdd.layout.filter((item) => !initialIds.includes(item.i)))
    const addedData = await loadViewDataTexts(page, workspaceId, baseline.id, added)
    expectAddedViewsInSourceOrder(added, addedData)
    expect(afterAdd.layout.find((item) => item.i === initialIds[0])).toBeTruthy()
    const period = (afterAdd.controls as { period?: { start?: string } } | null)?.period
    expect(period?.start).toBe('2026-07-01')
    results.report_after_add = {
      dashboard_id: baseline.id,
      layout_count: afterAdd.layout.length,
      added_views: added.map((item) => ({ i: item.i, columns: item.pin_result_columns ?? [] })),
      controls: afterAdd.controls,
    }

    // Phase 5: one UI Undo removes exactly the Add and keeps the unrelated view and controls.
    const undoResponse = page.waitForResponse(
      (response) => response.request().method() === 'POST' && response.url().endsWith(`/operations/${addOperationId}/undo`),
    )
    await page.getByRole('button', { name: 'Undo', exact: true }).click()
    expect((await undoResponse).status()).toBe(200)
    const afterUndo = await loadReport(page, workspaceId, baseline.id)
    expect(afterUndo.layout).toHaveLength(1)
    expect(viewSnapshot(afterUndo.layout[0]!)).toEqual(unrelatedBefore)
    expect(afterUndo.controls).toEqual(controlsBefore)
    const operationsAfterUndo = await loadOperations(page, workspaceId, baseline.id)
    expect(operationsAfterUndo.find((operation) => operation.id === addOperationId)?.status).toBe('undone')
    expect(operationsAfterUndo.find((operation) => operation.id === buildOperationId)?.status).toBe('applied')
    results.undo = { status: 200, operation_id: addOperationId, remaining_layout_count: afterUndo.layout.length }
    await page.screenshot({ path: path.join(evidenceDir, 'report-after-undo.png'), fullPage: true })

    results.outcome = 'PASS'
  } finally {
    results.finished_at = new Date().toISOString()
    await writeFile(path.join(evidenceDir, 'assertions.json'), JSON.stringify(results, null, 2) + '\n')
  }
  await page.goto(`${libraryRoute}?answer=${(results.keep as { kept_answer_id: string }).kept_answer_id}`)
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.screenshot({ path: path.join(evidenceDir, 'final-saved-answer.png'), fullPage: true })
})
