/** The shared ink-bar mark and wordmark used in app chrome and auth screens. */
export function EtchBILogo({ compact = false }: { compact?: boolean }) {
  return (
    <span className="etchbi-logo" role="img" aria-label="EtchBI logo">
      <span aria-hidden="true" className="etchbi-logo__mark" />
      {!compact && <span aria-hidden="true" className="etchbi-logo__wordmark">EtchBI</span>}
    </span>
  )
}
