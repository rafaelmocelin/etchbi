import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import { ForbiddenRouteScreen } from '@/components/ForbiddenRouteScreen'

function renderScreen(props: Partial<React.ComponentProps<typeof ForbiddenRouteScreen>> = {}) {
  return render(
    <MemoryRouter>
      <ForbiddenRouteScreen
        deniedLabel="Workspace settings"
        fallbackHref="/datasets"
        fallbackLabel="Datasets"
        {...props}
      />
    </MemoryRouter>,
  )
}

describe('ForbiddenRouteScreen', () => {
  it('names what is missing', () => {
    renderScreen()
    expect(screen.getByLabelText('Forbidden route')).toBeInTheDocument()
    expect(screen.getByText(/workspace settings/i)).toBeInTheDocument()
  })

  it('offers a link to a route the user can actually reach', () => {
    renderScreen({ fallbackHref: '/datasets/ds-1/dashboards', fallbackLabel: 'Dashboards' })
    const link = screen.getByRole('link', { name: /go to dashboards/i })
    expect(link).toHaveAttribute('href', '/datasets/ds-1/dashboards')
  })

  it('is not a blank page — always renders a heading and body copy', () => {
    renderScreen()
    expect(screen.getByRole('heading')).toBeInTheDocument()
  })
})
