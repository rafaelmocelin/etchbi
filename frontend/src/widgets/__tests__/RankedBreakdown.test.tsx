import { render, screen } from '@testing-library/react'

import { RankedBreakdownWidgetSpecSchema, type RankedBreakdownWidgetSpec } from '@/lib/widgetSpecs'
import { RankedBreakdown } from '@/widgets/RankedBreakdown'
import { barRowHeight } from '@/widgets/barLayout'

function createSpec(itemCount: number): RankedBreakdownWidgetSpec {
  return {
    widget: 'ranked_breakdown',
    version: 1,
    eyebrow: 'Breakdown',
    title: 'Top regions',
    x_label: 'Revenue',
    items: Array.from({ length: itemCount }, (_, index) => ({
      label: `Region ${index + 1}`,
      value: itemCount - index,
    })),
  }
}

describe('RankedBreakdown', () => {
  it('keeps source rates as precise as a table without changing authored bars', () => {
    const spec = RankedBreakdownWidgetSpecSchema.parse({
      ...createSpec(4),
      source_values: true,
      value_format: 'percent',
      items: [
        { label: 'Cedar', value: 12 / 222 },
        { label: 'River', value: 10 / 292 },
        { label: 'Hill', value: 3 / 136 },
        { label: 'Outlet', value: 1 / 32 },
      ],
    })
    const { rerender } = render(<RankedBreakdown spec={spec} />)
    const values = () => screen.getAllByTestId('ranked-breakdown-value').map((v) => v.textContent)
    expect(values()).toEqual(['5.41%', '3.42%', '2.21%', '3.13%'])
    rerender(<RankedBreakdown spec={{ ...spec, source_values: undefined }} />)
    expect(values()).toEqual(['5.4%', '3.4%', '2.2%', '3.1%'])
  })

  it('distinguishes a missing source measure from zero without painting a bar for it', () => {
    const spec = RankedBreakdownWidgetSpecSchema.parse({
      ...createSpec(2),
      source_values: true,
      items: [{ label: 'North', value: null }, { label: 'South', value: 0 }],
    })
    const { container } = render(<RankedBreakdown spec={spec} />)
    const values = screen.getAllByTestId('ranked-breakdown-value')
    expect(values.map((v) => v.textContent)).toEqual(['Missing', '0'])
    expect(container.querySelectorAll('.widget-bar-track')).toHaveLength(1)
  })

  it('renders every item in a scrollable bar list instead of clipping overflow', () => {
    render(<RankedBreakdown spec={createSpec(12)} />)

    const scrollRegion = screen.getByTestId('ranked-breakdown-scroll-region')
    expect(scrollRegion).toHaveStyle({
      overflowX: 'hidden',
      overflowY: 'auto',
    })

    // The class lets a report tile scroll the rows itself (dashboards.css).
    expect(scrollRegion).toHaveClass('widget-bars-rows')

    expect(screen.getAllByTestId('ranked-breakdown-label')).toHaveLength(12)
    expect(screen.getByText('Region 12')).toBeInTheDocument()
    expect(screen.queryByText(/Showing \d+ of \d+/)).not.toBeInTheDocument()
    expect(screen.queryByText('Revenue')).not.toBeInTheDocument()
  })

  it('renders all six frozen region bars', () => {
    render(
      <RankedBreakdown
        spec={{
          widget: 'ranked_breakdown',
          version: 1,
          eyebrow: 'Region',
          title: 'FTDs by region',
          x_label: 'FTDs',
          items: [
            { label: 'Nordics', value: 3312 },
            { label: 'DACH', value: 2200 },
            { label: 'LATAM', value: 1489 },
            { label: 'UKI', value: 1007 },
            { label: 'Iberia', value: 398 },
            { label: 'Benelux', value: 382 },
          ],
        }}
      />,
    )

    expect(screen.getAllByTestId('ranked-breakdown-label')).toHaveLength(6)
    expect(screen.getByText('Benelux')).toBeInTheDocument()
    expect(screen.getByText('Nordics')).toBeInTheDocument()
  })

  it('does not render the old total footer', () => {
    render(<RankedBreakdown spec={{ ...createSpec(3), total: '$42K' }} />)

    expect(screen.queryByText(/Total:/)).not.toBeInTheDocument()
    expect(screen.queryByText('$42K')).not.toBeInTheDocument()
  })

  it('keeps dates in the order the query returned them and shows them as dates', () => {
    render(
      <RankedBreakdown
        spec={{
          widget: 'ranked_breakdown',
          version: 1,
          eyebrow: 'Breakdown',
          title: 'Revenue by week',
          x_label: 'Revenue',
          items: [
            { label: '2026-07-27', value: 278420.53 },
            { label: '2026-08-03', value: 1133229.19 },
            { label: '2026-08-10', value: 1095536.32 },
          ],
        }}
      />,
    )

    expect(
      screen.getAllByTestId('ranked-breakdown-label').map((label) => label.textContent),
    ).toEqual(['Jul 27', 'Aug 3', 'Aug 10'])
  })

  it('keeps named groups in the order the query returned them', () => {
    render(<RankedBreakdown spec={{ ...createSpec(3), items: [
      { label: 'Low', value: 1 },
      { label: 'High', value: 3 },
      { label: 'Mid', value: 2 },
    ] }} />)

    expect(
      screen.getAllByTestId('ranked-breakdown-label').map((label) => label.textContent),
    ).toEqual(['Low', 'High', 'Mid'])
  })

  describe('number-first bars', () => {
    const bars = (over: Partial<RankedBreakdownWidgetSpec>): RankedBreakdownWidgetSpec => ({
      widget: 'ranked_breakdown',
      version: 1,
      eyebrow: 'Ranking',
      title: 'Top sites by revenue',
      x_label: 'Revenue',
      items: [],
      ...over,
    })
    const values = () =>
      screen.getAllByTestId('ranked-breakdown-value').map((node) => node.textContent)
    const widths = () =>
      screen.getAllByTestId('ranked-breakdown-bar').map((node) => node.style.width)

    it('shows the compact value and its detail beside every bar', () => {
      render(
        <RankedBreakdown
          spec={bars({
            label_key: 'site',
            value_key: 'revenue',
            value_format: 'currency',
            detail_key: 'change',
            detail_format: 'percent',
            items: [
              { label: 'emberwheel.com', value: 658660, detail: 0.229 },
              { label: 'orchidplay.net', value: 583650, detail: 0.249 },
            ],
          })}
        />,
      )

      expect(values()).toEqual(['$659K · 22.9%', '$584K · 24.9%'])
    })

    it('draws a text detail literally beside its own rate, including punctuation and leading zeros', () => {
      const note = '001 signups · <b>0</b> FTDs'
      render(
        <RankedBreakdown spec={bars({
          label_key: 'squad', value_key: 's2d', value_format: 'percent', detail_key: 'counts',
          items: [
            { label: 'A', value: 0, detail_text: note },
            { label: 'B', value: 0.5 },
          ],
        })} />,
      )
      const detail = screen.getByTestId('ranked-breakdown-detail')
      expect(detail.textContent).toBe(note)
      expect(detail.childElementCount).toBe(0)
    })

    it('marks a signed detail column on its positives', () => {
      render(
        <RankedBreakdown
          spec={bars({
            label_key: 'site',
            value_key: 'revenue',
            value_format: 'number',
            detail_key: 'change',
            detail_format: 'number',
            items: [
              { label: 'a', value: 30, detail: 333 },
              { label: 'b', value: 20, detail: -12 },
            ],
          })}
        />,
      )

      expect(values()).toEqual(['30 · +333', '20 · -12'])
    })

    it('signs an all-positive change column when the spec says the detail is a change', () => {
      render(
        <RankedBreakdown
          spec={bars({
            label_key: 'site',
            value_key: 'revenue',
            value_format: 'currency',
            detail_key: 'change',
            detail_format: 'percent',
            detail_signed: true,
            items: [
              { label: 'emberwheel.com', value: 658660, detail: 0.229 },
              { label: 'orchidplay.net', value: 583650, detail: 0.249 },
            ],
          })}
        />,
      )

      expect(values()).toEqual(['$659K · +22.9%', '$584K · +24.9%'])
    })

    it('leaves a flagged-off detail unsigned even beside a negative', () => {
      render(
        <RankedBreakdown
          spec={bars({
            label_key: 'site',
            value_key: 'revenue',
            value_format: 'number',
            detail_key: 'count',
            detail_format: 'number',
            detail_signed: false,
            items: [
              { label: 'a', value: 30, detail: 333 },
              { label: 'b', value: 20, detail: -12 },
            ],
          })}
        />,
      )

      expect(values()).toEqual(['30 · 333', '20 · -12'])
    })

    it('draws the previous period as a thinner bar under each bar, with its value and a legend', () => {
      render(
        <RankedBreakdown
          spec={bars({
            label_key: 'site',
            value_key: 'revenue',
            value_format: 'currency',
            comparison: { name: 'July', baseline_key: 'july' },
            items: [
              { label: 'a', value: 100, baseline: 50 },
              { label: 'b', value: 60, baseline: 80 },
            ],
          })}
        />,
      )

      const legend = screen.getByTestId('ranked-breakdown-comparison-legend')
      expect(legend).toHaveTextContent('Revenue')
      expect(legend).toHaveTextContent('July')
      expect(legend).not.toHaveTextContent('vs')
      expect(screen.queryByTestId('ranked-breakdown-marker')).not.toBeInTheDocument()
      // the current bars are untouched; the previous period is a bar of its own
      expect(screen.getAllByTestId('ranked-breakdown-bar')).toHaveLength(2)
      const previous = screen.getAllByTestId('ranked-breakdown-comparison-bar')
      expect(previous).toHaveLength(2)
      expect(previous.map((bar) => bar.style.width)).toEqual(['50%', '80%'])
      expect(previous[0].style.background).toBe('var(--series-comparison)')
      expect(
        screen.getAllByTestId('ranked-breakdown-comparison-value').map((n) => n.textContent),
      ).toEqual(['$50', '$80'])
      expect(screen.getByTitle('July: $50')).toBeInTheDocument()
      expect(screen.getByTitle('July: $80')).toBeInTheDocument()
    })

    it('draws no comparison bar on a row without a baseline', () => {
      render(
        <RankedBreakdown
          spec={bars({
            comparison: { name: 'July', baseline_key: 'july' },
            items: [
              { label: 'a', value: 100, baseline: 50 },
              { label: 'b', value: 60 },
            ],
          })}
        />,
      )

      expect(screen.getAllByTestId('ranked-breakdown-comparison-bar')).toHaveLength(1)
    })

    it('never lets a compared row shrink below its content, so a short tile scrolls instead of overlapping', () => {
      render(
        <RankedBreakdown
          spec={bars({
            label_key: 'site',
            value_key: 'revenue',
            value_format: 'currency',
            comparison: { name: 'previous period', baseline_key: 'prev' },
            items: [
              { label: 'a', value: 100, baseline: 50 },
              { label: 'b', value: 60, baseline: 80 },
            ],
          })}
        />,
      )

      const row = screen.getAllByTestId('ranked-breakdown-label')[0].parentElement?.parentElement
      expect(row?.style.flexShrink).toBe('0')
      expect(row?.style.minHeight).toBe(`${barRowHeight({ tracks: 1, grouped: false, compared: true })}px`)
      expect(screen.getByTestId('ranked-breakdown-comparison-legend')).toHaveTextContent('Previous period')
    })

    it('keeps the tick and a vs legend in a diverging chart', () => {
      render(
        <RankedBreakdown
          spec={bars({
            value_format: 'points',
            comparison: { name: 'July', baseline_key: 'july' },
            items: [
              { label: 'a', value: -0.08, baseline: -0.02 },
              { label: 'b', value: 0.03, baseline: 0.01 },
            ],
          })}
        />,
      )

      expect(screen.getByTestId('ranked-breakdown-comparison-legend')).toHaveTextContent('vs July')
      expect(screen.getAllByTestId('ranked-breakdown-marker')).toHaveLength(2)
      expect(screen.queryByTestId('ranked-breakdown-comparison-bar')).not.toBeInTheDocument()
    })

    it('colours a signed change positive up, negative down and neutral at zero', () => {
      render(
        <RankedBreakdown
          spec={bars({
            value_format: 'currency',
            detail_format: 'percent',
            detail_signed: true,
            items: [
              { label: 'a', value: 100, detail: 0.2 },
              { label: 'b', value: 90, detail: -0.1 },
              { label: 'c', value: 80, detail: 0 },
            ],
          })}
        />,
      )

      const details = screen.getAllByTestId('ranked-breakdown-detail')
      expect(details.map((d) => d.getAttribute('data-tone'))).toEqual([
        'positive',
        'negative',
        'neutral',
      ])
      expect(details[0].style.color).toBe('var(--positive)')
      expect(details[1].style.color).toBe('var(--negative)')
      expect(values()).toEqual(['$100 · +20.0%', '$90 · -10.0%', '$80 · 0.0%'])
    })

    it('does not colour a detail that is a count', () => {
      render(
        <RankedBreakdown
          spec={bars({
            value_format: 'percent',
            detail_format: 'number',
            items: [{ label: 'a', value: 0.5, detail: 4989 }],
          })}
        />,
      )

      expect(screen.getByTestId('ranked-breakdown-detail')).not.toHaveAttribute('data-tone')
    })

    it('keeps the decimal on percents so a column lines up', () => {
      render(
        <RankedBreakdown
          spec={bars({
            value_format: 'percent',
            items: [
              { label: 'a', value: 0.68 },
              { label: 'b', value: 0.692 },
            ],
          })}
        />,
      )

      expect(values()).toEqual(['68.0%', '69.2%'])
    })

    it('draws no legend and no comparison bar without a comparison', () => {
      render(<RankedBreakdown spec={createSpec(2)} />)

      expect(screen.queryByTestId('ranked-breakdown-comparison-legend')).not.toBeInTheDocument()
      expect(screen.queryByTestId('ranked-breakdown-comparison-bar')).not.toBeInTheDocument()
    })

    it('draws signed values left and right of a zero line, a rate gap in points', () => {
      render(
        <RankedBreakdown
          spec={bars({
            value_format: 'points',
            items: [
              { label: 'Goldline', value: -0.08 },
              { label: 'Oakstake', value: 0.03 },
            ],
          })}
        />,
      )

      expect(values()).toEqual(['-8.0 pts', '+3.0 pts'])
      expect(screen.getAllByTestId('ranked-breakdown-zero-line')).toHaveLength(2)
      const [negative, positive] = screen.getAllByTestId('ranked-breakdown-bar')
      expect(negative).toHaveAttribute('data-direction', 'negative')
      expect(positive).toHaveAttribute('data-direction', 'positive')
      expect(parseFloat(negative.style.left)).toBe(0)
      expect(parseFloat(positive.style.left)).toBeCloseTo((0.08 / 0.11) * 100)
    })

    it('reads a signed relative change as a percent, never as points', () => {
      render(
        <RankedBreakdown
          spec={bars({
            value_format: 'percent',
            items: [
              { label: 'Sessions', value: 0.214 },
              { label: 'Signups', value: -0.415 },
            ],
          })}
        />,
      )

      expect(values()).toEqual(['+21.4%', '-41.5%'])
    })

    it('draws a share against 100%, not against the largest share', () => {
      render(
        <RankedBreakdown
          spec={bars({
            value_format: 'percent',
            detail_key: 'n',
            detail_format: 'number',
            label_key: 'source',
            value_key: 'share',
            items: [
              { label: 'Tracker', value: 0.392, detail: 4989 },
              { label: 'Import', value: 0.246, detail: 3237 },
            ],
          })}
        />,
      )

      expect(values()).toEqual(['39.2% · 4,989', '24.6% · 3,237'])
      expect(widths().map((width) => parseFloat(width))).toEqual([39.2, 24.6])
    })

    it('never draws a small value shorter than a visible sliver, and a zero as nothing', () => {
      render(
        <RankedBreakdown
          spec={bars({
            items: [
              { label: 'Big', value: 100000 },
              { label: 'Tiny', value: 1 },
              { label: 'Zero', value: 0 },
            ],
          })}
        />,
      )

      const drawn = screen.getAllByTestId('ranked-breakdown-bar')
      expect(drawn).toHaveLength(2)
      expect(drawn[1].style.minWidth).toBe('2px')
    })

    it('scales a comparison bar beyond every value inside the track', () => {
      render(
        <RankedBreakdown
          spec={bars({
            label_key: 'site',
            value_key: 'revenue',
            comparison: { name: 'July', baseline_key: 'july' },
            items: [{ label: 'a', value: 10, baseline: 40 }],
          })}
        />,
      )

      expect(screen.getByTestId('ranked-breakdown-bar').style.width).toBe('25%')
      expect(screen.getByTestId('ranked-breakdown-comparison-bar').style.width).toBe('100%')
    })

    it('puts the full label in a title so a clipped one can still be read', () => {
      render(
        <RankedBreakdown
          spec={bars({
            items: [{ label: 'A very long operator name that will not fit', value: 5 }],
          })}
        />,
      )

      expect(screen.getByTestId('ranked-breakdown-label')).toHaveAttribute(
        'title',
        'A very long operator name that will not fit',
      )
    })

    it('keeps multi-series bars in the spec order too', () => {
      render(
        <RankedBreakdown
          spec={bars({
            items: [
              { label: 'small', series: [{ name: 'A', value: 1 }, { name: 'B', value: 2 }] },
              { label: 'big', series: [{ name: 'A', value: 9 }, { name: 'B', value: 8 }] },
            ],
          })}
        />,
      )

      expect(
        screen.getAllByTestId('ranked-breakdown-label').map((label) => label.textContent),
      ).toEqual(['small', 'big'])
    })

    it('still mutes the bars a highlight does not name', () => {
      render(
        <RankedBreakdown
          spec={bars({
            highlight_label: 'b',
            items: [
              { label: 'a', value: 5 },
              { label: 'b', value: 9 },
            ],
          })}
        />,
      )

      const [muted, highlighted] = screen.getAllByTestId('ranked-breakdown-bar')
      expect(muted.style.background).toBe('var(--series-comparison)')
      expect(highlighted.style.background).toBe('var(--series-1)')
    })
  })
})
