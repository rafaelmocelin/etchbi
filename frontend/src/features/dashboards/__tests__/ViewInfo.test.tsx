import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { ViewInfo } from '@/features/dashboards/components/ViewInfo'
import { viewInfoContent } from '@/features/dashboards/lib/viewInfo'

describe('ViewInfo', () => {
  it('explains the scope of a one-view refresh before offering a rewrite', async () => {
    const content = viewInfoContent({
      reading: {
        text: 'Last month.', label: null, mismatched: true, resultStatus: 'changed', viewRefresh: true,
      },
      caption: null,
    })
    render(<ViewInfo title="Clicks" content={content} onUpdateReading={vi.fn()} />)
    await userEvent.click(screen.getByRole('button', { name: /About Clicks/ }))
    const panel = screen.getByRole('dialog')
    expect(panel).toHaveTextContent('This refresh applies to this view only. The draft keeps its saved figures.')
    expect(panel.textContent!.indexOf('This refresh')).toBeLessThan(panel.textContent!.indexOf('Update reading'))
  })

  it('keeps a long list collapsed until requested so the warning remains in view', async () => {
    const rows = Array.from({ length: 7 }, (_, i) => ({ label: 'Group ' + i, value: String(20000 - i) }))
    const content = viewInfoContent({
      reading: { text: 'A prior result.', label: null, mismatched: true, resultStatus: 'changed' },
      caption: null,
    })
    render(<ViewInfo title="Teams" content={content} figures={rows} />)
    await userEvent.click(screen.getByRole('button', { name: /About Teams/ }))
    expect(screen.getByText('This reading describes different figures.')).toBeVisible()
    const toggle = screen.getByText('Figures shown (7)')
    expect(toggle.closest('details')).not.toHaveAttribute('open')
    await userEvent.click(toggle)
    expect(toggle.closest('details')).toHaveAttribute('open')
    expect(screen.getByText('19994')).toBeVisible()
  })

  it.each([
    ['changed', 'reading describes different figures', 'This reading describes different figures.'],
    ['unverified', 'reading predates the refresh', 'The figures may have changed.'],
  ] as const)('explains a %s result before the original prose', async (resultStatus, name, notice) => {
    const update = vi.fn().mockResolvedValue(undefined)
    const reading = { resultStatus, text: '84,698 clicks.', label: 'Written for August', mismatched: true }
    const content = viewInfoContent({ reading, caption: null })
    const { rerender } = render(<ViewInfo title="Clicks" content={content} />)
    const trigger = screen.getByRole('button', { name: 'About Clicks — ' + name })
    trigger.focus()
    await userEvent.keyboard('{Enter}')
    const panel = await screen.findByRole('dialog')
    expect(panel).toHaveTextContent(notice)
    expect(panel).not.toHaveTextContent('different selection')
    expect(panel.textContent!.indexOf(notice)).toBeLessThan(panel.textContent!.indexOf(reading.text))
    expect(screen.queryByRole('button', { name: 'Update reading' })).toBeNull()
    rerender(<ViewInfo title="Clicks" content={content} onUpdateReading={update} />)
    expect(update).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Update reading' }))
    expect(update).toHaveBeenCalledTimes(1)
  })

  it('renders nothing when there is nothing to explain', () => {
    const { container } = render(
      <ViewInfo title="Sign-ups" content={viewInfoContent({ reading: null, caption: null })} />,
    )

    expect(container).toBeEmptyDOMElement()
  })

  it('names the dialog after the view and lists the sections in order', async () => {
    render(
      <ViewInfo
        title="Sign-ups"
        content={viewInfoContent({
          reading: {
            text: 'Sign-ups rose.',
            label: 'Written for Aug 2026',
            mismatched: false,
            rows: 'Rows: all rows',
          },
          caption: 'Shown as a table.',
        })}
      />,
    )

    await userEvent.click(screen.getByRole('button', { name: 'About Sign-ups' }))

    const dialog = await screen.findByRole('dialog', { name: 'About Sign-ups' })
    expect(dialog.textContent).toBe(
      'Sign-ups rose.Shown as a table.Written for Aug 2026Rows: all rows',
    )
  })

  it('closes when the person clicks the trigger again', async () => {
    render(
      <ViewInfo
        title="Sign-ups"
        content={viewInfoContent({ reading: { text: 'Up.', label: null, mismatched: false }, caption: null })}
      />,
    )
    const trigger = screen.getByRole('button', { name: 'About Sign-ups' })

    await userEvent.click(trigger)
    await screen.findByRole('dialog')
    await userEvent.click(trigger)

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})
