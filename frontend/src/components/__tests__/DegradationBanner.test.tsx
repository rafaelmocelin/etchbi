import { render, screen } from '@testing-library/react'

import { DegradationBanner } from '@/components/DegradationBanner'

describe('DegradationBanner', () => {
  it('renders a status banner with the degradation reason', () => {
    render(
      <DegradationBanner reason="Failure rate is 33% across 6 recent attempts." />,
    )

    expect(screen.getByRole('status')).toHaveTextContent(
      'Failure rate is 33% across 6 recent attempts.',
    )
    expect(screen.getByText('Degraded')).toBeInTheDocument()
  })

  it('falls back to a default message when reason is null', () => {
    render(<DegradationBanner reason={null} />)

    expect(screen.getByRole('status')).toHaveTextContent(
      'The system is degraded. Please retry shortly.',
    )
  })
})
