import { fireEvent, render, screen, waitFor } from '@testing-library/react'

import { listDashboards } from '@/features/dashboards/api'
import { listPins } from '@/features/pins/api'
import { ChatComposerContext } from '@/features/chat/composerContext'
import { ComposerArtifactMenu } from '../ComposerArtifactMenu'

function inChat(node: React.ReactNode, sendAddToReport = vi.fn(), isStreaming = false) {
  return (
    <ChatComposerContext.Provider value={{ sendAddToReport, isStreaming }}>
      {node}
    </ChatComposerContext.Provider>
  )
}

vi.mock('@/features/dashboards/api', () => ({ listDashboards: vi.fn() }))
vi.mock('@/features/pins/api', () => ({
  listPins: vi.fn(),
  pinErrorDetail: vi.fn(() => null),
}))

describe('ComposerArtifactMenu', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(listPins).mockResolvedValue([{
      id: 'pin-1', title: 'Revenue', original_question: 'How much revenue?',
    }] as Awaited<ReturnType<typeof listPins>>)
    vi.mocked(listDashboards).mockResolvedValue([{
      id: 'report-2', title: 'Weekly report',
    }] as Awaited<ReturnType<typeof listDashboards>>)
  })

  it('loads only the active Dataset and sends an add-to-report message for a Kept Answer', async () => {
    const onAddToReport = vi.fn()
    const onOpenReport = vi.fn()

    render(inChat(<ComposerArtifactMenu
      workspaceId="workspace-1" datasetId="dataset-1" reportId="report-1"
      onOpenReport={onOpenReport}
    />, onAddToReport))
    fireEvent.click(screen.getByRole('button', { name: /add a kept answer/i }))
    expect(listPins).toHaveBeenCalledWith('workspace-1', 'dataset-1')
    expect(listDashboards).toHaveBeenCalledWith('workspace-1', 'dataset-1')
    fireEvent.click(await screen.findByRole('button', { name: /Revenue.*Add to this report/i }))
    expect(onAddToReport).toHaveBeenCalledWith(
      'Add \u201cRevenue\u201d to the report',
      { pin_id: 'pin-1' },
    )
    expect(onOpenReport).not.toHaveBeenCalled()
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('does not send while a turn is streaming', async () => {
    const onAddToReport = vi.fn()
    render(inChat(<ComposerArtifactMenu
      workspaceId="workspace-1" datasetId="dataset-1" reportId={null}
      onOpenReport={vi.fn()}
    />, onAddToReport, true))
    fireEvent.click(screen.getByRole('button', { name: /add a kept answer/i }))
    const pick = await screen.findByRole('button', { name: /Revenue/i })
    expect(pick).toBeDisabled()
    fireEvent.click(pick)
    expect(onAddToReport).not.toHaveBeenCalled()
  })

  it('opens a report through its canonical conversation action', async () => {
    const onOpenReport = vi.fn().mockResolvedValue(undefined)
    render(inChat(<ComposerArtifactMenu
      workspaceId="workspace-1" datasetId="dataset-1" reportId={null}
      onOpenReport={onOpenReport}
    />))
    fireEvent.click(screen.getByRole('button', { name: /add a kept answer/i }))
    fireEvent.click(screen.getByRole('button', { name: 'Reports' }))
    fireEvent.click(await screen.findByRole('button', { name: /Weekly report/i }))
    await waitFor(() => expect(onOpenReport).toHaveBeenCalledWith('report-2'))
  })
})
