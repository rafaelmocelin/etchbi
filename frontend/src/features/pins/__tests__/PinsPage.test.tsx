import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'

import * as conversationsApi from '@/features/conversations/api'
import * as dashboardsApi from '@/features/dashboards/api'
import type { Dashboard } from '@/features/dashboards/api'
import { PinsPage } from '@/features/pins/PinsPage'
import { savedVisualPin } from '@/features/pins/pinLibrary'
import type { KeptAnswerGroup, Pin } from '@/features/pins/api'
import * as pinsApi from '@/features/pins/api'
import { MessageRenderer } from '@/features/chat/components/MessageRenderer'
import * as datasetContext from '@/lib/useDatasetContext'

vi.mock('@/features/conversations/api', () => ({
  keepTurn: vi.fn(),
  getAppliedContext: vi.fn(),
  getConversationCanvas: vi.fn(),
}))

vi.mock('@/features/pins/api', () => ({
  listPins: vi.fn(),
  listSavedAnswers: vi.fn(),
  getKeptAnswer: vi.fn(),
  refreshKeptAnswer: vi.fn(),
  archiveKeptAnswer: vi.fn(),
  unarchiveKeptAnswer: vi.fn(),
  restoreKeptAnswer: vi.fn(),
  deleteKeptAnswer: vi.fn(),
  getPin: vi.fn(),
  restorePin: vi.fn(),
  softDeletePin: vi.fn(),
  triggerRefresh: vi.fn(),
  setPinRefreshPaused: vi.fn(),
  archivePin: vi.fn(),
  unarchivePin: vi.fn(),
  permanentlyErasePin: vi.fn(),
  listPinVersions: vi.fn(),
  listPinDependencies: vi.fn(),
  getVerificationReview: vi.fn(),
  verifyPin: vi.fn(),
  revokePinVerification: vi.fn(),
  pinErrorDetail: vi.fn(() => null),
}))

vi.mock('@/features/dashboards/api', () => ({
  listDashboards: vi.fn(),
}))

vi.mock('@/features/feedback/FeedbackRow', () => ({
  FeedbackRow: ({ turnId }: { turnId: string }) => (
    <div data-testid="feedback-row">feedback:{turnId}</div>
  ),
}))

vi.mock('@/features/trace/TraceModal', () => ({
  TraceModal: () => <div data-testid="trace-modal" />,
}))

vi.mock('@/lib/useDatasetContext', () => ({
  useDatasetContext: vi.fn(),
}))

vi.mock('@/widgets/WidgetRenderer', () => ({
  WidgetRenderer: ({ spec, rows }: { spec: Record<string, unknown>; rows?: Record<string, unknown>[] }) => (
    <div data-testid="saved-widget" data-spec-title={String(spec.title)} data-rows={JSON.stringify(rows ?? [])} />
  ),
}))

function makePin(overrides: Partial<Pin> & { id: string }): Pin {
  const { id, ...rest } = overrides
  return {
    id,
    workspace_id: 'ws-1',
    dataset_id: 'dataset-1',
    conversation_id: null,
    turn_id: null,
    title: overrides.title ?? `Pin ${overrides.id}`,
    original_question: overrides.original_question ?? 'A question?',
    sql: 'SELECT 1',
    widget_spec: overrides.widget_spec ?? { widget: 'single_number', version: 1 },
    prose: null,
    widget_catalog_version: 'v1',
    skill_version: 'v1',
    time_reference_mode: 'as_written',
    last_refreshed_at: null,
    last_refresh_started_at: null,
    last_result_rows: null,
    last_refresh_error: null,
    refresh_paused: false,
    soft_deleted_at: null,
    created_at: '2026-05-01T00:00:00Z',
    created_by: null,
    dashboard_count: 0,
    ...rest,
  }
}

function makeDashboard(id: string, title: string, pinIds: string[]): Dashboard {
  return {
    id,
    workspace_id: 'ws-1',
    dataset_id: 'dataset-1',
    title,
    layout: pinIds.map((i) => ({ i, x: 0, y: 0, w: 4, h: 4 })),
    version: 1,
    soft_deleted_at: null,
    created_at: '2026-05-01T00:00:00Z',
    created_by: null,
  }
}

function DashboardDetailRoute() {
  const location = useLocation()
  return (
    <div data-testid="dashboard-detail">
      {location.pathname}
      {location.search}
    </div>
  )
}

function ChatRoute() {
  const location = useLocation()
  return <div data-testid="chat-detail">{location.pathname}</div>
}

