import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'

import * as jobsApi from '@/features/jobs/api'
import { JobsPage } from '@/features/jobs/JobsPage'
import { getActiveWorkspaceId } from '@/lib/auth'
import type { CapabilityString } from '@/lib/capabilities'
import * as capabilityContext from '@/lib/useCapabilities'

vi.mock('@/features/jobs/api', async () => {
  const actual = await vi.importActual<typeof import('@/features/jobs/api')>(
    '@/features/jobs/api',
  )

  return {
    ...actual,
    listJobs: vi.fn(),
    getQueueSnapshot: vi.fn(),
    retryJob: vi.fn(),
    retryJobs: vi.fn(),
    cancelJob: vi.fn(),
  }
})

vi.mock('@/lib/useCapabilities', () => ({
  useCapabilities: vi.fn(),
}))

function allow(...granted: CapabilityString[]) {
  return {
    hasCapability: (capability: CapabilityString) => granted.includes(capability),
    hasAnyCapability: (capabilities: readonly CapabilityString[]) =>
      capabilities.some((capability) => granted.includes(capability)),
    authorizationVersion: granted.join(','),
  }
}

const WAREHOUSE_ERROR =
  'asyncpg.exceptions.ConnectionDoesNotExistError: connection was closed in the ' +
  'middle of operation\n  host=warehouse.internal port=5432 db=analytics'

function iso(minutesAgo: number): string {
  return new Date(Date.now() - minutesAgo * 60_000).toISOString()
}

function job(overrides: Partial<jobsApi.JobRecord> = {}): jobsApi.JobRecord {
  return {
    id: 'job-1',
    job_type: 'refresh_pin',
    status: 'failed',
    created_at: iso(5),
    started_at: iso(5),
    completed_at: iso(4),
    run_after: null,
    attempt: 3,
    max_attempts: 3,
    manual_retries: 0,
    error: WAREHOUSE_ERROR,
    error_code: 'ConnectionDoesNotExistError',
    error_fingerprint: 'fp-warehouse',
    subject: { type: 'pin', id: 'pin-1', label: 'Weekly revenue by region' },
    is_sweep: false,
    ...overrides,
  }
}

function queue(
  overrides: Partial<jobsApi.QueueSnapshot> = {},
): jobsApi.QueueSnapshot {
  return {
    depth: 2,
    running: 1,
    oldest_pending_age_s: 30,
    workers: [{ id: 'worker-1', last_seen_at: new Date().toISOString(), claimed: 1 }],
    worker_online: true,
    last_heartbeat_at: new Date().toISOString(),
    checked_at: new Date().toISOString(),
    ...overrides,
  }
}

const INCIDENT_JOBS = [
  job({ id: 'j1' }),
  job({ id: 'j2', subject: { type: 'pin', id: 'pin-2', label: 'Checkout funnel' } }),
  job({ id: 'j3', subject: { type: 'dataset', id: 'ds-1', label: 'public.orders' } }),
]

function renderPage() {
  return render(
    <MemoryRouter>
      <JobsPage />
    </MemoryRouter>,
  )
}

