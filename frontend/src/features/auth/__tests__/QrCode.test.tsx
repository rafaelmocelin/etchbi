import { render } from '@testing-library/react'

import { QrCode } from '@/features/auth/QrCode'

const URI = 'otpauth://totp/EtchBI:member%40example.test?secret=JBSWY3DPEHPK3PXP&issuer=EtchBI'

describe('QrCode', () => {
  it('draws the code locally as inline SVG with no image, link or request', () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    const { container, getByRole } = render(<QrCode value={URI} label="QR code for your app" />)

    const svg = getByRole('img', { name: 'QR code for your app' })
    expect(svg.tagName.toLowerCase()).toBe('svg')
    // Larger than the smallest symbol, so the URI really was encoded.
    const [, , width] = svg.getAttribute('viewBox')!.split(' ').map(Number)
    expect(width).toBeGreaterThan(29)
    expect(container.querySelector('path')?.getAttribute('d')?.length).toBeGreaterThan(100)
    expect(container.querySelector('image, img, a, foreignObject, use')).toBeNull()
    expect(container.innerHTML).not.toMatch(/JBSWY3DP|otpauth|data:|http/)
    expect(fetchSpy).not.toHaveBeenCalled()
    fetchSpy.mockRestore()
  })

  it('is deterministic for the same text and differs for another', () => {
    const path = (value: string) =>
      render(<QrCode value={value} label="qr" />).container.querySelector('path')!.getAttribute('d')
    expect(path(URI)).toBe(path(URI))
    expect(path(URI)).not.toBe(path(URI.replace('JBSW', 'JBSX')))
  })

  it('renders nothing when the text is too long to encode', () => {
    const { container } = render(<QrCode value={'x'.repeat(5000)} label="qr" />)
    expect(container).toBeEmptyDOMElement()
  })
})
