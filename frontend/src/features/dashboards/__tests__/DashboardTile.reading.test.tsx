import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'

import type { HydratedLayoutItem } from '@/features/dashboards/api'
import { DashboardTile } from '@/features/dashboards/components/DashboardTile'
import { NOT_FILTERED_BY_PERIOD, type ReadingView } from '@/features/dashboards/lib/reportPeriod'

vi.mock('@/features/dashboards/api', () => ({
  seedConversationFromPin: vi.fn(),
}))

vi.mock('@/features/pins/api', () => ({
  setPinRefreshPaused: vi.fn(),
}))

vi.mock('@/features/trace/api', () => ({
  getTrace: vi.fn(),
}))

function tile(overrides: Partial<HydratedLayoutItem> = {}): HydratedLayoutItem {
  return {
    i: 'pin-1',
    x: 0,
    y: 0,
    w: 6,
    h: 6,
    pin_title: 'Sign-ups',
    widget_spec: {
      widget: 'single_number',
      version: 1,
      eyebrow: 'Sign-ups',
      label: 'Sign-ups',
      value: '1,204',
    },
    refresh_status: 'ok',
    last_refreshed_at: null,
    last_refresh_error: null,
    drift_status: [],
    ...overrides,
  } as HydratedLayoutItem
}

function renderTile(
  props: {
    tile?: HydratedLayoutItem
    reading?: ReadingView | null
    filterScope?: { tone: 'not_affected'; label: string } | null
    emptyStateReason?: string | null
    onUpdateReading?: (tileId: string) => Promise<void>
  } = {},
) {
  return render(
    <MemoryRouter>
      <DashboardTile
        workspaceId="ws-1"
        dashboardId="dash-1"
        dashboardVersion={3}
        tile={props.tile ?? tile()}
        datasetId="ds-1"
        isEditing={false}
        canNavigateToPin
        filterScope={props.filterScope ?? null}
        emptyStateReason={props.emptyStateReason ?? null}
        reading={props.reading ?? null}
        onUpdateReading={props.onUpdateReading}
        onSwap={vi.fn()}
        onRemove={vi.fn()}
      />
    </MemoryRouter>,
  )
}

const CAPTION = 'No Previous Sign-ups values to compare with.'

it('makes the unabridged count discoverable in an undated Report without a Reading', async () => {
  const item = tile({ period_default: null, reading_label: { filters: [] } })
  item.widget_spec = { ...item.widget_spec, value: '84,698' }
  renderTile({ tile: item })
  const trigger = screen.getByRole('button', { name: 'About Sign-ups' })
  trigger.focus()
  await userEvent.keyboard('{Enter}')
  expect(await screen.findByRole('dialog')).toHaveTextContent('84,698')
  expect(screen.queryByRole('button', { name: 'Update reading' })).toBeNull()
  await userEvent.keyboard('{Escape}')
  await waitFor(() => expect(trigger).toHaveFocus())
})

function captionedTile(extra: Partial<HydratedLayoutItem> = {}): HydratedLayoutItem {
  return tile({
    widget_spec: {
      widget: 'single_number',
      version: 1,
      eyebrow: 'Sign-ups',
      label: 'Sign-ups',
      value: '1,204',
      caption: CAPTION,
    },
    ...extra,
  })
}

const MATCHING: ReadingView = {
  text: 'Sign-ups rose 12% on July.',
  label: 'Written for Aug 2026 vs Jul 2026',
  mismatched: false,
}

