import { render, screen } from '@testing-library/react'

import { DashboardDragGuides } from '@/features/dashboards/components/DashboardDragGuides'

describe('DashboardDragGuides', () => {
  it('renders row and column soft-rule guides at the active grid anchor while active', () => {
    render(<DashboardDragGuides activeX={3} activeY={4} isActive={true} />)

    expect(screen.getByTestId('dashboard-drag-guide-column')).toHaveStyle({
      left: 'calc(16px + ((100% - 32px) / 12) * 3)',
      top: '16px',
      bottom: '16px',
      width: '1px',
    })
    expect(screen.getByTestId('dashboard-drag-guide-column')).toHaveClass('reports-canvas__drag-guide')
    expect(screen.getByTestId('dashboard-drag-guide-row')).toHaveStyle({
      top: '144px',
      left: '16px',
      right: '16px',
      height: '1px',
    })
    expect(screen.getByTestId('dashboard-drag-guide-row')).toHaveClass('reports-canvas__drag-guide')
  })

  it('renders nothing while inactive', () => {
    render(<DashboardDragGuides activeX={1} activeY={2} isActive={false} />)

    expect(screen.queryByTestId('dashboard-drag-guide-column')).not.toBeInTheDocument()
    expect(screen.queryByTestId('dashboard-drag-guide-row')).not.toBeInTheDocument()
  })
})