function renderPinsPage(datasetId = 'dataset-1', search = '') {
  return render(
    <MemoryRouter initialEntries={[`/datasets/${datasetId}/kept-answers${search}`]}>
      <Routes>
        <Route path="/datasets/:datasetId/kept-answers" element={<PinsPage workspaceId="ws-1" />} />
        <Route
          path="/datasets/:datasetId/reports/:dashboardId"
          element={<DashboardDetailRoute />}
        />
        <Route path="/datasets/:datasetId/conversations/:conversationId" element={<ChatRoute />} />
      </Routes>
    </MemoryRouter>,
  )
}

function makeGroup(): KeptAnswerGroup {
  const first = makePin({
    id: 'pin-clicks', title: 'Daily clicks', origin: 'kept_answer_group',
    widget_spec: { widget: 'time_trend', version: 1, title: 'Daily clicks chart', x_label: 'Day', y_label: 'Clicks', series: { name: 'Clicks', points: [{ x: '2026-05-01', y: 120 }] } },
    last_result_rows: [{ day: '2026-05-01', clicks: 120 }],
  })
  const second = makePin({
    id: 'pin-signups', title: 'Signups vs traffic', origin: 'kept_answer_group',
    widget_spec: { widget: 'time_trend', version: 1, title: 'Signups vs traffic chart', x_label: 'Month', y_label: 'Count', series: { name: 'Signups', points: [{ x: 'August', y: 42 }] } },
    last_result_rows: [{ month: 'August', signups: 42, traffic: 90 }],
  })
  return {
    kind: 'answer', id: 'group-uuid', title: 'Traffic and signups', dataset_id: 'dataset-1',
    original_question: 'How did traffic and signups change?',
    original_markdown: 'August signups rose despite lower traffic.\n\n[[visual:second]]\n\nDaily activity follows.\n\n[[visual:first]]',
    created_at: '2026-05-04T00:00:00Z', archived_at: null,
    items: [
      { visual_id: 'first', pin_id: first.id, saved_pin_version_id: 'version-1', pin: { ...first, last_result_version_id: 'version-1' }, recipe_version: null },
      { visual_id: 'second', pin_id: second.id, saved_pin_version_id: 'version-2', pin: { ...second, last_result_version_id: 'version-2' }, recipe_version: null },
    ],
  }
}

/** The Pins route is gated on the `pin_create` capability, but "Open in chat"
 * additionally needs this Dataset's own CHAT grant — the default here holds it,
 * and one test below withholds it. */
function datasetContextValue(canChat: boolean) {
  return {
    datasetId: 'dataset-1',
    name: 'orders',
    schema_version: 'v1',
    hasDrift: false,
    canChat,
  }
}

