import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import { ProtectedRoute } from '@/components/ProtectedRoute'
import { CapabilityProvider } from '@/lib/CapabilityContext'

const fetchSpy = vi.fn()

function ChildThatFetches() {
  fetchSpy()
  return <div data-testid="child">child rendered</div>
}

function renderAt(path: string, capabilities: string[] | undefined) {
  return render(
    <CapabilityProvider session={{ capabilities } as never}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route
            path="/datasets/:datasetId/chat"
            element={
              <ProtectedRoute
                capability="chat_dataset"
                fallback="/datasets/:datasetId/dashboards"
                label="Chat"
              >
                <ChildThatFetches />
              </ProtectedRoute>
            }
          />
        </Routes>
      </MemoryRouter>
    </CapabilityProvider>,
  )
}

describe('ProtectedRoute', () => {
  beforeEach(() => {
    fetchSpy.mockClear()
  })

  it('renders the protected children when the capability is granted', () => {
    renderAt('/datasets/ds-1/chat', ['chat_dataset'])
    expect(screen.getByTestId('child')).toBeInTheDocument()
    expect(fetchSpy).toHaveBeenCalledTimes(1)
  })

  it('renders the forbidden state — NOT the children — when the capability is absent', () => {
    renderAt('/datasets/ds-1/chat', ['view_dataset'])
    expect(screen.queryByTestId('child')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Forbidden route')).toBeInTheDocument()
  })

  it('never mounts the child (and so never fires its request) when denied', () => {
    renderAt('/datasets/ds-1/chat', ['view_dataset'])
    // This is the assertion the finding is actually about: a denied route's
    // page component must never mount at all, so its data-fetching effects
    // never run — not "runs and gets discarded."
    expect(fetchSpy).not.toHaveBeenCalled()
  })

  it('interpolates the fallback link with the denied route\'s own params', () => {
    renderAt('/datasets/ds-1/chat', ['view_dataset'])
    const link = screen.getByRole('link')
    expect(link).toHaveAttribute('href', '/datasets/ds-1/dashboards')
  })

  it('a capability of null always renders children (no capability required)', () => {
    render(
      <CapabilityProvider session={{ capabilities: [] } as never}>
        <MemoryRouter initialEntries={['/health']}>
          <Routes>
            <Route
              path="/health"
              element={
                <ProtectedRoute capability={null} fallback="/datasets" label="Health">
                  <ChildThatFetches />
                </ProtectedRoute>
              }
            />
          </Routes>
        </MemoryRouter>
      </CapabilityProvider>,
    )
    expect(screen.getByTestId('child')).toBeInTheDocument()
  })
})
