import { Download } from 'lucide-react'

/** Public static download. No workspace grants or file upload are needed. */
export function OfflineViewerLink({ className }: { className?: string }) {
  return (
    <a className={className} download="etchbi-report.html" href="/etchbi-report.html">
      <Download aria-hidden /> Download offline viewer
    </a>
  )
}
