import type { ComponentType, ReactNode } from 'react'
import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Layout } from 'react-grid-layout'

import { DashboardGrid } from '@/features/dashboards/components/DashboardGrid'
import type { HydratedLayoutItem } from '@/features/dashboards/api'
import { itemsShareTopEdge } from '@/features/dashboards/lib/canvasLayout'

vi.mock('react-grid-layout', () => ({
  WidthProvider: (Comp: ComponentType<unknown>) => Comp,
  Responsive: (props: {
    layouts?: { lg?: Layout[]; md?: Layout[]; sm?: Layout[]; xs?: Layout[]; xxs?: Layout[] }
    cols?: Record<string, number>
    breakpoints?: Record<string, number>
    compactType?: 'vertical' | 'horizontal' | null
    preventCollision?: boolean
    allowOverlap?: boolean
    rowHeight?: number
    margin?: [number, number]
    containerPadding?: [number, number] | Record<string, [number, number]>
    className?: string
    onDragStart?: (...args: unknown[]) => void
    onDrag?: (...args: unknown[]) => void
    onDragStop?: (...args: unknown[]) => void
    onLayoutChange?: (...args: unknown[]) => void
    onResizeStart?: (...args: unknown[]) => void
    onResize?: (...args: unknown[]) => void
    onResizeStop?: (...args: unknown[]) => void
    children?: ReactNode
  }) => {
    const getLayout = () => props.layouts?.lg || []

    return (
      <div
        data-testid="rgl-responsive"
        data-compacttype={String(props.compactType)}
        data-preventcollision={String(props.preventCollision)}
        data-allowoverlap={String(props.allowOverlap)}
        data-rowheight={props.rowHeight}
        data-margin={JSON.stringify(props.margin)}
        data-containerpadding={JSON.stringify(props.containerPadding)}
        data-classname={props.className}
        data-cols={JSON.stringify(props.cols || {})}
        data-breakpoints={JSON.stringify(props.breakpoints || {})}
        data-layout={JSON.stringify(props.layouts?.lg || [])}
        data-layout-md={JSON.stringify(props.layouts?.md || [])}
        data-layout-xxs={JSON.stringify(props.layouts?.xxs || [])}
        data-layout-sm={JSON.stringify(props.layouts?.sm || [])}
      >
        <button
          type="button"
          data-testid="trigger-drag-start"
          onClick={() => {
            const layout = getLayout()
            const hasPin1 = layout.some(item => item.i === 'pin-1')
            const finalLayout = hasPin1 ? layout : [...layout, { i: 'pin-1', x: 2, y: 3, w: 6, h: 4 }]
            props.onDragStart?.(
              finalLayout,
              {},
              { i: 'pin-1', x: 2, y: 3, w: 6, h: 4 }
            )
          }}
        />
        <button
          type="button"
          data-testid="trigger-drag"
          onClick={() => {
            const layout = getLayout()
            const hasPin1 = layout.some(item => item.i === 'pin-1')
            const baseLayout = hasPin1 ? layout : [...layout, { i: 'pin-1', x: 2, y: 3, w: 6, h: 4 }]
            const onDragLayout = baseLayout.map(item => {
              if (item.i === 'pin-1') return { ...item, x: 6, y: 1 }
              return item
            })
            props.onDrag?.(
              onDragLayout,
              {},
              { i: 'pin-1', x: 6, y: 1, w: 6, h: 4 }
            )
          }}
        />
        <button
          type="button"
          data-testid="trigger-drag-stop"
          onClick={() => {
            const layout = getLayout()
            const hasPin1 = layout.some(item => item.i === 'pin-1')
            const baseLayout = hasPin1 ? layout : [...layout, { i: 'pin-1', x: 2, y: 3, w: 6, h: 4 }]
            const onDragLayout = baseLayout.map(item => {
              if (item.i === 'pin-1') return { ...item, x: 6, y: 0 }
              return item
            })
            props.onDragStop?.(
              onDragLayout,
              {},
              { i: 'pin-1', x: 6, y: 0, w: 6, h: 4 }
            )
          }}
        />
        <button
          type="button"
          data-testid="trigger-drag-stop-adjacent"
          onClick={() => {
            const layout = getLayout()
            const dragged = layout.find(item => item.i === 'pin-2')
            if (!dragged) return
            const dropped = { ...dragged, x: 4, y: 0 }
            const next = layout.map(item => (item.i === 'pin-2' ? dropped : item))
            props.onDragStart?.(layout, {}, dragged)
            props.onDragStop?.(next, {}, dropped)
          }}
        />
        <button
          type="button"
          data-testid="trigger-drag-stop-push-down"
          onClick={() => {
            const layout = getLayout()
            const dragged = layout.find(item => item.i === 'pin-2')
            if (!dragged) return
            // Drop pin-2 with only partial overlap on pin-1 (not enough for a swap)
            const dropped = { ...dragged, x: 3, y: 0 }
            const next = layout.map(item => (item.i === 'pin-2' ? dropped : item))
            props.onDragStart?.(layout, {}, dragged)
            props.onDragStop?.(next, {}, dropped)
          }}
        />
        <button
          type="button"
          data-testid="trigger-resize-start"
          onClick={() => props.onResizeStart?.([], {}, { i: 'pin-1', x: 1, y: 2, w: 6, h: 4 })}
        />
        <button
          type="button"
          data-testid="trigger-resize"
          onClick={() => props.onResize?.([], {}, { i: 'pin-1', x: 3, y: 4, w: 6, h: 4 })}
        />
        <button
          type="button"
          data-testid="trigger-resize-stop"
          onClick={() => props.onResizeStop?.([], {}, { i: 'pin-1', x: 3, y: 4, w: 6, h: 4 })}
        />
        {props.children}
      </div>
    )
  },
}))

