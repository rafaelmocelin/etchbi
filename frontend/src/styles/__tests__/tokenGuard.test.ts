import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import { NAMED_COLORS, findViolations, formatViolation, type Category, type SourceKind } from './tokenGuard'

/**
 * Tests for the guard itself. Every negative fixture must produce a violation of ITS category
 * (not merely "some violation"); positive controls must produce none.
 */
type Fixture = [name: string, source: string]

function categories(source: string, kind: SourceKind = 'script'): Category[] {
  return findViolations(source, { kind }).map((v) => v.category)
}

function expectRejected(category: Category, fixtures: Fixture[], kind: SourceKind = 'script') {
  for (const [name, source] of fixtures) {
    expect(categories(source, kind), `${category}: ${name}`).toContain(category)
  }
}

function expectClean(fixtures: Fixture[], kind: SourceKind = 'script') {
  for (const [name, source] of fixtures) {
    expect(findViolations(source, { kind }).map(formatViolation), `clean: ${name}`).toEqual([])
  }
}

describe('guard: raw colours', () => {
  it('rejects every CSS colour syntax in CSS', () => {
    expectRejected('color', [
      ['hex3', '.x { color: #f00; }'],
      ['hex4', '.x { color: #f00a; }'],
      ['hex6', '.x { background: #ff0000; }'],
      ['hex8', '.x { border-color: #ff000080; }'],
      ['rgb', '.x { color: rgb(1 2 3); }'],
      ['rgba', '.x { color: rgba(1, 2, 3, .5); }'],
      ['hsl', '.x { color: hsl(10 20% 30%); }'],
      ['hsla', '.x { color: hsla(10, 20%, 30%, .5); }'],
      ['hwb', '.x { color: hwb(10 20% 30%); }'],
      ['lab', '.x { color: lab(50% 40 59); }'],
      ['lch', '.x { color: lch(50% 40 59); }'],
      ['oklab', '.x { color: oklab(0.6 0.1 0.1); }'],
      ['oklch', '.x { color: oklch(0.6 0.1 30); }'],
      ['color()', '.x { color: color(display-p3 1 0 0); }'],
      ['named in color', '.x { color: rebeccapurple; }'],
      ['named in background', '.x { background: navy; }'],
      ['named in background-color', '.x { background-color: Tomato; }'],
      ['named in border shorthand', '.x { border: 1px solid red; }'],
      ['named in border side', '.x { border-left-color: gold; }'],
      ['named in outline', '.x { outline: 2px solid blue; }'],
      ['named in fill', '.x { fill: teal; }'],
      ['named in stroke', '.x { stroke: crimson; }'],
      ['named in stop-color', '.x { stop-color: tan; }'],
      ['named in box-shadow', '.x { box-shadow: 0 0 0 1px red; }'],
      ['named in text-decoration-color', '.x { text-decoration-color: orange; }'],
      ['named in caret-color', '.x { caret-color: hotpink; }'],
      ['named in accent-color', '.x { accent-color: lime; }'],
      ['named in column-rule-color', '.x { column-rule-color: silver; }'],
      ['named in gradient', '.x { background: linear-gradient(to right, var(--paper), white); }'],
      ['raw inside color-mix', '.x { color: color-mix(in srgb, red 10%, var(--paper)); }'],
      ['raw hex inside color-mix', '.x { color: color-mix(in srgb, var(--ink) 10%, #fff); }'],
      ['raw fallback in var', '.x { color: var(--missing, #fff); }'],
      ['custom property', '.x { --tint: color-mix(in oklab, green 20%, transparent); }'],
    ], 'css')
  })

  it('rejects raw colours in inline styles and SVG attributes', () => {
    expectRejected('color', [
      ['style hex', "const a = <div style={{ color: '#fff' }} />"],
      ['style rgb', "const a = <div style={{ background: 'rgb(1, 2, 3)' }} />"],
      ['style oklch', "const a = { backgroundColor: 'oklch(0.5 0.1 20)' }"],
      ['style named', "const a = <div style={{ color: 'rebeccapurple' }} />"],
      ['style borderColor', "const a = { borderColor: 'red' }"],
      ['style borderTopColor', "const a = { borderTopColor: 'red' }"],
      ['style border shorthand', "const a = { border: '1px solid black' }"],
      ['style boxShadow', "const a = { boxShadow: '0 0 0 1px navy' }"],
      ['style caretColor', "const a = { caretColor: 'pink' }"],
      ['style textDecorationColor', "const a = { textDecorationColor: 'orange' }"],
      ['style accentColor', "const a = { accentColor: 'lime' }"],
      ['style color-mix raw', "const a = { color: 'color-mix(in srgb, red 10%, var(--paper))' }"],
      ['svg fill attr (jsx)', '<rect fill="red" />'],
      ['svg stroke attr (jsx)', '<path stroke="#123456" />'],
      ['svg stopColor', '<stop stopColor="gold" />'],
      ['svg fill jsx expression', "<rect fill={'teal'} />"],
      ['template CSS', 'const css = `.x { color: #123; }`'],
    ])
    expectRejected('color', [
      ['svg fill attr', '<svg><rect fill="red" /></svg>'],
      ['svg stroke attr', '<svg><path stroke="#123456" /></svg>'],
      ['svg stop-color', '<svg><stop stop-color="gold" /></svg>'],
      ['svg style attr', '<svg><rect style="fill:navy" /></svg>'],
    ], 'svg')
  })

  it('rejects raw colours in Tailwind classes, with variants and arbitrary values', () => {
    expectRejected('color', [
      ['palette', '<div className="bg-red-500" />'],
      ['white', '<div className="text-white" />'],
      ['variant palette', '<div className="md:hover:bg-blue-600" />'],
      ['important palette', '<div className="!bg-black" />'],
      ['arbitrary hex', '<div className="bg-[#fff]" />'],
      ['arbitrary rgb', '<div className="text-[rgb(1,2,3)]" />'],
      ['arbitrary oklch', '<div className="border-[oklch(0.5_0.1_20)]" />'],
      ['arbitrary named', '<div className="bg-[red]" />'],
      ['arbitrary hinted', '<div className="bg-[color:#fff]" />'],
      ['arbitrary text colour hint', '<div className="text-[color:rebeccapurple]" />'],
      ['arbitrary with opacity', '<div className="bg-[#fff]/50" />'],
      ['arbitrary under variant', '<div className="data-[state=open]:bg-[#fff]" />'],
      ['arbitrary under group variant', '<div className="group-hover:fill-[teal]" />'],
      ['arbitrary gradient', '<div className="bg-[linear-gradient(red,var(--paper))]" />'],
      ['arbitrary raw in color-mix', '<div className="bg-[color-mix(in_srgb,red_10%,var(--paper))]" />'],
      ['arbitrary property', '<div className="[color:red]" />'],
      ['arbitrary shadow colour', '<div className="shadow-[color:#000]" />'],
      ['template literal', '<div className={`p-2 ${on ? "bg-[#fff]" : ""}`} />'],
    ])
  })

  it('lists exactly the 148 CSS named colours', () => {
    expect(NAMED_COLORS.size).toBe(148)
  })

  it('accepts role tokens, composed role colours and allowed keywords', () => {
    expectClean([
      ['role vars', '.x { color: var(--ink); background: var(--paper); border: 1px solid var(--rule); fill: var(--series-1); }'],
      ['keywords', '.x { color: inherit; background: transparent; border-color: currentColor; fill: currentcolor; outline: none; stroke: none; background-color: unset; border: initial; }'],
      ['color-mix of roles', '.x { background: color-mix(in srgb, var(--ink) 8%, transparent); color: color-mix(in oklab, var(--negative) 10%, var(--paper)); }'],
      ['color-mix with currentColor', '.x { border-color: color-mix(in srgb, currentColor 20%, var(--paper)); }'],
      ['gradient of roles', '.x { background: linear-gradient(to right, var(--paper), transparent); }'],
      ['url and non-colour props', '.x { background: url(/a.png) no-repeat; border-style: solid; outline-offset: 2px; }'],
      ['inline roles', "const a = <div style={{ color: 'var(--ink)', background: 'color-mix(in srgb, var(--ink) 8%, transparent)', borderColor: 'currentColor' }} />"],
      ['call arguments are not values', "const a = { background: toneBackground('crimson') }"],
      ['svg roles', '<svg><rect fill="var(--series-1)" stroke="none" /><path stroke="currentColor" fill="url(#grad)" /></svg>'],
      ['tailwind role utilities', '<div className="bg-paper text-ink border-rule hover:bg-highlight bg-[color:var(--paper)] text-[var(--ink)] border-transparent fill-current" />'],
    ])
  })
})

