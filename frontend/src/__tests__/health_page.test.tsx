import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, it, expect } from 'vitest'

import { HealthPage } from '@/features/health/HealthPage'

const EDITORIAL_ROLES = [
  '--paper', '--raised', '--highlight', '--ink', '--ink-soft', '--muted',
  '--rule', '--positive', '--negative', '--warning', '--focus',
] as const

describe('HealthPage', () => {
  it('renders with aria-label', () => {
    render(
      <MemoryRouter>
        <HealthPage />
      </MemoryRouter>,
    )
    expect(screen.getByLabelText('Health page')).toBeInTheDocument()
  })

  it.each(EDITORIAL_ROLES)('renders swatch for %s', (alias) => {
    render(
      <MemoryRouter>
        <HealthPage />
      </MemoryRouter>,
    )
    expect(screen.getAllByTestId(`swatch-${alias}`).length).toBeGreaterThan(0)
  })

  it('renders shadcn primitives', () => {
    render(
      <MemoryRouter>
        <HealthPage />
      </MemoryRouter>,
    )
    expect(screen.getAllByRole('button').length).toBeGreaterThan(0)
    expect(screen.getByTestId('token-card')).toBeInTheDocument()
  })

  it('renders Libre Franklin weight sample', () => {
    render(
      <MemoryRouter>
        <HealthPage />
      </MemoryRouter>,
    )
    expect(screen.getByText(/libre franklin/i)).toBeInTheDocument()
  })
})