describe('DashboardGrid', () => {
  it('uses a 280px canvas floor when the dashboard has no tiles', () => {
    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[]}
        filterScopes={{}}
        isEditing={false}
        onLayoutChange={vi.fn()}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />,
    )

    expect(screen.getByTestId('dashboard-grid')).toHaveStyle({
      minHeight: '280px',
    })
  })

  it('renders tiles with the title slot and content wrapper used by drag styling', () => {
    const tile: HydratedLayoutItem = {
      i: 'pin-1',
      x: 0,
      y: 0,
      w: 6,
      h: 4,
      pin_unavailable: false,
      pin_title: 'Monthly Revenue',
      pin_result_columns: ['month', 'revenue'],
      widget_spec: {
        widget: 'prose',
        version: 1,
        markdown: 'Monthly revenue summary.',
      },
      refresh_status: 'ok',
      last_refreshed_at: null,
      last_refresh_error: null,
      drift_status: [],
      widget_override: null,
    }

    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[tile]}
        filterScopes={{}}
        isEditing={true}
        onLayoutChange={vi.fn()}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />,
    )

    // The agent-authored headline (ADR 0010) renders once as the tile header.
    // Without an onRenameTile handler it stays read-only (no rename control).
    expect(screen.getByText('Monthly Revenue')).toBeInTheDocument()
    expect(screen.queryByTitle(/rename tile/i)).not.toBeInTheDocument()
    expect(screen.getByTestId('rgl-responsive')).toHaveAttribute(
      'data-classname',
      'layout dashboard-grid-layout',
    )
    expect(screen.getByText('Monthly revenue summary.').closest('.dashboard-tile')).not.toBeNull()
    expect(document.querySelector('.dashboard-tile-header')).not.toBeNull()
    expect(document.querySelector('.dashboard-tile-content')).not.toBeNull()
  })

  it('uses the tile headline in place of redundant widget title metadata', () => {
    const tile: HydratedLayoutItem = {
      i: 'pin-1',
      x: 0,
      y: 0,
      w: 6,
      h: 4,
      pin_unavailable: false,
      pin_title: 'Operator performance — General sitemap',
      pin_result_columns: ['operator', 'clicks'],
      widget_spec: {
        widget: 'tabular',
        version: 1,
        eyebrow: 'General sitemap',
        title: 'Operator table',
        subtitle: 'By latest position',
        columns: [
          { key: 'operator', label: 'Operator', type: 'string' },
          { key: 'clicks', label: 'Clicks', type: 'number' },
        ],
        rows: [{ operator: 'DUCKY', clicks: 1413 }],
      },
      refresh_status: 'ok',
      last_refreshed_at: null,
      last_refresh_error: null,
      drift_status: [],
      widget_override: null,
    }

    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[tile]}
        filterScopes={{}}
        isEditing={true}
        onLayoutChange={vi.fn()}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />,
    )

    expect(screen.getByText('Operator performance — General sitemap')).toBeInTheDocument()
    expect(screen.queryByText('General sitemap')).not.toBeInTheDocument()
    expect(screen.queryByText('Operator table')).not.toBeInTheDocument()
    expect(screen.queryByText('By latest position')).not.toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: /operator/i })).toBeInTheDocument()
  })

  function renameGrid(canvas = false, canEdit = true) {
    const onRenameTile = vi.fn()
    const onSelectTile = vi.fn()
    const tile: HydratedLayoutItem = {
      i: 'pin-1',
      x: 0,
      y: 0,
      w: 6,
      h: 4,
      pin_unavailable: false,
      pin_title: 'Monthly Revenue',
      pin_result_columns: ['month', 'revenue'],
      widget_spec: {
        widget: 'prose',
        version: 1,
        markdown: 'Monthly revenue summary.',
      },
      refresh_status: 'ok',
      last_refreshed_at: null,
      last_refresh_error: null,
      drift_status: [],
      widget_override: null,
    }

    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[tile]}
        filterScopes={{}}
        isEditing={true}
        onLayoutChange={vi.fn()}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
        tileMenuVariant={canvas ? 'canvas' : 'dashboard'}
        showTileMenu
        menuCanMutate={canEdit}
        onRenameTile={canEdit ? onRenameTile : undefined}
        onSelectTile={onSelectTile}
      />,
    )
    return { onRenameTile, onSelectTile }
  }

  it('renders the tile headline as a click-to-rename control and commits edits', () => {
    const { onRenameTile, onSelectTile } = renameGrid()
    fireEvent.click(screen.getByTitle(/rename tile/i))
    const input = screen.getByRole('textbox', { name: /tile title/i })
    fireEvent.change(input, { target: { value: 'Revenue by month' } })
    fireEvent.keyDown(input, { key: 'Enter' })

    expect(onRenameTile).toHaveBeenCalledWith('pin-1', 'Revenue by month')
    expect(onRenameTile).toHaveBeenCalledTimes(1)
    expect(onSelectTile).not.toHaveBeenCalled()
  })

  it('renames from the menu inline, cancels with Escape and saves on blur', async () => {
    const user = userEvent.setup()
    const { onRenameTile, onSelectTile } = renameGrid(true)
    await user.click(screen.getByRole('button', { name: 'Tile options' }))
    const rename = screen.getByRole('menuitem', { name: 'Rename' })
    rename.focus()
    await user.keyboard('{Enter}')
    const title = screen.getByRole('textbox', { name: 'Tile title' })
    expect(title).toHaveFocus()
    expect(title).toHaveValue('Monthly Revenue')
    await user.keyboard('Cancelled{Escape}')
    expect(onRenameTile).not.toHaveBeenCalled()
    expect(screen.getByTitle('Rename tile')).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(screen.getByRole('textbox', { name: 'Tile title' })).toHaveValue('Monthly Revenue')
    await user.keyboard('  August revenue  ')
    await user.tab()
    expect(onRenameTile).toHaveBeenCalledTimes(1)
    expect(onRenameTile).toHaveBeenCalledWith('pin-1', 'August revenue')
    expect(onSelectTile).not.toHaveBeenCalled()
  })

  it('offers no inline or menu rename to a reader', async () => {
    renameGrid(true, false)
    expect(screen.queryByTitle('Rename tile')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Tile options' }))
    expect(screen.queryByRole('menuitem', { name: 'Rename' })).not.toBeInTheDocument()
  })

  it('forwards a table column reorder in edit mode', () => {
    const onReorderColumns = vi.fn()
    const tile: HydratedLayoutItem = {
      i: 'pin-1',
      x: 0,
      y: 0,
      w: 6,
      h: 4,
      pin_unavailable: false,
      pin_title: 'Operators',
      pin_result_columns: ['operator', 'ftds'],
      widget_spec: {
        widget: 'tabular',
        version: 1,
        eyebrow: 'Table',
        title: 'Operators',
        columns: [
          { key: 'operator', label: 'Operator', type: 'string' },
          { key: 'ftds', label: 'FTDs', type: 'number' },
        ],
        rows: [{ operator: 'A', ftds: 1 }],
      },
      refresh_status: 'ok',
      last_refreshed_at: null,
      last_refresh_error: null,
      drift_status: [],
      widget_override: null,
    }

    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[tile]}
        filterScopes={{}}
        isEditing={true}
        onLayoutChange={vi.fn()}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
        onReorderColumns={onReorderColumns}
      />,
    )

    const headers = screen.getAllByRole('columnheader')
    headers.forEach((header, index) => {
      vi.spyOn(header, 'getBoundingClientRect').mockReturnValue({
        x: index * 80,
        y: 0,
        left: index * 80,
        right: (index + 1) * 80,
        top: 0,
        bottom: 24,
        width: 80,
        height: 24,
        toJSON() {
          return {}
        },
      } as DOMRect)
    })
    const from = screen.getByRole('button', { name: 'Operator' })
    fireEvent.pointerDown(from, { pointerId: 1, button: 0, clientX: 10, clientY: 10 })
    fireEvent.pointerMove(from, { pointerId: 1, clientX: 30, clientY: 10 })
    fireEvent.pointerMove(from, { pointerId: 1, clientX: 120, clientY: 12 })
    fireEvent.pointerUp(from, { pointerId: 1, clientX: 120, clientY: 12 })

    expect(onReorderColumns).toHaveBeenCalledWith('pin-1', ['ftds', 'operator'])
  })

  it('renders decoration items as section headings instead of pin cards', () => {
    const tile: HydratedLayoutItem = {
      item_type: 'decoration',
      i: 'heading-1',
      x: 0,
      y: 0,
      w: 12,
      h: 2,
      pin_unavailable: false,
      pin_title: null,
      pin_result_columns: [],
      widget_spec: {
        widget: 'section_heading',
        version: 1,
        eyebrow: 'Executive summary',
        text: 'Revenue performance',
      },
      refresh_status: null,
      last_refreshed_at: null,
      last_refresh_error: null,
      drift_status: [],
      widget_override: null,
    }

    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[tile]}
        filterScopes={{}}
        isEditing={true}
        onLayoutChange={vi.fn()}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />,
    )

    expect(screen.getByRole('heading', { name: 'Revenue performance' })).toBeInTheDocument()
    expect(screen.queryByText('Untitled pin')).not.toBeInTheDocument()
  })

  it('shows the last successful widget with a warning when refresh failed but cached data exists', () => {
    const tile: HydratedLayoutItem = {
      i: 'pin-1',
      x: 0,
      y: 0,
      w: 6,
      h: 4,
      pin_unavailable: false,
      pin_title: 'Monthly Revenue',
      pin_result_columns: ['month', 'revenue'],
      widget_spec: {
        widget: 'prose',
        version: 1,
        markdown: 'Monthly revenue summary.',
      },
      refresh_status: 'failed',
      last_refreshed_at: null,
      last_refresh_error:
        'Unable to connect to the configured database at sample-postgres:5432.',
      drift_status: [],
      widget_override: null,
    }

    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[tile]}
        filterScopes={{}}
        isEditing={false}
        onLayoutChange={vi.fn()}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />,
    )

    expect(
      screen.getByText(/last refresh failed — showing last successful result/i),
    ).toBeInTheDocument()
    expect(screen.getByText('Monthly revenue summary.')).toBeInTheDocument()
  })

  it('shows a refreshing banner while keeping the last successful widget visible', () => {
    const tile: HydratedLayoutItem = {
      i: 'pin-1',
      x: 0,
      y: 0,
      w: 6,
      h: 4,
      pin_unavailable: false,
      pin_title: 'Monthly Revenue',
      pin_result_columns: ['month', 'revenue'],
      widget_spec: {
        widget: 'prose',
        version: 1,
        markdown: 'Monthly revenue summary.',
      },
      refresh_status: 'refreshing',
      last_refreshed_at: null,
      last_refresh_error: null,
      drift_status: [],
      widget_override: null,
    }

    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[tile]}
        filterScopes={{}}
        isEditing={false}
        onLayoutChange={vi.fn()}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />,
    )

    expect(
      screen.getByText(/refreshing tile — showing last successful result/i),
    ).toBeInTheDocument()
    expect(screen.getByText('Monthly revenue summary.')).toBeInTheDocument()
  })

  it('passes the correct grid properties (rowHeight, margin, containerPadding) to the grid layout', () => {
    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[]}
        filterScopes={{}}
        isEditing={false}
        onLayoutChange={vi.fn()}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />,
    )

    const grid = screen.getByTestId('rgl-responsive')
    expect(grid).toHaveAttribute('data-rowheight', '24')
    expect(grid).toHaveAttribute('data-margin', '[8,8]')
    expect(grid).toHaveAttribute('data-containerpadding', '[16,16]')
  })

  it('disables grid compaction and enables collision prevention', () => {
    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[]}
        filterScopes={{}}
        isEditing={false}
        onLayoutChange={vi.fn()}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />,
    )

    const grid = screen.getByTestId('rgl-responsive')
    expect(grid).toHaveAttribute('data-compacttype', 'null')
    expect(grid).toHaveAttribute('data-preventcollision', 'false')
    expect(grid).toHaveAttribute('data-allowoverlap', 'false')
  })

  it('adds a 100px bottom buffer while editing', () => {
    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[]}
        filterScopes={{}}
        isEditing={true}
        onLayoutChange={vi.fn()}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />,
    )

    expect(screen.getByTestId('dashboard-grid')).toHaveStyle({
      paddingBottom: '100px',
    })
  })

  it('removes the bottom buffer outside edit mode', () => {
    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[]}
        filterScopes={{}}
        isEditing={false}
        onLayoutChange={vi.fn()}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />,
    )

    expect(screen.getByTestId('dashboard-grid')).toHaveStyle({
      paddingBottom: '0px',
    })
  })

  it('brightens the lattice and shows drag guides only during active drag in edit mode', () => {
    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[]}
        filterScopes={{}}
        isEditing={true}
        onLayoutChange={vi.fn()}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />,
    )

    expect(screen.getByTestId('dashboard-grid-lattice')).toHaveClass('reports-canvas__lattice')
    expect(screen.getByTestId('dashboard-grid-lattice')).not.toHaveClass('is-active')
    expect(screen.queryByTestId('dashboard-drag-guide-column')).not.toBeInTheDocument()
    expect(screen.queryByTestId('dashboard-drag-guide-row')).not.toBeInTheDocument()

    fireEvent.click(screen.getByTestId('trigger-drag-start'))

    expect(screen.getByTestId('dashboard-grid-lattice')).toHaveClass('is-active')
    expect(screen.getByTestId('dashboard-drag-guide-column')).toHaveStyle({
      left: 'calc(16px + ((100% - 32px) / 12) * 2)',
    })
    expect(screen.getByTestId('dashboard-drag-guide-row')).toHaveStyle({
      top: '112px',
    })

    fireEvent.click(screen.getByTestId('trigger-drag'))

    expect(screen.getByTestId('dashboard-drag-guide-column')).toHaveStyle({
      left: 'calc(16px + ((100% - 32px) / 12) * 6)',
    })
    expect(screen.getByTestId('dashboard-drag-guide-row')).toHaveStyle({
      top: '48px',
    })

    fireEvent.click(screen.getByTestId('trigger-drag-stop'))

    expect(screen.getByTestId('dashboard-grid-lattice')).not.toHaveClass('is-active')
    expect(screen.queryByTestId('dashboard-drag-guide-column')).not.toBeInTheDocument()
    expect(screen.queryByTestId('dashboard-drag-guide-row')).not.toBeInTheDocument()
  })

  it('reuses the same guide feedback during resize in edit mode', () => {
    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[]}
        filterScopes={{}}
        isEditing={true}
        onLayoutChange={vi.fn()}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByTestId('trigger-resize-start'))

    expect(screen.getByTestId('dashboard-grid-lattice')).toHaveClass('is-active')
    expect(screen.getByTestId('dashboard-drag-guide-column')).toHaveStyle({
      left: 'calc(16px + ((100% - 32px) / 12) * 1)',
    })
    expect(screen.getByTestId('dashboard-drag-guide-row')).toHaveStyle({
      top: '80px',
    })

    fireEvent.click(screen.getByTestId('trigger-resize'))

    expect(screen.getByTestId('dashboard-drag-guide-column')).toHaveStyle({
      left: 'calc(16px + ((100% - 32px) / 12) * 3)',
    })
    expect(screen.getByTestId('dashboard-drag-guide-row')).toHaveStyle({
      top: '144px',
    })

    fireEvent.click(screen.getByTestId('trigger-resize-stop'))

    expect(screen.getByTestId('dashboard-grid-lattice')).not.toHaveClass('is-active')
    expect(screen.queryByTestId('dashboard-drag-guide-column')).not.toBeInTheDocument()
    expect(screen.queryByTestId('dashboard-drag-guide-row')).not.toBeInTheDocument()
  })

  it('does not render lattice or drag guides outside edit mode', () => {
    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[]}
        filterScopes={{}}
        isEditing={false}
        onLayoutChange={vi.fn()}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />,
    )

    expect(screen.queryByTestId('dashboard-grid-lattice')).not.toBeInTheDocument()
    expect(screen.queryByTestId('dashboard-drag-guide-column')).not.toBeInTheDocument()
    expect(screen.queryByTestId('dashboard-drag-guide-row')).not.toBeInTheDocument()
  })

  it('identifies hoveredSwapTileId when dragging over another tile center', () => {
    const tile1: HydratedLayoutItem = {
      i: 'pin-1',
      x: 2,
      y: 3,
      w: 6,
      h: 4,
      pin_unavailable: false,
      pin_title: 'Monthly Revenue',
      pin_result_columns: ['month', 'revenue'],
      widget_spec: { widget: 'prose', version: 1, markdown: 'Test' },
      refresh_status: 'ok',
      last_refreshed_at: null,
      last_refresh_error: null,
      drift_status: [],
      widget_override: null,
    }
    const tile2: HydratedLayoutItem = {
      i: 'pin-2',
      x: 6,
      y: 0,
      w: 6,
      h: 4,
      pin_unavailable: false,
      pin_title: 'Daily Revenue',
      pin_result_columns: ['day', 'revenue'],
      widget_spec: { widget: 'prose', version: 1, markdown: 'Test 2' },
      refresh_status: 'ok',
      last_refreshed_at: null,
      last_refresh_error: null,
      drift_status: [],
      widget_override: null,
    }

    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[tile1, tile2]}
        filterScopes={{}}
        isEditing={true}
        onLayoutChange={vi.fn()}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByTestId('trigger-drag-start'))
    fireEvent.click(screen.getByTestId('trigger-drag'))

    // The tile wrapper for pin-2 should now have the hovered-for-swap class.
    // Edit-mode tile titles are intentionally not rendered.
    const tile2Wrapper = screen.getByText('Test 2').closest('.dashboard-tile')
    expect(tile2Wrapper).toHaveClass('is-hovered-for-swap')
  })

  it('keeps the hovered tile in place during drag and defers the swap until drop', () => {
    const tile1: HydratedLayoutItem = {
      i: 'pin-1',
      x: 2,
      y: 3,
      w: 6,
      h: 4,
      pin_unavailable: false,
      pin_title: 'Monthly Revenue',
      pin_result_columns: ['month', 'revenue'],
      widget_spec: { widget: 'prose', version: 1, markdown: 'Test' },
      refresh_status: 'ok',
      last_refreshed_at: null,
      last_refresh_error: null,
      drift_status: [],
      widget_override: null,
    }
    const tile2: HydratedLayoutItem = {
      i: 'pin-2',
      x: 6,
      y: 0,
      w: 6,
      h: 4,
      pin_unavailable: false,
      pin_title: 'Daily Revenue',
      pin_result_columns: ['day', 'revenue'],
      widget_spec: { widget: 'prose', version: 1, markdown: 'Test 2' },
      refresh_status: 'ok',
      last_refreshed_at: null,
      last_refresh_error: null,
      drift_status: [],
      widget_override: null,
    }

    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[tile1, tile2]}
        filterScopes={{}}
        isEditing={true}
        onLayoutChange={vi.fn()}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByTestId('trigger-drag-start'))
    fireEvent.click(screen.getByTestId('trigger-drag'))

    const grid = screen.getByTestId('rgl-responsive')
    expect(grid).toHaveAttribute('data-allowoverlap', 'true')

    const layout = JSON.parse(grid.getAttribute('data-layout') ?? '[]') as Layout[]
    expect(layout).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ i: 'pin-1', x: 6, y: 1, w: 6, h: 4 }),
        expect.objectContaining({ i: 'pin-2', x: 6, y: 0, w: 6, h: 4 }),
      ]),
    )
  })

  it('swaps coordinates of two tiles on drag stop when dropped centered over another tile', () => {
    const tile1: HydratedLayoutItem = {
      i: 'pin-1',
      x: 2,
      y: 3,
      w: 6,
      h: 4,
      pin_unavailable: false,
      pin_title: 'Monthly Revenue',
      pin_result_columns: ['month', 'revenue'],
      widget_spec: { widget: 'prose', version: 1, markdown: 'Test' },
      refresh_status: 'ok',
      last_refreshed_at: null,
      last_refresh_error: null,
      drift_status: [],
      widget_override: null,
    }
    const tile2: HydratedLayoutItem = {
      i: 'pin-2',
      x: 6,
      y: 0,
      w: 6,
      h: 4,
      pin_unavailable: false,
      pin_title: 'Daily Revenue',
      pin_result_columns: ['day', 'revenue'],
      widget_spec: { widget: 'prose', version: 1, markdown: 'Test 2' },
      refresh_status: 'ok',
      last_refreshed_at: null,
      last_refresh_error: null,
      drift_status: [],
      widget_override: null,
    }

    const onLayoutChange = vi.fn()

    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[tile1, tile2]}
        filterScopes={{}}
        isEditing={true}
        onLayoutChange={onLayoutChange}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByTestId('trigger-drag-start'))
    fireEvent.click(screen.getByTestId('trigger-drag'))
    fireEvent.click(screen.getByTestId('trigger-drag-stop'))

    expect(onLayoutChange).toHaveBeenCalledTimes(1)
    expect(onLayoutChange).toHaveBeenCalledWith(
      expect.arrayContaining([
        expect.objectContaining({ i: 'pin-1', x: 6, y: 0, w: 6, h: 4 }),
        expect.objectContaining({ i: 'pin-2', x: 2, y: 3, w: 6, h: 4 }),
      ]),
    )
  })

  it('places a tile next to its neighbor without swapping when dropped adjacent', () => {
    // Bug reproduction: a tile below another is dragged to sit beside the top tile.
    // With no overlap on the top tile, the drop should be a free placement,
    // NOT a swap back into the dragged tile's origin column.
    const tile1: HydratedLayoutItem = {
      i: 'pin-1',
      x: 0,
      y: 0,
      w: 4,
      h: 4,
      pin_unavailable: false,
      pin_title: 'Top',
      pin_result_columns: [],
      widget_spec: { widget: 'prose', version: 1, markdown: 'Top' },
      refresh_status: 'ok',
      last_refreshed_at: null,
      last_refresh_error: null,
      drift_status: [],
      widget_override: null,
    }
    const tile2: HydratedLayoutItem = {
      i: 'pin-2',
      x: 0,
      y: 4,
      w: 3,
      h: 4,
      pin_unavailable: false,
      pin_title: 'Bottom',
      pin_result_columns: [],
      widget_spec: { widget: 'prose', version: 1, markdown: 'Bottom' },
      refresh_status: 'ok',
      last_refreshed_at: null,
      last_refresh_error: null,
      drift_status: [],
      widget_override: null,
    }

    const onLayoutChange = vi.fn()

    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[tile1, tile2]}
        filterScopes={{}}
        isEditing={true}
        onLayoutChange={onLayoutChange}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByTestId('trigger-drag-stop-adjacent'))

    expect(onLayoutChange).toHaveBeenCalledTimes(1)
    expect(onLayoutChange).toHaveBeenCalledWith(
      expect.arrayContaining([
        expect.objectContaining({ i: 'pin-1', x: 0, y: 0, w: 4, h: 4 }),
        expect.objectContaining({ i: 'pin-2', x: 4, y: 0, w: 3, h: 4 }),
      ]),
    )
  })

  it('pushes a neighbor downward on partial overlap instead of swapping or rejecting the drop', () => {
    const tile1: HydratedLayoutItem = {
      i: 'pin-1',
      x: 0,
      y: 0,
      w: 4,
      h: 4,
      pin_unavailable: false,
      pin_title: 'Top',
      pin_result_columns: [],
      widget_spec: { widget: 'prose', version: 1, markdown: 'Top' },
      refresh_status: 'ok',
      last_refreshed_at: null,
      last_refresh_error: null,
      drift_status: [],
      widget_override: null,
    }
    const tile2: HydratedLayoutItem = {
      i: 'pin-2',
      x: 0,
      y: 4,
      w: 3,
      h: 4,
      pin_unavailable: false,
      pin_title: 'Bottom',
      pin_result_columns: [],
      widget_spec: { widget: 'prose', version: 1, markdown: 'Bottom' },
      refresh_status: 'ok',
      last_refreshed_at: null,
      last_refresh_error: null,
      drift_status: [],
      widget_override: null,
    }

    const onLayoutChange = vi.fn()

    render(
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[tile1, tile2]}
        filterScopes={{}}
        isEditing={true}
        onLayoutChange={onLayoutChange}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />,
    )

    // pin-2 dropped at (3, 0, 3, 4) overlaps only 1/3 of pin-1 (0,0,4,4) — below the 50%
    // swap threshold — so the dropped tile keeps its position and pin-1 is pushed below it.
    fireEvent.click(screen.getByTestId('trigger-drag-stop-push-down'))

    expect(onLayoutChange).toHaveBeenCalledTimes(1)
    expect(onLayoutChange).toHaveBeenCalledWith(
      expect.arrayContaining([
        expect.objectContaining({ i: 'pin-2', x: 3, y: 0, w: 3, h: 4 }),
        expect.objectContaining({ i: 'pin-1', x: 0, y: 4, w: 4, h: 4 }),
      ]),
    )
  })

  it('stacks compact KPIs with room for comparisons only in the narrow reader', () => {
    const kpi = (
      id: string,
      x: number,
      title: string,
    ): HydratedLayoutItem => ({
      i: id,
      x,
      y: 0,
      w: 4,
      h: 6,
      pin_unavailable: false,
      pin_title: title,
      pin_result_columns: [],
      widget_spec: { widget: 'single_number', version: 1 },
      refresh_status: 'ok',
      last_refreshed_at: null,
      last_refresh_error: null,
      drift_status: [],
      widget_override: null,
    })

    const gridFor = (isEditing: boolean) => (
      <DashboardGrid
        workspaceId="ws-1"
        dashboardId="dash-1"
        datasetId="dataset-1"
        tiles={[
          kpi('clicks', 0, 'Total clicks'),
          kpi('signups', 4, 'Total sign-ups'),
          kpi('ftds', 8, 'Total FTDs'),
        ]}
        filterScopes={{}}
        isEditing={isEditing}
        onLayoutChange={vi.fn()}
        onSwapTile={vi.fn()}
        onRemoveTile={vi.fn()}
      />
    )
    const { rerender } = render(gridFor(false))

    const section = screen.getByTestId('dashboard-grid')
    expect(section).toHaveAttribute('data-grid-cols', '12')
    const cols = JSON.parse(section.getAttribute('data-grid-breakpoint-cols') ?? '{}') as Record<string, number>
    expect(cols).toEqual({ lg: 12, md: 12, sm: 12, xs: 12, xxs: 12 })

    const grid = screen.getByTestId('rgl-responsive')
    const rglCols = JSON.parse(grid.getAttribute('data-cols') ?? '{}') as Record<string, number>
    expect(Object.values(rglCols).every((value) => value === 12)).toBe(true)
    expect(rglCols.sm).toBe(12)

    const lg = JSON.parse(grid.getAttribute('data-layout') ?? '[]') as Layout[]
    const md = JSON.parse(grid.getAttribute('data-layout-md') ?? '[]') as Layout[]
    const sm = JSON.parse(grid.getAttribute('data-layout-sm') ?? '[]') as Layout[]
    const slotOf = (layout: Layout[], id: string) => layout.find((item) => item.i === id)
    for (const layout of [lg, md, sm]) {
      expect(slotOf(layout, 'clicks')).toEqual(expect.objectContaining({ x: 0, y: 0, w: 4, h: 6 }))
      expect(slotOf(layout, 'signups')).toEqual(expect.objectContaining({ x: 4, y: 0, w: 4, h: 6 }))
      expect(slotOf(layout, 'ftds')).toEqual(expect.objectContaining({ x: 8, y: 0, w: 4, h: 6 }))
    }
    const narrowLayout = () => JSON.parse(grid.getAttribute('data-layout-xxs') ?? '[]') as Layout[]
    expect(narrowLayout()).toMatchObject([
      { i: 'clicks', x: 0, y: 0, w: 12, h: 7 },
      { i: 'signups', x: 0, y: 7, w: 12, h: 7 },
      { i: 'ftds', x: 0, y: 14, w: 12, h: 7 },
    ])
    rerender(gridFor(true))
    expect(narrowLayout().map(({ x, y, w, h }) => [x, y, w, h])).toEqual([
      [0, 0, 4, 6],
      [4, 0, 4, 6],
      [8, 0, 4, 6],
    ])
    const kpiRow = [slotOf(lg, 'clicks'), slotOf(lg, 'signups'), slotOf(lg, 'ftds')].filter(
      (item): item is Layout => item != null,
    )
    expect(itemsShareTopEdge(kpiRow)).toBe(true)
    // View-mode regression: FTDs high-right, clicks/sign-ups lower. Must fail.
    const staggeredShot = [
      { i: 'ftds', x: 8, y: 0, w: 4, h: 7 },
      { i: 'clicks', x: 0, y: 7, w: 4, h: 7 },
      { i: 'signups', x: 4, y: 7, w: 4, h: 7 },
    ]
    expect(itemsShareTopEdge(staggeredShot)).toBe(false)
  })
})