describe('guard: radii', () => {
  it('rejects literal radii in CSS, all corners, physical and logical', () => {
    const corners = ['border-radius', 'border-top-left-radius', 'border-top-right-radius', 'border-bottom-left-radius', 'border-bottom-right-radius', 'border-start-start-radius', 'border-start-end-radius', 'border-end-start-radius', 'border-end-end-radius']
    expectRejected('radius', [
      ...corners.map((p): Fixture => [p, `.x { ${p}: 8px; }`]),
      ['percent', '.x { border-radius: 50%; }'],
      ['rem', '.x { border-radius: 0.5rem; }'],
      ['pill', '.x { border-radius: 9999px; }'],
      ['mixed with var', '.x { border-radius: var(--radius) 4px; }'],
      ['elliptical', '.x { border-radius: 0 / 8px; }'],
      ['other var', '.x { border-radius: var(--r); }'],
    ], 'css')
  })

  it('rejects literal radii in inline styles', () => {
    const corners = ['borderRadius', 'borderTopLeftRadius', 'borderTopRightRadius', 'borderBottomLeftRadius', 'borderBottomRightRadius', 'borderStartStartRadius', 'borderStartEndRadius', 'borderEndStartRadius', 'borderEndEndRadius']
    expectRejected('radius', [
      ...corners.map((p): Fixture => [`${p} number`, `const a = { ${p}: 8 }`]),
      ...corners.map((p): Fixture => [`${p} string`, `const a = { ${p}: '8px' }`]),
      ['percent', "const a = { borderRadius: '50%' }"],
      ['ternary', 'const a = { borderRadius: on ? 8 : 0 }'],
    ])
  })

  it('rejects Tailwind rounded utilities other than none and round, including arbitrary', () => {
    expectRejected('radius', [
      ['rounded-sm', '<div className="rounded-sm" />'],
      ['rounded-md', '<div className="rounded-md" />'],
      ['rounded-lg', '<div className="rounded-lg" />'],
      ['rounded-full', '<div className="rounded-full" />'],
      ['rounded side', '<div className="rounded-t-lg" />'],
      ['rounded corner', '<div className="rounded-tl-xl" />'],
      ['variant', '<div className="md:hover:rounded-2xl" />'],
      ['important', '<div className="!rounded-md" />'],
      ['arbitrary', '<div className="rounded-[8px]" />'],
      ['arbitrary corner', '<div className="rounded-tr-[0.5rem]" />'],
      ['arbitrary variant', '<div className="data-[open]:rounded-[4px]" />'],
      ['arbitrary property', '<div className="[border-radius:8px]" />'],
    ])
  })

  it('accepts zero and the radius roles', () => {
    expectClean([
      ['css', '.x { border-radius: 0; border-top-left-radius: var(--radius); border-end-end-radius: var(--radius-round); border-radius: inherit; }'],
      ['css multi', '.x { border-radius: var(--radius) 0 var(--radius-round) 0; }'],
      ['inline', "const a = { borderRadius: 0, borderTopLeftRadius: 'var(--radius)', borderBottomLeftRadius: 'var(--radius-round)' }"],
      ['tailwind', '<div className="rounded rounded-none rounded-round rounded-t-none rounded-[var(--radius)] md:rounded-round" />'],
    ])
  })
})

