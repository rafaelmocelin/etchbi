import { render, screen } from '@testing-library/react'

import { WidgetRenderer } from '@/widgets/WidgetRenderer'

beforeAll(() => {
  class ResizeObserverMock {
    observe() {}
    unobserve() {}
    disconnect() {}
  }

  Object.defineProperty(window, 'ResizeObserver', {
    configurable: true,
    writable: true,
    value: ResizeObserverMock,
  })

  Object.defineProperty(SVGElement.prototype, 'getBBox', {
    configurable: true,
    value: () => ({
      x: 0,
      y: 0,
      width: 0,
      height: 0,
    }),
  })
})

describe('widget authored comparison rendering', () => {
  it('renders the authored baseline of a time trend with a vs label', () => {
    render(
      <WidgetRenderer
        spec={{
          widget: 'time_trend',
          version: 1,
          eyebrow: 'Trend',
          title: 'Revenue by week',
          x_label: 'Week',
          y_label: 'Revenue',
          series: {
            name: 'Revenue',
            points: [
              { x: '2026-05-01', y: 120 },
              { x: '2026-05-08', y: 135 },
            ],
          },
          comparison: {
            name: 'Previous period',
            points: [
              { x: '2026-04-17', y: 102 },
              { x: '2026-04-24', y: 111 },
            ],
          },
        }}
      />,
    )

    // Comparison label is shown in the legend above the chart
    expect(screen.getByText('vs Previous period')).toBeInTheDocument()
  })

  it('renders the authored delta pill of a single number', () => {
    render(
      <WidgetRenderer
        spec={{
          widget: 'single_number',
          version: 1,
          eyebrow: 'Metric',
          label: 'Revenue',
          value: '$2.41M',
          comparison: {
            direction: 'down',
            delta: '-8.2%',
            label: 'vs. previous year',
          },
        }}
      />,
    )

    expect(screen.getByText('-8.2%')).toHaveClass('figures')
    expect(screen.getByText('vs. previous year')).toBeInTheDocument()
    expect(screen.getByText('$2.41M')).toHaveClass('figures')
  })
})
