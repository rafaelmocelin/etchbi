import { readdirSync, readFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import ts from 'typescript'
import { expect, it } from 'vitest'

it('uses the shared Select instead of native select controls in product source', () => {
  const root = resolve(dirname(fileURLToPath(import.meta.url)), '../../..')
  const findings: string[] = []
  function walk(directory: string) {
    for (const entry of readdirSync(directory, { withFileTypes: true })) {
      if (entry.name === '__tests__' || entry.name === 'test') continue
      const path = join(directory, entry.name)
      if (entry.isDirectory()) walk(path)
      else if (entry.name.endsWith('.tsx') && !entry.name.includes('.test.')) {
        const source = ts.createSourceFile(path, readFileSync(path, 'utf8'), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
        function visit(node: ts.Node) {
          if ((ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) && node.tagName.getText(source) === 'select') {
            findings.push(`${path.slice(resolve(root).length + 1)}:${source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1}`)
          }
          ts.forEachChild(node, visit)
        }
        visit(source)
      }
    }
  }
  walk(root)
  expect(findings, 'Use components/ui/select.tsx for product dropdowns').toEqual([])
})
