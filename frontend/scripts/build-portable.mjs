import { createHash } from 'node:crypto'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import react from '@vitejs/plugin-react'
import tailwindcss from 'tailwindcss'
import { build } from 'vite'

const frontend = fileURLToPath(new URL('../', import.meta.url))
const fonts = path.join(frontend, 'public/fonts')
const dist = path.join(frontend, 'dist')
const result = await build({
  root: frontend,
  configFile: false,
  define: { 'process.env.NODE_ENV': JSON.stringify('production') },
  resolve: { alias: { '@': path.join(frontend, 'src') } },
  plugins: [react()],
  css: {
    postcss: {
      plugins: [
        tailwindcss({
          content: [
            path.join(frontend, 'src/portable/*.tsx'),
            path.join(frontend, 'src/components/ui/{button,select,table}.tsx'),
          ],
        }),
      ],
    },
  },
  build: {
    write: false,
    copyPublicDir: false,
    cssMinify: true,
    lib: {
      entry: path.join(frontend, 'src/portable/main.tsx'),
      name: 'EtchBIPortable',
      formats: ['iife'],
    },
  },
})

const [bundle] = Array.isArray(result) ? result : [result]
const scripts = bundle.output.filter((file) => file.type === 'chunk')
const styles = bundle.output.filter(
  (file) => file.type === 'asset' && file.fileName.endsWith('.css'),
)
if (
  bundle.output.length !== 2 ||
  scripts.length !== 1 ||
  styles.length !== 1 ||
  scripts[0].imports.length ||
  scripts[0].dynamicImports.length
) {
  throw new Error('The Portable Report must build to a single script and stylesheet.')
}

// Public fonts are emitted as root-relative URLs by Vite. Embed the checked-in
// WOFF2 files and retain their license text in the standalone document.
let css = String(styles[0].source)
const fontNames = new Set(
  Array.from(css.matchAll(/\/fonts\/([\w.-]+\.woff2)/g), (match) => match[1]),
)
for (const name of fontNames) {
  const font = await readFile(path.join(fonts, name))
  css = css.replaceAll(`/fonts/${name}`, `data:font/woff2;base64,${font.toString('base64')}`)
}
const urls = Array.from(css.matchAll(/url\(\s*(['"]?)(.*?)\1\s*\)/gi), (match) => match[2])
if (
  fontNames.size === 0 ||
  urls.some((url) => !url.startsWith('data:font/woff2;base64,')) ||
  /<\/style/i.test(css)
) {
  throw new Error('The Portable Report stylesheet must contain only embedded assets.')
}
const licenses = await Promise.all(
  ['OFL-Libre-Franklin.txt', 'OFL-Public-Sans.txt', 'OFL-IBM-Plex-Mono.txt'].map((name) =>
    readFile(path.join(fonts, name), 'utf8'),
  ),
)

const script = scripts[0].code.replace(/<\/script/gi, '<\\/script').replace(/<!--/g, '\\x3c!--')
const hash = createHash('sha256').update(script).digest('base64')
const csp = [
  "default-src 'none'",
  `script-src 'sha256-${hash}'`,
  // Radix uses generated inline styles for the Select menus and scroll lock.
  "style-src 'unsafe-inline'",
  'font-src data:',
  "connect-src 'none'",
  "object-src 'none'",
  "base-uri 'none'",
  "form-action 'none'",
].join('; ')

const html = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Portable EtchBI Report</title>
<style>${css}</style>
</head>
<body class="etchbi">
<div id="root"></div>
<noscript>Enable JavaScript to open a report. The viewer runs locally in your browser.</noscript>
<script>${script}</script>
<!-- Embedded font licenses
${licenses.join('\n\n').replaceAll('-->', '--&gt;')}
-->
</body>
</html>
`

await mkdir(dist, { recursive: true })
await writeFile(path.join(dist, 'etchbi-report.html'), html)
console.log(
  `Built dist/etchbi-report.html (${Buffer.byteLength(html).toLocaleString('en-US')} bytes)`,
)
