import * as React from 'react'
import * as RadixSelect from '@radix-ui/react-select'
import { Check, ChevronDown, ChevronUp } from 'lucide-react'
import { cn } from '@/lib/utils'

export interface SelectOption {
  value: string
  label: string
  disabled?: boolean
}

type SelectProps = Omit<RadixSelect.SelectTriggerProps, 'value' | 'onChange' | 'children'> & {
  options: readonly SelectOption[]
  value: string
  onValueChange: (value: string) => void
  size?: 'default' | 'compact'
  placeholder?: string
  name?: string
  required?: boolean
}

export const Select = React.forwardRef<HTMLButtonElement, SelectProps>(function Select(
  { options, value, onValueChange, size = 'default', placeholder, className, name, required, disabled, ...props },
  ref,
) {
  const triggerRef = React.useRef<HTMLButtonElement | null>(null)
  const [validationAttempted, setValidationAttempted] = React.useState(false)
  // Radix reserves the empty string for its placeholder. Keep None as a real
  // option without reserving any value from the caller's domain.
  let emptyValue = '__etchbi_empty_select_value__'
  while (options.some((option) => option.value === emptyValue)) emptyValue += '_'
  const hasEmptyOption = options.some((option) => option.value === '')
  const selectedValue = value === '' && hasEmptyOption ? emptyValue : value

  return (
    <RadixSelect.Root
      value={selectedValue}
      onValueChange={(next) => {
        // Radix emits '' when the options change under a selected value. With
        // no empty option a user can never pick '', so ignore it.
        if (next === '' && !hasEmptyOption) return
        onValueChange(next === emptyValue ? '' : next)
      }}
      disabled={disabled}
    >
      {/* Validate and submit the public value, never Radix's None sentinel.
          A hidden input is barred from constraint validation, so required
          controls use a visually hidden text input and focus the visible trigger. */}
      {name || required ? (
        <input
          type={required ? 'text' : 'hidden'}
          className="sr-only"
          aria-hidden="true"
          tabIndex={-1}
          name={name}
          value={value}
          required={required}
          disabled={disabled}
          onChange={(event) => onValueChange(event.target.value)}
          onInvalid={(event) => {
            event.preventDefault()
            setValidationAttempted(true)
            triggerRef.current?.focus()
          }}
        />
      ) : null}
      <RadixSelect.Trigger
        ref={(node) => {
          triggerRef.current = node
          if (typeof ref === 'function') ref(node)
          else if (ref) ref.current = node
        }}
        aria-required={required || undefined}
        aria-invalid={validationAttempted && required && value === '' ? true : undefined}
        className={cn('etchbi-select', `etchbi-select--${size}`, className)}
        {...props}
      >
        <RadixSelect.Value placeholder={placeholder} />
        <RadixSelect.Icon asChild><ChevronDown aria-hidden="true" /></RadixSelect.Icon>
      </RadixSelect.Trigger>
      <RadixSelect.Portal>
        <RadixSelect.Content className="etchbi-select__content" position="popper" sideOffset={4} align="start">
          <RadixSelect.ScrollUpButton className="etchbi-select__scroll"><ChevronUp aria-hidden="true" /></RadixSelect.ScrollUpButton>
          <RadixSelect.Viewport className="etchbi-select__viewport">
            {options.map((option) => (
              <RadixSelect.Item
                key={option.value}
                value={option.value === '' ? emptyValue : option.value}
                disabled={option.disabled}
                className="etchbi-select__item"
              >
                <RadixSelect.ItemText>{option.label}</RadixSelect.ItemText>
                <RadixSelect.ItemIndicator className="etchbi-select__indicator"><Check aria-hidden="true" /></RadixSelect.ItemIndicator>
              </RadixSelect.Item>
            ))}
          </RadixSelect.Viewport>
          <RadixSelect.ScrollDownButton className="etchbi-select__scroll"><ChevronDown aria-hidden="true" /></RadixSelect.ScrollDownButton>
        </RadixSelect.Content>
      </RadixSelect.Portal>
    </RadixSelect.Root>
  )
})