describe('guard: shadows', () => {
  it('rejects non-role shadows in CSS and inline styles', () => {
    expectRejected('shadow', [
      ['literal', '.x { box-shadow: 0 2px 8px var(--ink); }'],
      ['blur role colour', '.x { box-shadow: 0 0 8px var(--rule); }'],
      ['inset literal', '.x { box-shadow: inset 0 1px 0 var(--rule); }'],
      ['mixed list', '.x { box-shadow: var(--shadow-float), 0 4px 12px var(--ink); }'],
      ['other var', '.x { box-shadow: var(--shadow); }'],
      ['ring', '.x { box-shadow: 0 0 0 2px var(--focus); }'],
    ], 'css')
    expectRejected('shadow', [
      ['inline string', "const a = { boxShadow: '0 2px 4px var(--ink)' }"],
      ['inline other var', "const a = { boxShadow: 'var(--shadow-card)' }"],
    ])
  })

  it('rejects Tailwind shadow utilities other than float and none, including arbitrary', () => {
    expectRejected('shadow', [
      ['bare', '<div className="shadow" />'],
      ['sm', '<div className="shadow-sm" />'],
      ['md', '<div className="shadow-md" />'],
      ['xl', '<div className="shadow-xl" />'],
      ['inner', '<div className="shadow-inner" />'],
      ['variant', '<div className="hover:shadow-lg" />'],
      ['important', '<div className="!shadow-md" />'],
      ['arbitrary', '<div className="shadow-[0_2px_8px_var(--ink)]" />'],
      ['arbitrary variant', '<div className="data-[x]:shadow-[0_0_8px_var(--ink)]" />'],
      ['drop-shadow', '<div className="drop-shadow-md" />'],
      ['arbitrary property', '<div className="[box-shadow:0_2px_8px_var(--ink)]" />'],
    ])
  })

  it('accepts none and the float role', () => {
    expectClean([
      ['css', '.x { box-shadow: none; box-shadow: var(--shadow-float); }'],
      ['css list', '.x { box-shadow: var(--shadow-float), none; }'],
      ['inline', "const a = { boxShadow: 'var(--shadow-float)', other: { boxShadow: 'none' }, third: { boxShadow: 'inherit' } }"],
      ['tailwind', '<div className="shadow-float shadow-none hover:shadow-float shadow-[var(--shadow-float)] shadow-ink" />'],
    ])
  })
})