describe('JobsPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(
      allow('view_operations', 'manage_workspace'),
    )
    vi.mocked(jobsApi.listJobs).mockResolvedValue(INCIDENT_JOBS)
    vi.mocked(jobsApi.getQueueSnapshot).mockResolvedValue(queue())
  })

  it('changes the job grouping from the editorial dropdown', async () => {
    const groupingKey = `etchbi.jobs.${getActiveWorkspaceId()}.grouping`
    const previousGrouping = window.localStorage.getItem(groupingKey)

    try {
      renderPage()
      await screen.findByText('Weekly revenue by region')

      const groupingSelect = screen.getByRole('combobox', { name: 'Group jobs by' })
      await userEvent.click(groupingSelect)
      await userEvent.click(screen.getByRole('option', { name: 'Group: job kind' }))

      expect(groupingSelect).toHaveTextContent('Group: job kind')
    } finally {
      if (previousGrouping === null) window.localStorage.removeItem(groupingKey)
      else window.localStorage.setItem(groupingKey, previousGrouping)
    }
  })

  // UX-007 Slice B — Round 13 withdrew these links because the response had no
  // parent Dataset id and the hrefs landed on an unmatched shell. The subject
  // now carries it, so the link comes back — as a real, canonical destination.
  it('links a subject to its canonical destination once one can be built', async () => {
    vi.mocked(jobsApi.listJobs).mockResolvedValue([
      job({
        id: 'j-linked',
        subject: {
          type: 'dashboard',
          id: 'dash-1',
          label: 'Daily conversion',
          dataset_id: 'ds-1',
        },
      }),
    ])

    // The destination's own capability is required, not just view_operations.
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(
      allow('view_operations', 'dashboard_view'),
    )
    renderPage()

    const link = await screen.findByRole('link', { name: /daily conversion/i })
    expect(link).toHaveAttribute('href', '/datasets/ds-1/reports/dash-1')
  })

  it('renders a subject as plain text when no destination can be built', async () => {
    vi.mocked(jobsApi.listJobs).mockResolvedValue([
      job({
        id: 'j-deleted',
        subject: { type: 'pin', id: null, label: 'Deleted pin' },
      }),
    ])

    renderPage()

    expect(await screen.findByText('Deleted pin')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /deleted pin/i })).not.toBeInTheDocument()
  })

  it('keeps operations diagnostics read-only without manage_workspace', async () => {
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(allow('view_operations'))
    renderPage()

    const row = (await screen.findAllByRole('button', { expanded: false }))[0]
    expect(jobsApi.listJobs).toHaveBeenCalled()
    expect(jobsApi.getQueueSnapshot).toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: 'Retry all 3' })).not.toBeInTheDocument()
    expect(screen.queryByTitle('Retry job')).not.toBeInTheDocument()
    expect(screen.queryByTitle('Open Weekly revenue by region')).not.toBeInTheDocument()

    fireEvent.click(row)
    fireEvent.keyDown(window, { key: 'r' })
    expect(jobsApi.retryJob).not.toHaveBeenCalled()
  })

  it('does not refresh the retired operations page after a mutation settles', async () => {
    let settleRetry!: () => void
    vi.mocked(jobsApi.retryJob).mockReturnValue(
      new Promise<jobsApi.JobRecord>((resolve) => {
        settleRetry = () => resolve(job())
      }),
    )
    const page = renderPage()

    const retryButtons = await screen.findAllByTitle('Retry job')
    await userEvent.click(retryButtons[0])
    expect(jobsApi.listJobs).toHaveBeenCalledTimes(1)
    page.unmount()

    settleRetry()
    await waitFor(() => expect(jobsApi.retryJob).toHaveBeenCalledTimes(1))
    expect(jobsApi.listJobs).toHaveBeenCalledTimes(1)
  })

  it('collapses same-cause failures into one incident with a bulk retry action', async () => {
    renderPage()

    const bulkRetry = await screen.findByRole('button', { name: 'Retry all 3' })
    // The incident is named by cause and counts its blast radius, rather than
    // rendering three unrelated red rows. (The title also appears in the
    // attention strip above, so scope to the group header.)
    const header = bulkRetry.closest('.jx-grp-head') as HTMLElement
    expect(
      within(header).getByText(/database connection is unreachable/i),
    ).toBeInTheDocument()
    expect(within(header).getByText(/2 pins and 1 dataset are stale/i)).toBeInTheDocument()
  })

  it('gates a bulk retry behind a confirmation that states the blast radius', async () => {
    const user = userEvent.setup()
    vi.mocked(jobsApi.retryJobs).mockResolvedValue({ retried: [], skipped: [] })
    renderPage()

    await user.click(await screen.findByRole('button', { name: 'Retry all 3' }))

    const dialog = await screen.findByRole('dialog')
    // The count sits in its own <b>, so match on the row's whole text.
    expect(dialog.textContent).toMatch(/3\s*jobs will re-enter the queue at attempt 1/i)
    // Nothing has been retried yet — the confirm is a real gate.
    expect(jobsApi.retryJobs).not.toHaveBeenCalled()

    await user.click(within(dialog).getByRole('button', { name: 'Retry anyway' }))
    expect(jobsApi.retryJobs).toHaveBeenCalledTimes(1)
    expect(vi.mocked(jobsApi.retryJobs).mock.calls[0][0].job_ids?.slice().sort()).toEqual(['j1', 'j2', 'j3'])
  })

  it('confirms the visible failed jobs and leaves a pending automatic retry alone', async () => {
    const user = userEvent.setup()
    const retrying = { ...INCIDENT_JOBS[2], status: 'retrying' as const }
    vi.mocked(jobsApi.listJobs).mockResolvedValue([...INCIDENT_JOBS.slice(0, 2), retrying])
    vi.mocked(jobsApi.retryJobs).mockResolvedValue({ retried: [], skipped: [] })
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Retry 2 failed' }))
    const dialog = screen.getByRole('dialog')
    expect(dialog.textContent).toContain('2 pins are stale')
    expect(dialog.textContent).not.toContain('dataset')
    await user.click(within(dialog).getByRole('button', { name: 'Retry anyway' }))
    expect(jobsApi.retryJobs).toHaveBeenCalledTimes(1)
    expect(vi.mocked(jobsApi.retryJobs).mock.calls[0][0].job_ids?.slice().sort()).toEqual(['j1', 'j2'])
    expect(screen.getByTitle('Cancel job')).toBeInTheDocument()
  })

  it('keeps a newly arrived failure outside an open confirmation', async () => {
    vi.mocked(jobsApi.listJobs)
      .mockResolvedValueOnce(INCIDENT_JOBS.slice(0, 2))
      .mockResolvedValue(INCIDENT_JOBS)
    vi.mocked(jobsApi.retryJobs).mockResolvedValue({ retried: [], skipped: [] })
    vi.useFakeTimers()
    try {
      renderPage()
      await act(() => vi.advanceTimersByTimeAsync(0))
      fireEvent.click(screen.getByRole('button', { name: 'Retry all 2' }))
      await act(() => vi.advanceTimersByTimeAsync(10_000))
      expect(screen.getByText('public.orders')).toBeInTheDocument()
      const dialog = screen.getByRole('dialog')
      expect(dialog.textContent).toContain('Retry 2 jobs?')
      fireEvent.click(within(dialog).getByRole('button', { name: 'Retry anyway' }))
      expect(vi.mocked(jobsApi.retryJobs).mock.calls[0][0].job_ids?.slice().sort()).toEqual(['j1', 'j2'])
    } finally {
      vi.useRealTimers()
    }
  })

  it('offers no retry for finished jobs or running work', async () => {
    const user = userEvent.setup()
    vi.mocked(jobsApi.listJobs).mockResolvedValue([
      job({ id: 'finished', status: 'complete', error: null, error_fingerprint: null }),
      job({ id: 'running', status: 'in_progress', error: null, error_fingerprint: null }),
    ])
    renderPage()
    const [row] = await screen.findAllByRole('button', { name: /refresh pin/i })
    row.focus()
    await user.keyboard('rR')
    expect(jobsApi.retryJob).not.toHaveBeenCalled()
    expect(screen.queryByTitle('Run again')).not.toBeInTheDocument()
    expect(screen.queryByTitle('Retry job')).not.toBeInTheDocument()
  })

  it('expands a failed row to the full untruncated error', async () => {
    const user = userEvent.setup()
    renderPage()

    const rows = await screen.findAllByRole('button', { expanded: false })
    await user.click(rows[0])

    // The whole driver message, including the host line the old page sliced off
    // at 80 characters.
    expect(await screen.findByText(/host=warehouse\.internal port=5432/)).toBeInTheDocument()
  })

  it('opens only the focused job and gives arrow navigation real focus', async () => {
    const user = userEvent.setup()
    renderPage()
    const rows = await screen.findAllByRole('button', { name: /refresh pin/i })
    const [first, second] = rows
    first.focus()
    await user.keyboard('{Enter}')
    expect(first).toHaveAttribute('aria-expanded', 'true')
    await user.keyboard('{Enter}')
    expect(first).toHaveAttribute('aria-expanded', 'false')
    await user.keyboard('{ArrowDown}')
    expect(second).toHaveFocus()
    await user.keyboard(' ')
    expect(second).toHaveAttribute('aria-expanded', 'true')
    expect(first).toHaveAttribute('aria-expanded', 'false')
    await user.keyboard('{ArrowUp}')
    expect(first).toHaveFocus()
    await user.keyboard('{Control>}r{/Control}')
    expect(jobsApi.retryJob).not.toHaveBeenCalled()
  })

  it('keeps the Report link and retry button independent of row shortcuts', async () => {
    const user = userEvent.setup()
    vi.mocked(capabilityContext.useCapabilities).mockReturnValue(
      allow('view_operations', 'dashboard_view', 'manage_workspace'),
    )
    vi.mocked(jobsApi.listJobs).mockResolvedValue([
      job({
        job_type: 'refresh_published_report',
        subject: { type: 'dashboard', id: 'd1', label: 'Team', dataset_id: 'ds-1' },
      }),
    ])
    renderPage()
    const row = await screen.findByRole('button', { name: /refresh published report/i })
    const link = within(row).getByRole('link', { name: 'Team' })
    await user.click(row)
    expect(row).toHaveAttribute('aria-expanded', 'true')
    link.focus()
    const open = vi.fn()
    link.addEventListener('click', open)
    await user.keyboard('{Enter}')
    expect(open).toHaveBeenCalledTimes(1)
    expect(row).toHaveAttribute('aria-expanded', 'true')
    screen.getByTitle('Retry job').focus()
    await user.keyboard('r')
    expect(jobsApi.retryJob).not.toHaveBeenCalled()
  })

  it('keeps keyboard retry attached to the focused job through a list update', async () => {
    const initial = job({ id: 'j1', error_fingerprint: null })
    const inserted = job({
      id: 'new', created_at: iso(1), error_fingerprint: null,
      subject: { type: 'pin', id: 'pin-2', label: 'New failure' },
    })
    vi.mocked(jobsApi.listJobs).mockResolvedValueOnce([initial]).mockResolvedValue([inserted, initial])
    vi.mocked(jobsApi.retryJob).mockReturnValue(new Promise(() => {}))
    vi.useFakeTimers()
    try {
      renderPage()
      await act(() => vi.advanceTimersByTimeAsync(0))
      const row = screen.getByRole('button', { name: /weekly revenue/i })
      row.focus()
      fireEvent.click(row)
      await act(() => vi.advanceTimersByTimeAsync(10_000))
      expect(screen.getByText('New failure')).toBeInTheDocument()
      expect(row).toHaveFocus()
      fireEvent.keyDown(row, { key: 'r' })
      expect(jobsApi.retryJob).toHaveBeenCalledTimes(1)
      expect(jobsApi.retryJob).toHaveBeenCalledWith('j1')
    } finally {
      vi.useRealTimers()
    }
  })

  it('distinguishes a job backing off from one that has never run', async () => {
    vi.mocked(jobsApi.listJobs).mockResolvedValue([
      job({
        id: 'retrying',
        status: 'retrying',
        attempt: 2,
        run_after: new Date(Date.now() + 120_000).toISOString(),
        error_fingerprint: 'fp-lonely',
      }),
      job({
        id: 'queued',
        status: 'pending',
        attempt: 0,
        error: null,
        error_code: null,
        error_fingerprint: null,
        completed_at: null,
        started_at: null,
      }),
    ])
    renderPage()

    expect(await screen.findByText(/^Retrying · in 2 m$/)).toBeInTheDocument()
    // 'Queued' is also a sortable column header, so pin this to the status cell.
    expect(screen.getByText('Queued', { selector: '.jx-health' })).toBeInTheDocument()
  })

  it('folds scheduler sweeps into one collapsed group', async () => {
    vi.mocked(jobsApi.listJobs).mockResolvedValue([
      ...INCIDENT_JOBS,
      job({
        id: 's1',
        job_type: 'schedule_pin_refreshes',
        status: 'complete',
        is_sweep: true,
        subject: null,
        error: null,
        error_code: null,
        error_fingerprint: null,
      }),
    ])
    renderPage()

    const sweeps = await screen.findByText('Scheduler sweeps')
    const toggle = sweeps.closest('button')
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
  })

  it('narrows the list by search', async () => {
    const user = userEvent.setup()
    renderPage()

    expect(await screen.findAllByRole('button', { expanded: false })).toHaveLength(3)
    await user.type(screen.getByPlaceholderText(/Search job kind/i), 'checkout')

    // Matched text is split into highlight segments, so assert on the filtered
    // row's accessible container rather than a single fragmented text node.
    await waitFor(() => {
      const rows = screen.getAllByRole('button', { expanded: false })
      expect(rows).toHaveLength(1)
      expect(rows[0]).toHaveTextContent('Checkout funnel')
    })
  })

  it('warns that nothing will run when no worker has checked in', async () => {
    vi.mocked(jobsApi.getQueueSnapshot).mockResolvedValue(
      queue({
        worker_online: false,
        last_heartbeat_at: new Date(Date.now() - 11 * 60_000).toISOString(),
      }),
    )
    renderPage()

    expect(
      await screen.findByText(/No worker has claimed a job recently/i),
    ).toBeInTheDocument()
    expect(screen.getByText(/retrying will not help/i)).toBeInTheDocument()
  })

  it('keeps polling on a fixed interval even with nothing in progress', async () => {
    vi.useFakeTimers()
    try {
      renderPage()
      await vi.advanceTimersByTimeAsync(0)
      expect(jobsApi.listJobs).toHaveBeenCalledTimes(1)

      // Every job here is terminal. The old page stopped polling in exactly
      // this state, which is when a dead worker becomes invisible.
      await vi.advanceTimersByTimeAsync(10_000)
      expect(jobsApi.listJobs).toHaveBeenCalledTimes(2)

      await vi.advanceTimersByTimeAsync(10_000)
      expect(jobsApi.listJobs).toHaveBeenCalledTimes(3)
    } finally {
      vi.useRealTimers()
    }
  })

  it('still renders the list when the queue snapshot is unavailable', async () => {
    vi.mocked(jobsApi.getQueueSnapshot).mockRejectedValue(new Error('nope'))
    renderPage()

    const rows = await screen.findAllByRole('button', { expanded: false })
    expect(rows.some((row) => row.textContent?.includes('Weekly revenue by region'))).toBe(true)
  })

  it('shows a capability-neutral access message on a 403', async () => {
    vi.mocked(jobsApi.listJobs).mockRejectedValue(
      new jobsApi.JobsApiError(403, 'FORBIDDEN', 'nope'),
    )
    renderPage()

    expect(
      await screen.findByText('You do not have access to Jobs diagnostics.'),
    ).toBeInTheDocument()
  })
})