describe('DashboardTile Reading and period marker', () => {
  it.each([
    ['an updated Reading', MATCHING],
    ['a changed selection', { ...MATCHING, mismatched: true }],
    ['a saved Answer without a Reading', null],
  ] as const)('marks the saved note as fixed alongside %s', (_, reading) => {
    const note = 'July comparison values are included in the query results.'
    const current = tile()
    renderTile({
      tile: { ...current, widget_spec: { ...current.widget_spec, note } },
      reading,
    })

    const rendered = screen.getByTestId('widget-note')
    expect(rendered).toHaveTextContent('Note stays fixed')
    expect(rendered).toHaveTextContent(note)
    expect(rendered).not.toHaveTextContent('Aug 2026')
  })

  it('puts nothing under the chart: the Reading waits behind the info control', () => {
    const { container } = renderTile({ reading: MATCHING })

    expect(screen.queryByText('Note stays fixed')).not.toBeInTheDocument()
    expect(container.querySelector('.dx-tile__reading')).toBeNull()
    expect(screen.queryByText('Sign-ups rose 12% on July.')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'About Sign-ups' })).toBeInTheDocument()
  })

  it('opens the Reading, what it was written for and the rows on click', async () => {
    renderTile({
      reading: { ...MATCHING, rows: 'Rows: is_manual = false' },
    })

    await userEvent.click(screen.getByRole('button', { name: 'About Sign-ups' }))

    const popover = await screen.findByRole('dialog', { name: 'About Sign-ups' })
    expect(popover).toHaveTextContent('Sign-ups rose 12% on July.')
    expect(screen.getByTestId('view-info-label')).toHaveTextContent('Written for Aug 2026 vs Jul 2026')
    expect(screen.getByTestId('view-info-rows')).toHaveTextContent('Rows: is_manual = false')
    expect(screen.queryByTestId('view-info-different-rows')).not.toBeInTheDocument()
    expect(screen.queryByTestId('view-info-dot')).not.toBeInTheDocument()
  })

  it('opens from the keyboard with Enter and with Space', async () => {
    renderTile({ reading: MATCHING })
    const trigger = screen.getByRole('button', { name: 'About Sign-ups' })

    trigger.focus()
    await userEvent.keyboard('{Enter}')
    expect(await screen.findByRole('dialog')).toBeInTheDocument()

    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())

    trigger.focus()
    await userEvent.keyboard(' ')
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
  })

  it('closes on Escape and returns focus to the trigger', async () => {
    renderTile({ reading: MATCHING })
    const trigger = screen.getByRole('button', { name: 'About Sign-ups' })

    await userEvent.click(trigger)
    await screen.findByRole('dialog')
    await userEvent.keyboard('{Escape}')

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(trigger).toHaveFocus()
  })

  it('opens on a mouse hover and closes once the pointer leaves', async () => {
    renderTile({ reading: MATCHING })
    const trigger = screen.getByRole('button', { name: 'About Sign-ups' })

    fireEvent.pointerEnter(trigger, { pointerType: 'mouse' })
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
    // A hover does not pull focus into the popover.
    expect(screen.getByRole('dialog')).not.toContainElement(document.activeElement as HTMLElement)

    fireEvent.pointerLeave(trigger, { pointerType: 'mouse' })
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('keeps a hover-opened popover open when the trigger is then clicked', async () => {
    renderTile({ reading: MATCHING })
    const trigger = screen.getByRole('button', { name: 'About Sign-ups' })

    fireEvent.pointerEnter(trigger, { pointerType: 'mouse' })
    await screen.findByRole('dialog')
    fireEvent.click(trigger)
    fireEvent.pointerLeave(trigger, { pointerType: 'mouse' })

    await new Promise((resolve) => setTimeout(resolve, 350))
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('does not open on a touch pointer entering, only on the tap', async () => {
    renderTile({ reading: MATCHING })
    const trigger = screen.getByRole('button', { name: 'About Sign-ups' })

    fireEvent.pointerEnter(trigger, { pointerType: 'touch' })
    await new Promise((resolve) => setTimeout(resolve, 250))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()

    fireEvent.click(trigger)
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
  })

  it('flags a Reading written for a different selection on the trigger', async () => {
    renderTile({
      reading: {
        text: 'Sign-ups rose 12% on July.',
        label: 'Written for a different selection: Aug 2026 vs Jul 2026',
        mismatched: true,
      },
    })

    const trigger = screen.getByRole('button', {
      name: 'About Sign-ups — written for a different selection',
    })
    expect(screen.getByTestId('view-info-dot')).toBeInTheDocument()

    await userEvent.click(trigger)
    expect(await screen.findByTestId('view-info-label')).toHaveTextContent(
      'Written for a different selection: Aug 2026 vs Jul 2026',
    )
    expect(screen.getByTestId('view-info-mismatch')).toBeInTheDocument()
  })

  it('marks a view that counts different rows, and the marker opens the same popover', async () => {
    renderTile({
      reading: {
        text: 'North Hub leads.',
        label: null,
        mismatched: false,
        rows: 'Counts different rows from the other views · Rows: all rows',
        rowsDiffer: true,
      },
    })

    const marker = screen.getByTestId('view-info-different-rows')
    expect(marker).toHaveTextContent('Different rows')

    await userEvent.click(marker)

    expect(await screen.findByRole('dialog', { name: 'About Sign-ups' })).toBeInTheDocument()
    expect(screen.getByTestId('view-info-rows')).toHaveTextContent(
      'Counts different rows from the other views · Rows: all rows',
    )
    expect(screen.getByTestId('view-info-rows')).toHaveAttribute('data-differs', 'true')
  })

  it('shows no marker when the view counts what the others count', () => {
    renderTile({ reading: { text: 'Up.', label: null, mismatched: false, rows: 'Rows: all rows' } })

    expect(screen.queryByTestId('view-info-different-rows')).not.toBeInTheDocument()
  })

  it('offers no info control when there is nothing to show', () => {
    renderTile({ tile: tile({ period_default: null }) })

    expect(screen.queryByTestId('view-info-trigger')).not.toBeInTheDocument()
  })

  it('carries the widget caption in the popover on a report view, not under the chart', async () => {
    renderTile({ tile: captionedTile(), reading: MATCHING })

    expect(screen.queryByTestId('widget-caption')).not.toBeInTheDocument()
    expect(screen.queryByText(CAPTION)).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'About Sign-ups' }))

    expect(await screen.findByTestId('view-info-caption')).toHaveTextContent(CAPTION)
  })

  it('opens a report view that has only a caption and no Reading', async () => {
    renderTile({
      tile: captionedTile({
        period_default: { kind: 'fixed', start: '2026-08-01', end: '2026-09-01' },
      }),
    })

    expect(screen.queryByTestId('widget-caption')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'About Sign-ups' }))
    expect(await screen.findByTestId('view-info-caption')).toHaveTextContent(CAPTION)
  })

  it('keeps the caption inline on a tile that is not a report view', () => {
    renderTile({ tile: captionedTile() })

    expect(screen.getByTestId('widget-caption')).toHaveTextContent(CAPTION)
    expect(screen.queryByTestId('view-info-trigger')).not.toBeInTheDocument()
  })

  it('does not caption an empty period with a Reading', () => {
    renderTile({
      emptyStateReason: 'No data for the selected period.',
      reading: MATCHING,
    })

    expect(screen.getByText('No data for the selected period.')).toBeInTheDocument()
    expect(screen.queryByTestId('view-info-trigger')).not.toBeInTheDocument()
  })

  describe('cut-off content', () => {
    function layOut(sizes: { scrollHeight: number; clientHeight: number }) {
      const proto = HTMLElement.prototype
      const originals = {
        scrollHeight: Object.getOwnPropertyDescriptor(proto, 'scrollHeight'),
        clientHeight: Object.getOwnPropertyDescriptor(proto, 'clientHeight'),
      }
      Object.defineProperty(proto, 'scrollHeight', { configurable: true, get: () => sizes.scrollHeight })
      Object.defineProperty(proto, 'clientHeight', { configurable: true, get: () => sizes.clientHeight })
      return () => {
        for (const key of ['scrollHeight', 'clientHeight'] as const) {
          const original = originals[key]
          if (original) Object.defineProperty(proto, key, original)
          else delete (proto as unknown as Record<string, unknown>)[key]
        }
      }
    }

    it('says so when the widget area is cut off', async () => {
      const restore = layOut({ scrollHeight: 400, clientHeight: 200 })
      try {
        renderTile({ reading: MATCHING })
        expect(await screen.findByTestId('tile-more-below')).toHaveTextContent('More below')
      } finally {
        restore()
      }
    })

    it('says nothing when everything fits', () => {
      const restore = layOut({ scrollHeight: 200, clientHeight: 200 })
      try {
        renderTile({ reading: MATCHING })
        expect(screen.queryByTestId('tile-more-below')).not.toBeInTheDocument()
      } finally {
        restore()
      }
    })
  })

  it('shows the quiet "Not filtered by period" marker', () => {
    renderTile({ filterScope: { tone: 'not_affected', label: NOT_FILTERED_BY_PERIOD } })

    expect(screen.getByText('Not filtered by period')).toBeInTheDocument()
  })

  describe('Update reading', () => {
    const MISMATCHED: ReadingView = {
      text: 'Sign-ups rose 12% on July.',
      label: 'Written for a different selection: Aug 2026 vs Jul 2026',
      mismatched: true,
    }

    async function openPopover() {
      await userEvent.click(
        screen.getByRole('button', { name: /^About Sign-ups/ }),
      )
      await screen.findByRole('dialog')
    }

    it('appears in the popover only when mismatched and the viewer can edit, and updates this tile', async () => {
      const onUpdateReading = vi.fn().mockResolvedValue(undefined)
      renderTile({ reading: MISMATCHED, onUpdateReading })

      expect(screen.queryByRole('button', { name: 'Update reading' })).not.toBeInTheDocument()
      await openPopover()
      await userEvent.click(screen.getByRole('button', { name: 'Update reading' }))

      expect(onUpdateReading).toHaveBeenCalledWith('pin-1')
    })

    it('keeps the original reading without offering an unsupported update on an undated file', async () => {
      renderTile({
        tile: tile({ period_default: null, reading_label: { file_snapshot: true } }),
        reading: MISMATCHED,
        onUpdateReading: vi.fn(),
      })
      await openPopover()
      expect(screen.getByTestId('view-info-reading')).toHaveTextContent(MISMATCHED.text!)
      expect(screen.queryByRole('button', { name: 'Update reading' })).not.toBeInTheDocument()
    })

    it('is absent when the Reading matches the selection', async () => {
      renderTile({ reading: MATCHING, onUpdateReading: vi.fn() })

      await openPopover()

      expect(screen.queryByRole('button', { name: 'Update reading' })).not.toBeInTheDocument()
    })

    it('is absent where no update handler is provided (published viewer, share page)', async () => {
      renderTile({ reading: MISMATCHED })

      await openPopover()

      expect(screen.getByTestId('view-info-mismatch')).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Update reading' })).not.toBeInTheDocument()
    })

    it('shows Updating… while it runs', async () => {
      let finish: () => void = () => undefined
      const onUpdateReading = vi.fn(
        () => new Promise<void>((resolve) => { finish = resolve }),
      )
      renderTile({ reading: MISMATCHED, onUpdateReading })

      await openPopover()
      await userEvent.click(screen.getByRole('button', { name: 'Update reading' }))
      expect(screen.getByRole('button', { name: 'Updating…' })).toBeDisabled()

      finish()
      await waitFor(() =>
        expect(screen.getByRole('button', { name: 'Update reading' })).toBeEnabled(),
      )
    })

    it('shows the failure inside the popover', async () => {
      const onUpdateReading = vi.fn().mockRejectedValue(new Error('Nothing to describe for this selection.'))
      renderTile({ reading: MISMATCHED, onUpdateReading })

      await openPopover()
      await userEvent.click(screen.getByRole('button', { name: 'Update reading' }))

      expect(await screen.findByTestId('view-info-error')).toHaveTextContent(
        'Nothing to describe for this selection.',
      )
      expect(screen.getByTestId('view-info-content')).toContainElement(
        screen.getByTestId('view-info-error'),
      )
    })
  })
})