describe('guard: fonts and type', () => {
  it('rejects literal font families and font shorthands', () => {
    expectRejected('font', [
      ['family', '.x { font-family: Arial; }'],
      ['family quoted', ".x { font-family: 'Libre Franklin', sans-serif; }"],
      ['family stack', '.x { font-family: var(--font-sans), Arial; }'],
      ['family generic', '.x { font-family: monospace; }'],
      ['shorthand', '.x { font: 16px Arial; }'],
      ['shorthand quoted', ".x { font: 600 14px/1.4 'Inter'; }"],
      ['shorthand mixed', '.x { font: 14px Arial, var(--font-sans); }'],
      ['shorthand system', '.x { font: menu; }'],
    ], 'css')
    expectRejected('font', [
      ['inline fontFamily', "const a = { fontFamily: 'Arial' }"],
      ['inline fontFamily stack', "const a = { fontFamily: 'Inter, sans-serif' }"],
      ['inline fontFamily generic', "const a = { fontFamily: 'monospace' }"],
      ['inline font shorthand', "const a = { font: '16px Arial' }"],
      ['tailwind arbitrary family', '<div className="font-[Arial]" />'],
      ['tailwind arbitrary family hint', '<div className="font-[family-name:Georgia]" />'],
      ['tailwind arbitrary variant', '<div className="md:font-[Quicksand]" />'],
      ['tailwind arbitrary weight', '<div className="font-[600]" />'],
      ['tailwind arbitrary property', '<div className="[font-family:Arial]" />'],
    ])
  })

  it('rejects literal Tailwind arbitrary font sizes', () => {
    expectRejected('font-size', [
      ['px', '<div className="text-[16px]" />'],
      ['rem', '<div className="text-[1.25rem]" />'],
      ['length hint', '<div className="text-[length:14px]" />'],
      ['variant', '<div className="md:text-[15px]" />'],
      ['important', '<div className="!text-[12px]" />'],
    ])
  })

  it('accepts font roles, role-backed shorthands and role-backed arbitrary values', () => {
    expectClean([
      ['family', '.x { font-family: var(--font-sans); font-family: var(--font-figures); font-family: var(--font-code); font-family: inherit; }'],
      ['shorthand', '.x { font: var(--text-ui-weight) var(--text-ui)/var(--text-ui-line) var(--font-sans); font: italic 14px var(--font-code); font: inherit; }'],
      ['inline', "const a = { fontFamily: 'var(--font-code)', font: 'inherit', other: { fontFamily: FONT } }"],
      ['tailwind', '<div className="font-sans font-figures font-mono font-[var(--font-code)] font-[var(--text-ui-weight)] text-[length:var(--text-ui)] text-[var(--text-small)] md:text-[length:var(--text-body)]" />'],
    ])
  })
})

