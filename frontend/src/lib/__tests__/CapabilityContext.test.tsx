import { render, renderHook, screen } from '@testing-library/react'

import { CapabilityProvider } from '@/lib/CapabilityContext'
import { useCapabilities } from '@/lib/useCapabilities'

function Probe() {
  const { hasCapability, hasAnyCapability } = useCapabilities()
  return (
    <div>
      <span data-testid="chat">{String(hasCapability('chat_dataset'))}</span>
      <span data-testid="manage-workspace">{String(hasCapability('manage_workspace'))}</span>
      <span data-testid="any-dashboard-or-chat">
        {String(hasAnyCapability(['dashboard_view', 'chat_dataset']))}
      </span>
    </div>
  )
}

describe('CapabilityProvider / useCapabilities', () => {
  it('exposes hasCapability/hasAnyCapability derived from the session capabilities array', () => {
    render(
      <CapabilityProvider session={{ capabilities: ['chat_dataset', 'dashboard_view'] } as never}>
        <Probe />
      </CapabilityProvider>,
    )

    expect(screen.getByTestId('chat')).toHaveTextContent('true')
    expect(screen.getByTestId('manage-workspace')).toHaveTextContent('false')
    expect(screen.getByTestId('any-dashboard-or-chat')).toHaveTextContent('true')
  })

  it('grants everything for the bootstrap-auth escape hatch (session null)', () => {
    render(
      <CapabilityProvider session={null}>
        <Probe />
      </CapabilityProvider>,
    )

    expect(screen.getByTestId('chat')).toHaveTextContent('true')
    expect(screen.getByTestId('manage-workspace')).toHaveTextContent('true')
  })

  it('fails closed for a real session missing the capabilities field entirely', () => {
    render(
      <CapabilityProvider session={{} as never}>
        <Probe />
      </CapabilityProvider>,
    )

    expect(screen.getByTestId('chat')).toHaveTextContent('false')
    expect(screen.getByTestId('manage-workspace')).toHaveTextContent('false')
  })

  it('recomputes when the session capabilities change across a re-render (rehydration / role change)', () => {
    const { rerender } = render(
      <CapabilityProvider session={{ capabilities: [] } as never}>
        <Probe />
      </CapabilityProvider>,
    )
    expect(screen.getByTestId('manage-workspace')).toHaveTextContent('false')

    rerender(
      <CapabilityProvider session={{ capabilities: ['manage_workspace'] } as never}>
        <Probe />
      </CapabilityProvider>,
    )
    expect(screen.getByTestId('manage-workspace')).toHaveTextContent('true')
  })

  it('throws a clear error when used outside a provider (a missing Provider is a wiring bug, not a silent grant-all)', () => {
    const { result } = renderHook(() => {
      try {
        return { ok: true, value: useCapabilities() }
      } catch (error) {
        return { ok: false, error }
      }
    })
    expect(result.current.ok).toBe(false)
  })
})
