import { createHash } from 'node:crypto'
import { mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import react from '@vitejs/plugin-react'
import tailwindcss from 'tailwindcss'
import { build } from 'vite'

const root = path.resolve(import.meta.dirname, '..')
const dist = path.join(root, 'dist')
const [bundle] = await build({
  root,
  configFile: false,
  envDir: false,
  define: { 'process.env.NODE_ENV': JSON.stringify('production') },
  resolve: { alias: { '@': path.join(root, 'src') } },
  plugins: [react()],
  css: {
    postcss: {
      plugins: [
        // Hosts may forbid even data: fonts. Use the editorial tokens' local stacks.
        { postcssPlugin: 'local-fonts-only', AtRule: { 'font-face': (rule) => rule.remove() } },
        tailwindcss({
          content: [
            path.join(root, 'src/mcp/*.tsx'),
            path.join(root, 'src/components/ui/{button,table,tabs}.tsx'),
          ],
        }),
      ],
    },
  },
  build: {
    write: false,
    copyPublicDir: false,
    cssMinify: true,
    lib: { entry: path.join(root, 'src/mcp/main.tsx'), name: 'EtchBIReport', formats: ['iife'] },
    // The SDK's postMessage transport otherwise logs entire tool results.
    rolldownOptions: { output: { minify: { compress: { dropConsole: true } } } },
  },
})

const js = bundle.output.find((file) => file.type === 'chunk')
const sheet = bundle.output.find((file) => file.type === 'asset' && file.fileName.endsWith('.css'))
if (bundle.output.length !== 2 || !js || !sheet || js.imports.length || js.dynamicImports.length)
  throw new Error('The MCP Report must contain only one inline script and one stylesheet.')
const css = String(sheet.source)
if (/url\(|@import|<\/style/i.test(css)) throw new Error('Unexpected MCP Report stylesheet asset.')

const script = js.code.replace(/<\/script/gi, '<\\/script').replace(/<!--/g, '\\x3c!--')
const hash = createHash('sha256').update(script).digest('base64')
const csp = [
  "default-src 'none'",
  `script-src 'sha256-${hash}'`,
  "style-src 'unsafe-inline'",
  "connect-src 'none'",
  "base-uri 'none'",
  "form-action 'none'",
].join('; ')
const html = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>EtchBI Report</title>
<style>${css}</style>
</head>
<body class="etchbi">
<div id="root"></div>
<noscript>Open the Report link in the conversation to view it in EtchBI.</noscript>
<script>${script}</script>
</body>
</html>
`

await mkdir(dist, { recursive: true })
await writeFile(path.join(dist, 'etchbi-mcp.html'), html)
console.log(`Built dist/etchbi-mcp.html (${Buffer.byteLength(html).toLocaleString('en-US')} bytes)`)