describe('guard: legacy names', () => {
  it('rejects legacy custom properties and utilities', () => {
    expectRejected('legacy', [
      ['css var use', '.x { color: var(--fg-primary); }'],
      ['css var definition', ':root { --parchment: 1; }'],
      ['css radius alias', '.x { border-radius: var(--radius-md); }'],
      ['css shadow alias', '.x { box-shadow: var(--shadow-whisper); }'],
    ], 'css')
    expectRejected('legacy', [
      ['inline var', "const a = { color: 'var(--terracotta-brand)' }"],
      ['tailwind serif', '<div className="font-serif" />'],
      ['tailwind fs', '<div className="fs-body" />'],
      ['tailwind legacy colour', '<div className="bg-terracotta" />'],
      ['tailwind legacy colour variant', '<div className="hover:text-crimson" />'],
      ['tailwind legacy alias', '<div className="bg-parchment text-olive-gray" />'],
    ])
  })

  it('does not confuse similar names with legacy tokens', () => {
    expectClean([
      ['btn--brand class', '.btn--brand { color: var(--ink); }'],
      ['current roles', '.x { color: var(--ink-soft); background: var(--highlight); border-color: var(--rule-ink); }'],
      ['current utilities', '<div className="bg-accent text-muted-foreground ring-ring bg-card border-input" />'],
    ])
  })
})

describe('guard: structure', () => {
  it('ignores comments and reports file:line with the category', () => {
    expectClean([['comment', '/* color: #fff; border-radius: 8px; */\n// font-family: Arial']])
    const css = '.a { color: var(--ink); }\n\n.b {\n  border-radius: 8px;\n}\n'
    const [violation] = findViolations(css, { file: 'src/x.css', kind: 'css' })
    expect(violation).toMatchObject({ category: 'radius', file: 'src/x.css', line: 4 })
    expect(formatViolation(violation)).toMatch(/^src\/x\.css:4 \[radius\] /)
    const tsx = 'const a = 1\nconst b = <div className="p-2 bg-[#fff]" />'
    const found = findViolations(tsx, { file: 'src/y.tsx' })
    expect(found.length).toBeGreaterThan(0)
    for (const v of found) expect(v).toMatchObject({ category: 'color', line: 2, file: 'src/y.tsx' })
  })

  it('keeps the Tailwind config in step with the allowed utility names', () => {
    const config = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '../../../tailwind.config.ts'), 'utf8')
    expect(config).toMatch(/borderRadius:\s*{\s*DEFAULT:\s*'var\(--radius\)',\s*round:\s*'var\(--radius-round\)',\s*}/)
    expect(config).toMatch(/boxShadow:\s*{\s*float:\s*'var\(--shadow-float\)',\s*}/)
  })
})
