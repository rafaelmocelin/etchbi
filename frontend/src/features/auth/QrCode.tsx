import { useMemo } from 'react'
import qrcode from 'qrcode-generator'

const QUIET_ZONE = 4

/** Dark squares as one SVG path, or null when the text cannot be encoded. */
function qrPath(value: string): { path: string; size: number } | null {
  try {
    const qr = qrcode(0, 'M')
    qr.addData(value, 'Byte')
    qr.make()
    const count = qr.getModuleCount()
    let path = ''
    for (let row = 0; row < count; row += 1) {
      for (let column = 0; column < count; column += 1) {
        if (qr.isDark(row, column)) path += `M${column + QUIET_ZONE} ${row + QUIET_ZONE}h1v1h-1z`
      }
    }
    return { path, size: count + QUIET_ZONE * 2 }
  } catch {
    return null
  }
}

/**
 * A QR code drawn on this device. The text is encoded in the browser by a bundled
 * library and rendered as inline SVG: no image service, no network request, no
 * data URL. Renders nothing when the text cannot be encoded, and the manual key
 * remains the way in.
 */
export function QrCode({ value, label }: { value: string; label: string }) {
  const code = useMemo(() => qrPath(value), [value])
  if (!code) return null
  return (
    <svg
      className="qr-code"
      viewBox={`0 0 ${code.size} ${code.size}`}
      role="img"
      aria-label={label}
      shapeRendering="crispEdges"
    >
      <rect className="qr-code__field" width={code.size} height={code.size} />
      <path className="qr-code__modules" d={code.path} />
    </svg>
  )
}