describe('PinsPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(pinsApi.listSavedAnswers).mockImplementation(async (workspaceId, datasetId, opts) =>
      (await pinsApi.listPins(workspaceId, datasetId, opts)).map((pin) => ({ kind: 'visual' as const, pin })),
    )
    vi.mocked(dashboardsApi.listDashboards).mockResolvedValue([])
    vi.mocked(datasetContext.useDatasetContext).mockReturnValue(datasetContextValue(true))
  })

  it('omits the source action for an answer without a source conversation', async () => {
    vi.mocked(datasetContext.useDatasetContext).mockReturnValue(datasetContextValue(false))
    vi.mocked(pinsApi.listPins).mockResolvedValue([makePin({ id: 'a', title: 'Revenue by site' })])

    renderPinsPage()

    await screen.findByText('Revenue by site')
    await userEvent.click(screen.getByRole('button', { name: /actions for revenue by site/i }))

    expect(
      screen.queryByRole('menuitem', { name: /open source conversation/i }),
    ).not.toBeInTheDocument()
    // The actions this member does hold stay available.
    expect(await screen.findByRole('menuitem', { name: /refresh now/i })).toBeInTheDocument()
  })

  it('renders a dataset breadcrumb, not a "Back to chat" link', async () => {
    vi.mocked(pinsApi.listPins).mockResolvedValue([])
    renderPinsPage()
    await waitFor(() => expect(screen.getByText(/kept answers/i)).toBeInTheDocument())
    // The crumb names the Dataset. It previously asserted the raw id, which is
    // what let a bare UUID ship to users on this surface.
    expect(screen.getByText('orders')).toBeInTheDocument()
    expect(screen.queryByText('dataset-1')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /back to chat/i })).not.toBeInTheDocument()
  })

  it('shows the empty state when there are no pins', async () => {
    vi.mocked(pinsApi.listPins).mockResolvedValue([])
    renderPinsPage()
    await waitFor(() => expect(screen.getByText(/kept answers/i)).toBeInTheDocument())
    expect(screen.getByTestId('pins-empty-state')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'No Kept Answers yet', level: 2 })).toBeInTheDocument()
    expect(screen.getByText('Keep an Answer from a conversation to find it here and refresh it later.')).toBeInTheDocument()
  })

  it('opens a linked complete Answer with original narrative and correctly ordered visual specs once', async () => {
    const group = makeGroup()
    vi.mocked(pinsApi.listSavedAnswers).mockResolvedValue([
      group,
      { kind: 'visual', pin: group.items[0].pin },
      { kind: 'visual', pin: group.items[1].pin },
      { kind: 'visual', pin: makePin({ id: 'standalone', title: 'Standalone pin' }) },
    ])
    vi.mocked(pinsApi.getKeptAnswer).mockResolvedValue(group)
    renderPinsPage('dataset-1', '?answer=group-uuid')

    await waitFor(() => expect(pinsApi.getKeptAnswer).toHaveBeenCalledWith('ws-1', 'group-uuid'))
    const narrative = await screen.findByTestId('saved-answer-narrative')
    expect(narrative).toHaveTextContent('August signups rose despite lower traffic.')
    expect(within(narrative).getAllByTestId('saved-widget').map((widget) => widget.getAttribute('data-spec-title')))
      .toEqual(['Signups vs traffic chart', 'Daily clicks chart'])
    expect(within(narrative).getAllByTestId('saved-widget').map((widget) => widget.getAttribute('data-rows')))
      .toEqual([JSON.stringify([{ month: 'August', signups: 42, traffic: 90 }]), JSON.stringify([{ day: '2026-05-01', clicks: 120 }])])
    expect(within(narrative).getAllByRole('region').filter((region) => region.classList.contains('saved-answer-visual'))
      .map((region) => region.getAttribute('aria-label'))).toEqual(['Signups vs traffic', 'Daily clicks'])
    expect(screen.getAllByTestId('saved-answer-card')).toHaveLength(1)
    expect(screen.getAllByTestId('pin-card')).toHaveLength(1)
    expect(pinsApi.getKeptAnswer).toHaveBeenCalledWith('ws-1', 'group-uuid')
  })

  it('opens only the visual a link names inside a complete Answer', async () => {
    const group = makeGroup()
    vi.mocked(pinsApi.listSavedAnswers).mockResolvedValue([group])
    vi.mocked(pinsApi.getKeptAnswer).mockResolvedValue(group)
    vi.mocked(pinsApi.listPinDependencies).mockResolvedValue([])
    vi.mocked(pinsApi.listPinVersions).mockResolvedValue([])
    vi.mocked(pinsApi.getVerificationReview).mockRejectedValue(new Error('not verified'))
    renderPinsPage('dataset-1', '?answer=group-uuid&visual=second')

    await waitFor(() => expect(pinsApi.getKeptAnswer).toHaveBeenCalledWith('ws-1', 'group-uuid'))
    expect(await screen.findByRole('dialog')).toHaveTextContent('Signups vs traffic')
    expect(screen.queryByTestId('saved-answer-narrative')).not.toBeInTheDocument()
  })

  it('does not open a linked Answer that belongs to another Dataset', async () => {
    const group = { ...makeGroup(), dataset_id: 'dataset-2' }
    vi.mocked(pinsApi.listSavedAnswers).mockResolvedValue([])
    vi.mocked(pinsApi.getKeptAnswer).mockResolvedValue(group)
    renderPinsPage('dataset-1', '?answer=group-uuid')

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not open this saved Answer.')
    expect(screen.queryByTestId('saved-answer-narrative')).not.toBeInTheDocument()
  })

  it('refreshes every group visual and reports partial failure without a success message', async () => {
    const group = makeGroup()
    vi.mocked(pinsApi.listSavedAnswers).mockResolvedValue([group])
    vi.mocked(pinsApi.refreshKeptAnswer).mockResolvedValue({
      kept_answer_id: group.id, status: 'partial_failure', items: [
        { visual_id: 'first', pin_id: 'pin-clicks', status: 'refreshed', error: null, pin: { ...group.items[0].pin, last_refreshed_at: '2026-05-05T00:00:00Z' } },
        { visual_id: 'second', pin_id: 'pin-signups', status: 'failed', error: 'Source unavailable', pin: { ...group.items[1].pin, last_refresh_error: 'Source unavailable' } },
      ],
    })
    renderPinsPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Refresh all' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('1 of 2 visuals could not be refreshed')
    expect(screen.queryByText(/refreshed successfully/i)).not.toBeInTheDocument()
    expect(pinsApi.refreshKeptAnswer).toHaveBeenCalledWith('ws-1', group.id)
    await userEvent.click(screen.getByRole('button', { name: 'Open answer' }))
    expect(await screen.findByText('Latest refresh failed: Source unavailable')).toBeInTheDocument()
  })

  it('searches grouped Answers through their child visual titles and saved markdown', async () => {
    vi.mocked(pinsApi.listSavedAnswers).mockResolvedValue([makeGroup()])
    renderPinsPage()
    await screen.findByTestId('saved-answer-card')
    await userEvent.type(screen.getByRole('searchbox', { name: /search kept answers/i }), 'Signups vs traffic')
    expect(screen.getByTestId('saved-answer-card')).toBeInTheDocument()
    await userEvent.clear(screen.getByRole('searchbox', { name: /search kept answers/i }))
    await userEvent.type(screen.getByRole('searchbox', { name: /search kept answers/i }), 'phrase not in answer')
    expect(screen.queryByTestId('saved-answer-card')).not.toBeInTheDocument()
  })

  it('uses the group id for archive lifecycle actions', async () => {
    const group = makeGroup()
    vi.mocked(pinsApi.listSavedAnswers).mockResolvedValue([group])
    vi.mocked(pinsApi.archiveKeptAnswer).mockResolvedValue({ ...group, archived_at: '2026-05-05T00:00:00Z' })
    renderPinsPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Archive' }))
    await waitFor(() => expect(pinsApi.archiveKeptAnswer).toHaveBeenCalledWith('ws-1', 'group-uuid'))
  })

  it('moves a grouped Answer to Trash through the group delete endpoint', async () => {
    const group = makeGroup()
    vi.mocked(pinsApi.listSavedAnswers).mockResolvedValue([group])
    vi.mocked(pinsApi.deleteKeptAnswer).mockResolvedValue(undefined)
    renderPinsPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Move to trash' }))
    await waitFor(() => expect(pinsApi.deleteKeptAnswer).toHaveBeenCalledWith('ws-1', group.id))
    expect(screen.queryByTestId('saved-answer-card')).not.toBeInTheDocument()
  })

  it('unarchives a grouped Answer from the archived library', async () => {
    const group = { ...makeGroup(), archived_at: '2026-05-05T00:00:00Z' }
    vi.mocked(pinsApi.listSavedAnswers).mockResolvedValue([group])
    vi.mocked(pinsApi.unarchiveKeptAnswer).mockResolvedValue({ ...group, archived_at: null })
    renderPinsPage()
    await userEvent.click(screen.getByRole('tab', { name: 'Archived' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Unarchive' }))
    await waitFor(() => expect(pinsApi.unarchiveKeptAnswer).toHaveBeenCalledWith('ws-1', group.id))
  })

  it('restores grouped Answers from Trash when the API supplies soft-delete state', async () => {
    const group = { ...makeGroup(), soft_deleted_at: '2026-05-05T00:00:00Z' } as KeptAnswerGroup & { soft_deleted_at: string }
    vi.mocked(pinsApi.listSavedAnswers).mockImplementation(async (_workspaceId, _datasetId, opts) =>
      opts?.includeDeleted ? [group] : [],
    )
    vi.mocked(pinsApi.restoreKeptAnswer).mockResolvedValue(makeGroup())
    renderPinsPage()
    await userEvent.click(screen.getByRole('tab', { name: 'Trash' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Restore' }))
    await waitFor(() => expect(pinsApi.restoreKeptAnswer).toHaveBeenCalledWith('ws-1', group.id))
  })

  it('groups pins by dashboard with a staging shelf and a library summary', async () => {
    vi.mocked(pinsApi.listPins).mockResolvedValue([
      makePin({ id: 'a', title: 'Revenue by site' }),
      makePin({ id: 'b', title: 'Signups by tier' }),
      makePin({ id: 'c', title: 'Latest data date' }),
    ])
    vi.mocked(dashboardsApi.listDashboards).mockResolvedValue([
      makeDashboard('dash-1', 'Daily conversion', ['a', 'b']),
    ])

    renderPinsPage()

    await screen.findByText('Revenue by site')
    // staging shelf holds the pin on no dashboard
    expect(screen.getByRole('region', { name: /not on any report/i })).toBeInTheDocument()
    // one group per hosting dashboard
    const group = screen.getByRole('region', { name: 'Daily conversion' })
    expect(within(group).getByText('Revenue by site')).toBeInTheDocument()
    expect(within(group).getByText('Signups by tier')).toBeInTheDocument()
    // library summary line
    expect(
      screen.getByText(/3 saved answers across 1 report · 1 not yet used/i),
    ).toBeInTheDocument()
  })

  it('filters pins by the search box', async () => {
    vi.mocked(pinsApi.listPins).mockResolvedValue([
      makePin({ id: 'a', title: 'Revenue by site' }),
      makePin({ id: 'b', title: 'Signups by tier' }),
    ])
    renderPinsPage()

    await screen.findByText('Revenue by site')
    await userEvent.type(screen.getByRole('searchbox', { name: /search kept answers/i }), 'signups')

    await waitFor(() => expect(screen.queryByText('Revenue by site')).not.toBeInTheDocument())
    expect(screen.getByText('Signups by tier')).toBeInTheDocument()
  })

  it('switches to a flat "All pins" view showing each pin\'s location', async () => {
    vi.mocked(pinsApi.listPins).mockResolvedValue([
      makePin({ id: 'a', title: 'Revenue by site' }),
      makePin({ id: 'c', title: 'Latest data date' }),
    ])
    vi.mocked(dashboardsApi.listDashboards).mockResolvedValue([
      makeDashboard('dash-1', 'Daily conversion', ['a']),
    ])
    renderPinsPage()

    await screen.findByText('Revenue by site')
    await userEvent.click(screen.getByRole('button', { name: 'All answers' }))

    // flat view surfaces a per-pin location label
    expect(await screen.findByText('Daily conversion')).toBeInTheDocument()
    expect(screen.getByText('Unused')).toBeInTheDocument()
  })

  it('has no Use in report action: adding to a report happens in chat', async () => {
    vi.mocked(pinsApi.listPins).mockResolvedValue([makePin({ id: 'a', title: 'Revenue by site' })])
    vi.mocked(dashboardsApi.listDashboards).mockResolvedValue([
      makeDashboard('dash-1', 'Executive', []),
    ])

    renderPinsPage()

    await screen.findByText('Revenue by site')
    expect(screen.queryByRole('button', { name: /use in report/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Bulk actions' })).not.toBeInTheDocument()
  })

  it('deletes a pin from its card menu', async () => {
    vi.mocked(pinsApi.listPins).mockResolvedValue([makePin({ id: 'a', title: 'Revenue by site' })])
    vi.mocked(pinsApi.softDeletePin).mockResolvedValue(undefined)

    renderPinsPage()

    await screen.findByText('Revenue by site')
    await userEvent.click(screen.getByRole('button', { name: /actions for revenue by site/i }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Move to Trash' }))

    await waitFor(() => expect(pinsApi.softDeletePin).toHaveBeenCalledWith('ws-1', 'a'))
    await waitFor(() => expect(screen.queryByText('Revenue by site')).not.toBeInTheDocument())
  })

  it('opens the original conversation from a Kept Answer', async () => {
    vi.mocked(pinsApi.listPins).mockResolvedValue([makePin({
      id: 'a', title: 'Revenue by site', conversation_id: 'conv/seeded',
    })])

    renderPinsPage()

    await screen.findByText('Revenue by site')
    await userEvent.click(screen.getByRole('button', { name: /actions for revenue by site/i }))
    await userEvent.click(
      await screen.findByRole('menuitem', { name: /open source conversation/i }),
    )

    expect(await screen.findByTestId('chat-detail')).toHaveTextContent(
      '/datasets/dataset-1/conversations/conv%2Fseeded',
    )
  })

  it('opens a grouped dashboard outside edit mode', async () => {
    vi.mocked(pinsApi.listPins).mockResolvedValue([makePin({ id: 'a', title: 'Revenue by site' })])
    vi.mocked(dashboardsApi.listDashboards).mockResolvedValue([
      makeDashboard('dash-1', 'Executive', ['a']),
    ])

    renderPinsPage()

    await screen.findByText('Revenue by site')
    await userEvent.click(screen.getByRole('button', { name: /open report/i }))

    expect((await screen.findByTestId('dashboard-detail')).textContent).toBe(
      '/datasets/dataset-1/reports/dash-1',
    )
  })

  it('triggers a refresh from the card menu', async () => {
    vi.mocked(pinsApi.listPins).mockResolvedValue([makePin({ id: 'a', title: 'Revenue by site' })])
    vi.mocked(pinsApi.triggerRefresh).mockResolvedValue({ job_id: 'job-1' })

    renderPinsPage()

    await screen.findByText('Revenue by site')
    await userEvent.click(screen.getByRole('button', { name: /actions for revenue by site/i }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /refresh now/i }))

    await waitFor(() => expect(pinsApi.triggerRefresh).toHaveBeenCalledWith('ws-1', 'a'))
  })

  it('waits for the refresh to resolve instead of spinning forever', async () => {
    // Enqueueing is not the outcome. The old handler stamped the start time
    // locally and stopped, so the card read "Refreshing…" until the page was
    // reloaded by hand — on success as much as on failure.
    const before = makePin({ id: 'a', title: 'Revenue by site' })
    vi.mocked(pinsApi.listPins).mockResolvedValue([before])
    vi.mocked(pinsApi.triggerRefresh).mockResolvedValue({ job_id: 'job-1' })
    vi.mocked(pinsApi.getPin).mockResolvedValue({
      ...before,
      last_refreshed_at: new Date(Date.now() + 60_000).toISOString(),
    })

    renderPinsPage()

    await screen.findByText('Revenue by site')
    await userEvent.click(screen.getByRole('button', { name: /actions for revenue by site/i }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /refresh now/i }))

    await waitFor(() => expect(pinsApi.getPin).toHaveBeenCalledWith('ws-1', 'a'), {
      timeout: 5_000,
    })
    await waitFor(() => expect(screen.getByText(/^Fresh/)).toBeInTheDocument(), {
      timeout: 5_000,
    })
  })

  it('pauses and resumes a pin refresh from the card menu', async () => {
    const pin = makePin({ id: 'a', title: 'Revenue by site' })
    vi.mocked(pinsApi.listPins).mockResolvedValue([pin])
    vi.mocked(pinsApi.setPinRefreshPaused).mockResolvedValue({
      ...pin,
      refresh_paused: true,
    })

    renderPinsPage()

    await screen.findByText('Revenue by site')
    await userEvent.click(screen.getByRole('button', { name: /actions for revenue by site/i }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /pause refresh/i }))

    await waitFor(() => expect(pinsApi.setPinRefreshPaused).toHaveBeenCalledWith('ws-1', 'a', true))

    // The menu reads back the pin's real state, so a paused pin offers the
    // inverse action rather than repeating the one already taken.
    await userEvent.click(screen.getByRole('button', { name: /actions for revenue by site/i }))
    expect(await screen.findByRole('menuitem', { name: /resume refresh/i })).toBeInTheDocument()
  })

  it('renders the saved Reading as safe Markdown and keeps provenance in the inspector', async () => {
    const kept = makePin({
      id: 'a',
      title: 'Revenue by site',
      original_question: 'What was revenue by site?',
      semantic_layer_version: 'semantic-v1',
      current_version_id: 'version-1',
      verification_status: 'none',
      prose: '**$4.78M** in revenue.\n\nSecond paragraph.\n\n- **+$1.12M**\n- `SELECT 1`\n\n[Source](https://example.com) <img src=x onerror=alert(1)> [unsafe](javascript:alert(1))',
    })
    vi.mocked(pinsApi.listPins).mockResolvedValue([kept])
    vi.mocked(pinsApi.listPinVersions).mockResolvedValue([
      {
        id: 'version-1',
        pin_id: 'a',
        version: 1,
        sql: 'SELECT 1',
        statements: null,
        widget_spec: kept.widget_spec,
        semantic_layer_version: 'semantic-v1',
        widget_catalog_version: 'v1',
        skill_version: 'v1',
        time_reference_mode: 'as_written',
        change_reason: 'created',
        changed_fields: [],
        created_at: '2026-05-01T00:00:00Z',
        created_by: null,
      },
    ])
    vi.mocked(pinsApi.listPinDependencies).mockResolvedValue([])
    vi.mocked(pinsApi.getVerificationReview).mockResolvedValue({
      pin_id: 'a',
      version_id: 'version-1',
      version: 1,
      question: kept.original_question,
      sql: kept.sql,
      semantic_layer_version: 'semantic-v1',
      current_semantic_layer_version: 'semantic-v1',
      semantic_version_matches: true,
      accepted_paraphrases: [],
      blocking_reasons: [],
    })
    renderPinsPage()
    await screen.findByText('Revenue by site')
    await userEvent.click(screen.getByRole('button', { name: /actions for revenue by site/i }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /inspect and use/i }))

    expect(await screen.findByText('What was revenue by site?')).toBeInTheDocument()
    const answer = screen.getByText('Answer').parentElement!
    expect(answer.querySelectorAll('p')).toHaveLength(3)
    expect(answer.querySelectorAll('p')[0].textContent).toBe('$4.78M in revenue.')
    expect(within(answer).getByText('Second paragraph.').tagName).toBe('P')
    expect(within(answer).getByText('$4.78M')).toHaveProperty('tagName', 'STRONG')
    expect(within(answer).getByRole('list')).toBeInTheDocument()
    expect(within(answer).getByText('SELECT 1').tagName).toBe('CODE')
    expect(within(answer).getByRole('link', { name: 'Source' })).toHaveAttribute('href', 'https://example.com')
    expect(within(answer).queryByRole('link', { name: 'unsafe' })).not.toBeInTheDocument()
    expect(within(answer).queryByRole('img')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'SQL' }))
    expect(screen.getByText('SELECT 1')).toBeInTheDocument()
  })

  it('renders a plain-text legacy Reading and the missing-narrative fallback', async () => {
    vi.mocked(pinsApi.listPins).mockResolvedValue([
      makePin({ id: 'legacy', title: 'Legacy answer', prose: 'Legacy plain Reading.' }),
      makePin({ id: 'missing', title: 'Missing Reading', prose: null }),
    ])
    vi.mocked(pinsApi.listPinVersions).mockResolvedValue([])
    vi.mocked(pinsApi.listPinDependencies).mockResolvedValue([])
    vi.mocked(pinsApi.getVerificationReview).mockResolvedValue({
      pin_id: 'legacy', version_id: 'version-1', version: 1,
      question: 'A question?', sql: 'SELECT 1', semantic_layer_version: null,
      current_semantic_layer_version: 'semantic-v1', semantic_version_matches: true,
      accepted_paraphrases: [], blocking_reasons: [],
    })

    renderPinsPage()
    await screen.findByText('Legacy answer')
    for (const [title, expected] of [
      ['Legacy answer', 'Legacy plain Reading.'],
      ['Missing Reading', 'No narrative was saved.'],
    ]) {
      await userEvent.click(screen.getByRole('button', { name: new RegExp(`actions for ${title}`, 'i') }))
      await userEvent.click(await screen.findByRole('menuitem', { name: /inspect and use/i }))
      const answer = screen.getByText('Answer').parentElement!
      expect(within(answer).getByText(expected)).toBeInTheDocument()
      await userEvent.click(screen.getByRole('button', { name: 'Close' }))
    }
  })

  it('lists archived answers separately and unarchives them', async () => {
    const archived = makePin({
      id: 'archived',
      title: 'Archived revenue',
      archived_at: '2026-05-02T00:00:00Z',
    })
    vi.mocked(pinsApi.listPins).mockImplementation(async (_workspaceId, _datasetId, opts) =>
      opts?.includeArchived && !opts.includeDeleted ? [archived] : [],
    )
    vi.mocked(pinsApi.unarchivePin).mockResolvedValue({
      ...archived,
      archived_at: null,
    })

    renderPinsPage()
    await screen.findByTestId('pins-empty-state')
    await userEvent.click(screen.getByRole('tab', { name: 'Archived' }))
    await screen.findByText('Archived revenue')
    await userEvent.click(screen.getByRole('button', { name: /actions for archived revenue/i }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Unarchive' }))

    await waitFor(() => expect(pinsApi.unarchivePin).toHaveBeenCalledWith('ws-1', 'archived'))
    expect(screen.queryByText('Archived revenue')).not.toBeInTheDocument()
  })

  it('restores answers from Trash', async () => {
    const deleted = makePin({
      id: 'deleted',
      title: 'Deleted revenue',
      soft_deleted_at: '2026-05-03T00:00:00Z',
    })
    vi.mocked(pinsApi.listPins).mockImplementation(async (_workspaceId, _datasetId, opts) =>
      opts?.includeDeleted ? [deleted] : [],
    )
    vi.mocked(pinsApi.restorePin).mockResolvedValue({ ...deleted, soft_deleted_at: null })

    renderPinsPage()
    await screen.findByTestId('pins-empty-state')
    await userEvent.click(screen.getByRole('tab', { name: 'Trash' }))
    await screen.findByText('Deleted revenue')
    await userEvent.click(screen.getByRole('button', { name: /actions for deleted revenue/i }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Restore' }))

    await waitFor(() => expect(pinsApi.restorePin).toHaveBeenCalledWith('ws-1', 'deleted'))
    expect(screen.queryByText('Deleted revenue')).not.toBeInTheDocument()
  })

  it('permanently erases answers from Trash with a dependency warning', async () => {
    const deleted = makePin({
      id: 'deleted',
      title: 'Deleted revenue',
      soft_deleted_at: '2026-05-03T00:00:00Z',
    })
    vi.mocked(pinsApi.listPins).mockImplementation(async (_workspaceId, _datasetId, opts) =>
      opts?.includeDeleted ? [deleted] : [],
    )
    vi.mocked(pinsApi.listPinDependencies).mockResolvedValue([
      { report_id: 'report-1', title: 'Executive report' },
    ])
    vi.mocked(pinsApi.permanentlyErasePin).mockResolvedValue(undefined)
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)

    renderPinsPage()
    await screen.findByTestId('pins-empty-state')
    await userEvent.click(screen.getByRole('tab', { name: 'Trash' }))
    await screen.findByText('Deleted revenue')
    await userEvent.click(screen.getByRole('button', { name: /actions for deleted revenue/i }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Permanently erase' }))

    await waitFor(() => expect(pinsApi.permanentlyErasePin).toHaveBeenCalledWith('ws-1', 'deleted'))
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('Executive report'))
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('cannot be undone'))
    expect(screen.queryByText('Deleted revenue')).not.toBeInTheDocument()
    confirm.mockRestore()
  })
})

// ─── Keep replaces Pin on the conversation answer card ────────────────────────

describe('MessageRenderer — Keep button', () => {
  beforeEach(() => {
    vi.resetAllMocks()
  })

  it('shows Keep only on complete assistant turns with a conversation', () => {
    const { rerender } = render(
      <MessageRenderer
        who="assistant"
        prose="Revenue was $42k."
        state="complete"
        canPin
        conversationId="conv-1"
        turnId="turn-1"
        widgets={[{ type: 'single_number', value: 42 }]}
      />,
    )
    expect(screen.getByRole('button', { name: 'Keep this answer' })).toBeInTheDocument()

    rerender(
      <MessageRenderer
        who="assistant"
        prose="…"
        state="streaming"
        canPin
        conversationId="conv-1"
        turnId="turn-1"
      />,
    )
    expect(screen.queryByRole('button', { name: 'Keep this answer' })).not.toBeInTheDocument()

    rerender(
      <MessageRenderer
        who="assistant"
        prose="…"
        state="incomplete"
        canPin
        conversationId="conv-1"
        turnId="turn-1"
      />,
    )
    expect(screen.queryByRole('button', { name: 'Keep this answer' })).not.toBeInTheDocument()
  })

  it('does not show Keep when canPin is false', () => {
    render(
      <MessageRenderer
        who="assistant"
        prose="Revenue was $42k."
        state="complete"
        canPin={false}
        conversationId="conv-1"
        turnId="turn-1"
      />,
    )
    expect(screen.queryByRole('button', { name: 'Keep this answer' })).not.toBeInTheDocument()
  })

  it('keeps the answer without a pin dialog', async () => {
    vi.mocked(conversationsApi.keepTurn).mockResolvedValue({
      report_id: null,
      tile_id: null,
      pin_id: 'pin-1',
      operation_id: null,
      title: 'Revenue last month?',
      created_report: false,
      run_continuation: false,
    })

    render(
      <MessageRenderer
        who="assistant"
        prose="Revenue was $42k."
        state="complete"
        canPin
        keepEligible
        conversationId="conv-1"
        turnId="turn-1"
        widgets={[{ widget: 'single_number', version: 1, value: '$42k' }]}
      />,
    )

    await userEvent.click(screen.getByRole('button', { name: 'Keep this answer' }))
    await waitFor(() => {
      expect(conversationsApi.keepTurn).toHaveBeenCalledWith('conv-1', 'turn-1')
    })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Kept' })).toBeDisabled()
  })
})


it('renders the saved recipe and refuses cached rows from a different version', () => {
  const child = makeGroup().items[0]!
  const savedSpec = { widget: 'single_number', version: 1, title: 'Saved meaning' }
  const version: NonNullable<typeof child.recipe_version> = { id: child.saved_pin_version_id, pin_id: child.pin_id, version: 1, sql: 'SELECT saved_metric', widget_spec: savedSpec, statements: null, semantic_layer_version: null, widget_catalog_version: 'v1', skill_version: 'v1', time_reference_mode: 'as_written', change_reason: 'kept', changed_fields: [], created_at: child.pin.created_at, created_by: null }
  const mismatched = savedVisualPin({ ...child, recipe_version: version, pin: { ...child.pin, last_result_version_id: 'other-version', last_result_rows: [{ wrong: 999 }] } })
  expect(mismatched.widget_spec).toEqual(savedSpec)
  expect(mismatched.sql).toBe('SELECT saved_metric')
  expect(mismatched.last_result_rows).toBeNull()
  expect(mismatched.result_is_stale).toBe(true)
  const matching = savedVisualPin({ ...child, recipe_version: version, pin: { ...child.pin, last_result_version_id: child.saved_pin_version_id, last_result_rows: [{ saved: 3 }] } })
  expect(matching.last_result_rows).toEqual([{ saved: 3 }])
})
