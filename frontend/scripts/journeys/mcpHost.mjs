// This sandbox is a test host, separate from any subscription chat.
// Only the self-contained UI and the tool result cross into the browser.
export async function mountReport(
  page,
  { html, first, theme, links = true, error = false, refuseInit = false },
) {
  await page.setContent(
    `<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1">
     <style>body{margin:0}iframe{display:block;border:0;width:100%}</style>
     <iframe sandbox="allow-scripts" title="Report"></iframe>`,
  )
  await page.evaluate(
    ({ html, theme, links, error, refuseInit, first }) => {
      const frame = document.querySelector('iframe')
      window.messages = []
      // Only this offline srcdoc sandbox receives the synthetic test messages.
      // Without allow-same-origin the frame has an opaque origin, so it has no
      // addressable target origin. Keep the frame sandboxed.
      // nosemgrep: javascript.browser.security.wildcard-postmessage-configuration.wildcard-postmessage-configuration
      window.send = (msg) => frame.contentWindow.postMessage({ jsonrpc: '2.0', ...msg }, '*')
      window.notify = (name, params) => window.send({ method: 'ui/notifications/' + name, params })
      window.addEventListener('message', (event) => {
        if (event.source !== frame.contentWindow || event.origin !== 'null') return
        const { data } = event
        if (data?.jsonrpc !== '2.0') return
        window.messages.push(data)
        switch (data.method) {
          case 'ui/initialize':
            if (refuseInit) {
              window.send({ id: data.id, error: { code: -32601, message: 'Unsupported' } })
              break
            }
            window.send({
              id: data.id,
              result: {
                protocolVersion: data.params.protocolVersion,
                hostInfo: { name: 'Local test', version: '1.0' },
                hostCapabilities: links ? { openLinks: {} } : {},
                hostContext: theme ? { theme } : {},
              },
            })
            break
          case 'ui/notifications/initialized':
            window.notify('tool-result', first)
            break
          case 'ui/notifications/size-changed':
            frame.height = String(data.params.height)
            break
          case 'ui/open-link':
            window.send({ id: data.id, result: { isError: error } })
        }
      })
      frame.srcdoc = html
    },
    { html, theme, links, error, refuseInit, first },
  )
}
