import { useState } from 'react'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { Select } from '../select'

const options = [
  { value: '', label: 'None' },
  { value: 'region', label: 'Region' },
  { value: 'operator', label: 'Operator' },
  { value: 'locked', label: 'Unavailable', disabled: true },
  { value: '__etchbi_empty_select_value__', label: 'Real sentinel-like value' },
]
function Example({ disabled = false, required = false }: { disabled?: boolean; required?: boolean }) {
  const [value, setValue] = useState('region')
  return <form aria-label="Settings"><Select aria-label="Group by" name="group" options={options} value={value} onValueChange={setValue} disabled={disabled} required={required} /></form>
}

describe('Select', () => {
  it('supports keyboard selection, skips disabled options and restores trigger focus', async () => {
    const user = userEvent.setup()
    render(<Example />)
    const trigger = screen.getByRole('combobox', { name: 'Group by' })
    trigger.focus()
    await user.keyboard('{ArrowDown}')
    expect(screen.getByRole('listbox')).toBeInTheDocument()
    await user.keyboard('{ArrowDown}{Enter}')
    expect(trigger).toHaveTextContent('Operator')
    expect(trigger).toHaveFocus()
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
    expect(new FormData(screen.getByRole('form') as HTMLFormElement).get('group')).toBe('operator')
  })
  it('keeps None distinct from a real value with the internal sentinel name', async () => {
    const user = userEvent.setup()
    render(<Example />)
    const trigger = screen.getByRole('combobox')
    await user.click(trigger)
    expect(screen.getByRole('option', { name: 'Unavailable' })).toHaveAttribute('data-disabled')
    await user.click(screen.getByRole('option', { name: 'None' }))
    expect(trigger).toHaveTextContent('None')
    expect(new FormData(screen.getByRole('form') as HTMLFormElement).get('group')).toBe('')
    await user.click(trigger)
    await user.click(screen.getByRole('option', { name: 'Real sentinel-like value' }))
    expect(new FormData(screen.getByRole('form') as HTMLFormElement).get('group')).toBe('__etchbi_empty_select_value__')
  })
  it('closes on Escape without changing the selection', async () => {
    const user = userEvent.setup()
    render(<Example />)
    const trigger = screen.getByRole('combobox')
    await user.click(trigger)
    await user.keyboard('{ArrowDown}{Escape}')
    expect(trigger).toHaveTextContent('Region')
    expect(trigger).toHaveFocus()
  })
  it('rejects an empty public value when required and validates after selection', async () => {
    const user = userEvent.setup()
    render(<Example required />)
    const trigger = screen.getByRole('combobox')
    const form = screen.getByRole('form') as HTMLFormElement
    await user.click(trigger)
    await user.click(screen.getByRole('option', { name: 'None' }))
    expect(form.checkValidity()).toBe(false)
    expect(trigger).toHaveAttribute('aria-required', 'true')
    expect(trigger).toHaveFocus()
    await user.click(trigger)
    await user.click(screen.getByRole('option', { name: 'Operator' }))
    expect(form.checkValidity()).toBe(true)
    expect(new FormData(form).get('group')).toBe('operator')
  })
  it('disables selection and excludes disabled fields from submission', () => {
    render(<Example disabled />)
    expect(screen.getByRole('combobox')).toBeDisabled()
    expect(new FormData(screen.getByRole('form') as HTMLFormElement).has('group')).toBe(false)
  })
})
