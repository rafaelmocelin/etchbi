import { readdirSync, readFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../src/', import.meta.url))
const forbidden = /\b(?:Anthropic|Claude|Bedrock|Fireworks|Cloudflare|Opper|OpenAI|ChatGPT)\b/i
// Keep the former name out of the public export, including this script.
const formerName = /ora[q]l/i
const extensions = new Set(['.ts', '.tsx', '.css'])
const findings = []

// ADR 0027 names the available providers in the admin picker. The dialog and
// API client only need the wire value for the native provider.
const settings = join('features', 'workspace-settings')
function hasBrand(file, line) {
  if (file === join(settings, 'modelProviderForm.ts')) {
    line = line.replace(/\b(?:Anthropic|Bedrock|Claude|Opper|OpenAI)\b/gi, '')
  } else if (file === join(settings, 'ModelProviderDialog.tsx')) {
    line = line.replace(/\bkind === 'bedrock'/g, '')
  } else if (
    file === join(settings, 'api.ts') &&
    line.includes('ModelProviderKindSchema = z.enum(')
  ) {
    line = line.replaceAll("'bedrock'", '')
  } else if (file === join('features', 'auth', 'assistantSetup.ts')) {
    // M6-A13a names the clients people connect and links to their setup guides.
    line = line
      .replace(/\b(?:Claude|ChatGPT)\b/gi, '')
      .replace(/https:\/\/(?:help|developers)\.openai\.com\//g, '')
  }
  return forbidden.test(line)
}

function scan(directory) {
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const path = join(directory, entry.name)
    if (entry.isDirectory()) {
      if (entry.name !== '__tests__') scan(path)
      continue
    }
    if (![...extensions].some((extension) => entry.name.endsWith(extension))) continue
    const file = relative(root, path)
    const lines = readFileSync(path, 'utf8').split('\n')
    lines.forEach((line, index) => {
      if (formerName.test(line) || hasBrand(file, line)) findings.push(`${file}:${index + 1}`)
    })
  }
}

scan(root)
if (findings.length > 0) {
  process.stderr.write(`Unexpected branding in active product source:\n${findings.join('\n')}\n`)
  process.exitCode = 1
} else {
  process.stdout.write('No unexpected branding in active product source.\n')
}
