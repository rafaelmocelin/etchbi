import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { TileMenu } from '@/features/dashboards/components/TileMenu'

describe('TileMenu — trace provenance', () => {
  beforeEach(() => {
    vi.resetAllMocks()
  })

  it('offers the trace of the build behind this tile', async () => {
    const onViewTrace = vi.fn()
    const onClose = vi.fn()
    render(
      <TileMenu
        workspaceId="ws-1"
        dashboardId="dash-1"
        tileId="pin-1"
        datasetId="ds-1"
        currentWidget="single_number"
        refreshPaused={false}
        onSwap={vi.fn()}
        onClose={onClose}
        onRemove={vi.fn()}
        onViewTrace={onViewTrace}
      />,
    )

    await userEvent.click(screen.getByRole('menuitem', { name: 'View trace' }))

    expect(onViewTrace).toHaveBeenCalled()
    expect(onClose).toHaveBeenCalled()
  })

  it('offers no trace for a tile that has no turn to trace', () => {
    // A pin from before build turns were recorded, and a quick tile, carry no
    // originating turn. An absent control is honest; one that opens somebody
    // else's trace is not.
    render(
      <TileMenu
        workspaceId="ws-1"
        dashboardId="dash-1"
        tileId="pin-1"
        datasetId="ds-1"
        currentWidget="single_number"
        refreshPaused={false}
        onSwap={vi.fn()}
        onClose={vi.fn()}
        onRemove={vi.fn()}
      />,
    )

    expect(
      screen.queryByRole('menuitem', { name: 'View trace' }),
    ).not.toBeInTheDocument()
  })
})

describe('TileMenu — conversation canvas', () => {
  it('offers Ask EtchBI, Why this answer, Refresh, Rename, Swap, and Remove', () => {
    render(
      <TileMenu
        workspaceId="ws-1"
        dashboardId="dash-1"
        tileId="pin-1"
        datasetId="ds-1"
        currentWidget="single_number"
        refreshPaused={false}
        variant="canvas"
        onSwap={vi.fn()}
        onClose={vi.fn()}
        onRemove={vi.fn()}
        onAskAboutTile={vi.fn()}
        onWhyThisAnswer={vi.fn()}
        onRefresh={vi.fn()}
        onRename={vi.fn()}
      />,
    )

    expect(screen.getByRole('menuitem', { name: 'Ask EtchBI about this' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Why this answer' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Refresh' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Rename' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Swap widget' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Remove' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Edit with AI' })).not.toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Open in chat' })).not.toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Regenerate via chat' })).not.toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Create related tile ▸' })).not.toBeInTheDocument()
  })

  it('hides mutating items for a non-editor', () => {
    render(
      <TileMenu
        workspaceId="ws-1"
        dashboardId="dash-1"
        tileId="pin-1"
        datasetId="ds-1"
        currentWidget="single_number"
        refreshPaused={false}
        variant="canvas"
        canMutate={false}
        onSwap={vi.fn()}
        onClose={vi.fn()}
        onRemove={vi.fn()}
        onAskAboutTile={vi.fn()}
        onWhyThisAnswer={vi.fn()}
        onRefresh={vi.fn()}
      />,
    )

    expect(screen.getByRole('menuitem', { name: 'Ask EtchBI about this' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Rename' })).not.toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Remove' })).not.toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Swap widget' })).not.toBeInTheDocument()
  })
})
