import { App } from '@modelcontextprotocol/ext-apps'
import { createRoot } from 'react-dom/client'
import { ReportCard } from './ReportCard'
import { readReport } from './report'
import './report.css'

const root = createRoot(document.getElementById('root')!)
const app = new App({ name: 'EtchBI Report', version: '1.0.0' }, {}, { autoResize: false })
const scheme = window.matchMedia('(prefers-color-scheme: dark)')
const unavailable = 'This report is unavailable. Check your access in EtchBI.'
const disconnected = 'Open the Report link in the conversation to view it in EtchBI.'
let revision = 0
let closed = false
let stopSizing: (() => void) | undefined

function theme() {
  document.documentElement.dataset.theme =
    app.getHostContext()?.theme ?? (scheme.matches ? 'dark' : 'light')
}

function message(text: string) {
  if (!closed)
    root.render(
      <main>
        <p role="status">{text}</p>
      </main>,
    )
}

async function openLink(url: string) {
  try {
    return !(await app.openLink({ url }, { timeout: 10_000 })).isError
  } catch {
    return false
  }
}

// Connect once, outside the render lifecycle. Hosts can send the result
// immediately after ui/notifications/initialized, with or without tool-input.
const waiting = () => message('Waiting for the published report…')
app.ontoolinputpartial = waiting
app.ontoolinput = waiting
app.ontoolcancelled = () => message('Report request cancelled.')
app.ontoolresult = ({ isError, structuredContent }) => {
  if (closed) return
  const report = isError ? null : readReport(structuredContent)
  if (!report) return message(unavailable)
  root.render(
    <ReportCard
      key={++revision}
      report={report}
      openLink={app.getHostCapabilities()?.openLinks ? openLink : undefined}
    />,
  )
}
app.onhostcontextchanged = theme
app.onerror = () => message(unavailable)
app.onclose = () => message(disconnected)
app.onteardown = () => {
  closed = true
  stopSizing?.()
  scheme.removeEventListener('change', theme)
  root.unmount()
  return {}
}

theme()
if (window.parent === window) {
  message(disconnected)
} else {
  waiting()
  scheme.addEventListener('change', theme)
  app.connect(undefined, { timeout: 10_000 }).then(
    () => {
      theme()
      // Keep the SDK's cleanup handle so unmounting cannot resize the host to zero.
      if (!closed && typeof ResizeObserver !== 'undefined')
        stopSizing = app.setupSizeChangedNotifications()
    },
    () => message(disconnected),
  )
}
