/**
 * Detector behind tokenConformance.test.ts. It reports every place where product source
 * bypasses the editorial role tokens (docs: .claude/reference/design/README.md, "Enforcement").
 *
 * Shape of the detector, in four small passes over comment-blanked source:
 *   1. Global scan (per line): raw hex and CSS colour functions, and legacy token names.
 *   2. Declarations: `prop: value` pairs, from postcss for CSS and from a small scanner for
 *      TS/TSX/SVG (style objects, CSS-in-strings, JSX/SVG attributes). Each pair goes through
 *      `checkDeclaration`, which knows the colour, radius, shadow and font rules.
 *   3. Tailwind: every whitespace-separated word inside string literals is parsed as a class
 *      (variants and `!` stripped) and checked, including arbitrary `[..]` values.
 *   4. Results are de-duplicated and sorted by line.
 */
import { parse as parseCss } from 'postcss'

export type Category = 'color' | 'radius' | 'shadow' | 'font' | 'font-size' | 'legacy'
export type SourceKind = 'css' | 'script' | 'svg'
export interface Violation {
  category: Category
  file?: string
  line: number
  text: string
}

export const LEGACY_NAMES = [
  'font-serif', 'fs-display', 'fs-section', 'fs-sub-lg', 'fs-sub', 'fs-sub-sm', 'fs-feature',
  'fs-body-serif', 'fs-body-lg', 'fs-body', 'fs-body-std', 'fs-body-sm', 'fs-caption', 'fs-label',
  'fs-overline', 'fs-micro', 'fs-code', 'lh-display', 'lh-section', 'lh-sub', 'lh-body', 'lh-tight',
  'lh-ui', 'lh-caption', 'ls-normal', 'ls-label', 'ls-overline', 'ls-micro', 'ls-code', 'parchment',
  'bg-page', 'bg-canvas', 'ivory', 'bg-card', 'pure-white', 'bg-card-elevated', 'bg-elevated',
  'bg-surface', 'warm-sand', 'bg-interactive', 'etchbi-near-black', 'fg-primary', 'charcoal-warm',
  'dark-warm', 'olive-gray', 'fg-secondary', 'fg-emphasis', 'stone-gray', 'fg-tertiary', 'fg-muted',
  'warm-silver', 'widget-comparison', 'c-neutral', 'terracotta-brand', 'fg-brand', 'accent',
  'c-primary', 'brand', 'coral-accent', 'accent-hover', 'accent-fg', 'border-cream', 'border-subtle',
  'border-warm', 'border-strong', 'border', 'border-default', 'ring-warm', 'ring-default',
  'ring-subtle', 'ring-deep', 'border-dark', 'border-on-dark', 'error-crimson', 'crimson',
  'c-negative', 'success-green', 'success', 'success-fg', 'status-sage', 'sage', 'sage-accent',
  'widget-positive', 'c-positive', 'status-ochre', 'ochre', 'warning-ochre', 'c-warning',
  'focus-blue', 'dark-surface', 'deep-dark', 'bg-page-dark', 'bg-card-dark', 'fg-on-dark',
  'fg-on-dark-muted', 'radius-sharp', 'radius-sm', 'radius-md', 'radius-lg', 'radius-xl',
  'radius-2xl', 'radius-3xl', 'shadow-ring-warm', 'shadow-ring-deep', 'shadow-ring-brand',
  'shadow-ring-dark', 'shadow-whisper', 'shadow-inset-press', 'widget-confidence-band',
  'accent-bg', 'accent-border', 'text-h', 'social-bg', 'shadow',
]

/** All 148 CSS named colour keywords (CSS Color 4, without transparent/currentcolor/system colours). */
export const NAMED_COLORS: ReadonlySet<string> = new Set(
  `aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue blueviolet brown
  burlywood cadetblue chartreuse chocolate coral cornflowerblue cornsilk crimson cyan darkblue darkcyan
  darkgoldenrod darkgray darkgreen darkgrey darkkhaki darkmagenta darkolivegreen darkorange darkorchid
  darkred darksalmon darkseagreen darkslateblue darkslategray darkslategrey darkturquoise darkviolet
  deeppink deepskyblue dimgray dimgrey dodgerblue firebrick floralwhite forestgreen fuchsia gainsboro
  ghostwhite gold goldenrod gray green greenyellow grey honeydew hotpink indianred indigo ivory khaki
  lavender lavenderblush lawngreen lemonchiffon lightblue lightcoral lightcyan lightgoldenrodyellow
  lightgray lightgreen lightgrey lightpink lightsalmon lightseagreen lightskyblue lightslategray
  lightslategrey lightsteelblue lightyellow lime limegreen linen magenta maroon mediumaquamarine
  mediumblue mediumorchid mediumpurple mediumseagreen mediumslateblue mediumspringgreen mediumturquoise
  mediumvioletred midnightblue mintcream mistyrose moccasin navajowhite navy oldlace olive olivedrab
  orange orangered orchid palegoldenrod palegreen paleturquoise palevioletred papayawhip peachpuff peru
  pink plum powderblue purple rebeccapurple red rosybrown royalblue saddlebrown salmon sandybrown
  seagreen seashell sienna silver skyblue slateblue slategray slategrey snow springgreen steelblue tan
  teal thistle tomato turquoise violet wheat white whitesmoke yellow yellowgreen`.split(/\s+/),
)

// ---------------------------------------------------------------------------------------------
// Value helpers

const HEX = /(?<![\w&#])#(?:[\da-f]{8}|[\da-f]{6}|[\da-f]{3,4})(?![\w-])/i
const COLOR_FUNCTION = /(?<![\w-])(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\(\s*[^)\s]/i
const WIDE_KEYWORDS = /^(?:inherit|initial|unset|revert)$/i

/** Replace `var(--x)` with `(` so only the fallback (if any) stays visible: `var(--x, red)` -> `(red)`. */
function stripVars(value: string): string {
  return value.replace(/var\(\s*--[\w-]+\s*,?/gi, '(')
}

function stripUrls(value: string): string {
  return value.replace(/url\([^)]*\)/gi, '')
}

/** A CSS named colour keyword used as a whole word (outside var() and url()). */
function namedColourIn(value: string): boolean {
  const words = stripVars(stripUrls(value)).toLowerCase().match(/[a-z]+/g) ?? []
  return words.some((word) => NAMED_COLORS.has(word))
}

/** Any raw colour: hex, colour function (color-mix is fine, its arguments are checked), or name. */
function rawColourIn(value: string): boolean {
  const v = stripVars(stripUrls(value))
  return HEX.test(v) || COLOR_FUNCTION.test(v) || namedColourIn(v)
}

function kebab(prop: string): string {
  return prop.startsWith('--') ? prop : prop.replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`)
}

/** Split on commas that are not inside parentheses. */
function splitTopLevel(value: string): string[] {
  const parts: string[] = []
  let depth = 0
  let current = ''
  for (const ch of value) {
    if (ch === '(') depth += 1
    if (ch === ')') depth -= 1
    if (ch === ',' && depth === 0) {
      parts.push(current)
      current = ''
    } else current += ch
  }
  parts.push(current)
  return parts.map((part) => part.trim()).filter(Boolean)
}

// ---------------------------------------------------------------------------------------------
// Declaration rules

const COLOUR_PROP = new RegExp(
  '^(?:color|background(?:-color|-image)?|' +
    'border(?:-(?:top|right|bottom|left|block|inline)(?:-(?:start|end))?)?(?:-color)?|' +
    'outline(?:-color)?|fill|stroke|stop-color|flood-color|lighting-color|box-shadow|text-shadow|' +
    'text-decoration(?:-color)?|caret-color|accent-color|column-rule(?:-color)?|' +
    'text-emphasis(?:-color)?|scrollbar-color)$',
)
// border-radius plus the four physical and four logical corner properties.
const RADIUS_PROP = /^border(?:-(?:top|bottom|start|end)-(?:left|right|start|end))?-radius$/

const RADIUS_TOKEN = /^(?:0|0px|var\(--radius\)|var\(--radius-round\))$/i
const FONT_ROLE = /var\(--font-(?:sans|figures|code)\)/i
const FONT_SHORTHAND_WORDS = new Set(
  `normal italic oblique bold bolder lighter small-caps ultra-condensed extra-condensed condensed
  semi-condensed semi-expanded expanded extra-expanded ultra-expanded xx-small x-small small medium
  large x-large xx-large xxx-large larger smaller px em rem pt`.split(/\s+/),
)

function radiusOk(value: string): boolean {
  return value.split(/[\s/]+/).filter(Boolean).every((token) => RADIUS_TOKEN.test(token) || WIDE_KEYWORDS.test(token))
}

function shadowOk(value: string): boolean {
  return splitTopLevel(value).every(
    (entry) => /^none$/i.test(entry) || WIDE_KEYWORDS.test(entry) || /^var\(--shadow-float\)$/i.test(entry),
  )
}

function fontFamilyOk(value: string): boolean {
  return new RegExp(`^(?:${FONT_ROLE.source})$`, 'i').test(value) || WIDE_KEYWORDS.test(value)
}

function fontShorthandOk(value: string): boolean {
  if (WIDE_KEYWORDS.test(value)) return true
  if (!FONT_ROLE.test(value)) return false
  // The family must come only from the role: no quoted names and no loose family words.
  const rest = value.replace(/var\([^)]*\)/gi, ' ')
  if (/['"]/.test(rest)) return false
  const words = rest.toLowerCase().replace(/[\d.]+/g, ' ').match(/[a-z-]+/g) ?? []
  return words.every((word) => FONT_SHORTHAND_WORDS.has(word))
}

/** Check one `prop: value` pair against every declaration rule; returns the categories broken. */
export function checkDeclaration(prop: string, rawValue: string): Category[] {
  const p = kebab(prop)
  const value = rawValue.replace(/!important/i, '').trim()
  const out: Category[] = []
  if (!value) return out
  // Hex and colour functions are reported by the global scan; here we add the named keywords.
  if ((COLOUR_PROP.test(p) || p.startsWith('--')) && namedColourIn(value)) out.push('color')
  if (RADIUS_PROP.test(p) && !radiusOk(value)) out.push('radius')
  if (p === 'box-shadow' && !shadowOk(value)) out.push('shadow')
  if (p === 'font-family' && !fontFamilyOk(value)) out.push('font')
  if (p === 'font' && !fontShorthandOk(value)) out.push('font')
  return out
}

function isGuardedProp(p: string): boolean {
  return COLOUR_PROP.test(p) || RADIUS_PROP.test(p) || p === 'font-family' || p === 'font' || p.startsWith('--')
}

// ---------------------------------------------------------------------------------------------
// Script (TS/TSX/SVG) declaration scanner

const PROP_ASSIGN = /(?<![\w$.-])(--[\w-]+|[A-Za-z][\w-]*)\s*(?::(?!:)|=(?![=>]))\s*/g

/** Index of the quote that closes the one at `start`, or -1. ' and " must close on the same line. */
function closingQuote(code: string, start: number): number {
  const quote = code[start]
  for (let i = start + 1; i < code.length; i += 1) {
    if (code[i] === '\\') i += 1
    else if (code[i] === quote) return i
    else if (code[i] === '\n' && quote !== '`') return -1
  }
  return -1
}

/** Read the expression that follows `prop:` or `prop=`: up to a top-level `,` `;` `}` `>` or line end. */
function readValue(code: string, from: number): string {
  let i = from
  if (code[i] === '{') i += 1 // JSX attribute: fill={'red'}
  while (code[i] === ' ') i += 1
  const startsWithString = /['"`]/.test(code[i] ?? '')
  let depth = 0
  let out = ''
  for (; i < code.length; i += 1) {
    const ch = code[i]
    if (/['"`]/.test(ch)) {
      const end = closingQuote(code, i)
      if (end < 0) break
      out += code.slice(i, end + 1)
      i = end
      if (startsWithString && !/^\s*\+/.test(code.slice(i + 1, i + 6))) break
      continue
    }
    if (ch === '(' || ch === '[') depth += 1
    else if (ch === ')' || ch === ']') {
      if (depth === 0) break
      depth -= 1
    } else if (depth === 0 && /[,;}>\n]/.test(ch)) break
    out += ch
  }
  return out
}

/**
 * The values to analyse: top-level string literals and bare numbers, or CSS-looking raw text.
 * Literals nested in a call (`toneBackground('crimson')`) are arguments, not the value, so they are skipped.
 */
function valuePieces(raw: string): Array<{ text: string; quoted: boolean }> {
  const pieces: Array<{ text: string; quoted: boolean }> = []
  let depth = 0
  let sawString = false
  for (let i = 0; i < raw.length; i += 1) {
    const ch = raw[i]
    if (/['"`]/.test(ch)) {
      const end = closingQuote(raw, i)
      if (end < 0) break
      if (depth === 0) pieces.push({ text: raw.slice(i + 1, end), quoted: true })
      sawString = true
      i = end
    } else if (ch === '(' || ch === '[') depth += 1
    else if (ch === ')' || ch === ']') depth = Math.max(0, depth - 1)
    else if (depth === 0 && /\d/.test(ch) && !/[\w.$-]/.test(raw[i - 1] ?? ' ')) {
      const number = /^\d+(?:\.\d+)?(?![\w.])/.exec(raw.slice(i))
      if (number) {
        pieces.push({ text: number[0], quoted: false })
        i += number[0].length - 1
      }
    }
  }
  if (sawString) return pieces
  const text = raw.trim()
  // Unquoted: a number, or CSS inside a template string. Expressions are skipped.
  if (/[?[]|=>/.test(text) || /^[A-Za-z_$][\w$]*\(/.test(text)) return pieces
  return text ? [{ text, quoted: false }] : pieces
}

const IDENTIFIER = /^[A-Za-z_$][\w$.]*$/

function scriptDeclarations(code: string): Array<{ index: number; prop: string; value: string }> {
  const found: Array<{ index: number; prop: string; value: string }> = []
  for (const match of code.matchAll(PROP_ASSIGN)) {
    if (!isGuardedProp(kebab(match[1]))) continue
    const value = readValue(code, match.index + match[0].length)
    for (const { text, quoted } of valuePieces(value)) {
      // An unquoted bare identifier is a variable we cannot see through; named colours are still checked.
      if (!quoted && IDENTIFIER.test(text) && !NAMED_COLORS.has(text.toLowerCase())) continue
      found.push({ index: match.index, prop: match[1], value: text.replace(/\$\{[^}]*\}/g, '${}') })
    }
  }
  return found
}

// ---------------------------------------------------------------------------------------------
// Tailwind classes

const PALETTE = 'slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose'
const COLOUR_PREFIX =
  '(?:bg|text|border(?:-[trblxyse])?|ring|ring-offset|outline|fill|stroke|divide|from|via|to|accent|caret|decoration|placeholder|shadow|stop|flood)'
const PALETTE_UTILITY = new RegExp(`^${COLOUR_PREFIX}-(?:(?:${PALETTE})-\\d{2,3}|white|black)(?:\\/[\\w.]+)?$`)
// Tailwind's default shadow scale. The project defines only shadow-float (tailwind.config.ts boxShadow).
const DEFAULT_SHADOW_SCALE = /^(?:sm|md|lg|xl|2xl|inner)$/
// The project defines `rounded` (DEFAULT) and `rounded-round` only (tailwind.config.ts borderRadius).
const ROUNDED = /^rounded(?:-(?:t|r|b|l|tl|tr|bl|br|s|e|ss|se|ee|es))?(?:-([\w.]+))?$/
const LEGACY_COLOUR_NAMES = LEGACY_NAMES.filter((name) => name !== 'accent' && name !== 'border' && name !== 'shadow')
const LEGACY_UTILITY = new RegExp(
  `^(?:font-serif|(?:fs|lh|ls)-[\\w-]+|(?:bg|text|border|ring|fill|stroke|divide|outline|from|via|to)-(?:terracotta|crimson|ochre|sage|brand|on-dark|canvas-dark|surface-dark|${LEGACY_COLOUR_NAMES.join('|')}))$`,
)
const SIZE_HINTS = new Set(['length', 'absolute-size', 'relative-size', 'percentage', 'number'])
const NON_COLOUR_HINTS = new Set(['length', 'absolute-size', 'relative-size', 'percentage', 'number', 'integer', 'position', 'size', 'bg-size', 'line-width', 'angle', 'ratio', 'family-name'])

/** Last segment of a class after variants (`md:hover:data-[x=y]:bg-red-500` -> `bg-red-500`), without `!`. */
function classUtility(word: string): string {
  let depth = 0
  let start = 0
  for (let i = 0; i < word.length; i += 1) {
    if (word[i] === '[') depth += 1
    else if (word[i] === ']') depth = Math.max(0, depth - 1)
    else if (word[i] === ':' && depth === 0) start = i + 1
  }
  return word.slice(start).replace(/^!/, '').replace(/!$/, '')
}

/** Classify the bracket value of an arbitrary utility such as `bg-[#fff]` or `text-[length:var(--x)]`. */
function checkArbitrary(prefix: string, rawValue: string): Category | null {
  const value = rawValue.replace(/_/g, ' ')
  const hintMatch = /^([a-z-]+):(?!:)(.*)$/.exec(value)
  const hint = hintMatch?.[1] ?? ''
  const body = hintMatch?.[2] ?? value
  // Only var(--role) references (and arithmetic between them) are always fine.
  if (/^[()\s,*/+-]*$/.test(stripVars(body))) return null
  if (prefix.startsWith('rounded')) return 'radius'
  if (prefix === 'font') return 'font'
  if (prefix === 'shadow' || prefix === 'drop-shadow') {
    if (hint === 'color') return rawColourIn(body) ? 'color' : null
    return shadowOk(body) ? null : 'shadow'
  }
  if (prefix === 'text') {
    if (SIZE_HINTS.has(hint)) return 'font-size'
    if (hint === 'color' || rawColourIn(body)) return rawColourIn(body) ? 'color' : null
    return /\d/.test(stripVars(body)) ? 'font-size' : null
  }
  if (new RegExp(`^${COLOUR_PREFIX}$`).test(prefix) && !NON_COLOUR_HINTS.has(hint)) {
    return rawColourIn(body) ? 'color' : null
  }
  return null
}

/** Check one Tailwind utility (variants already stripped). Returns the category broken, if any. */
export function checkUtility(utility: string): Category[] {
  const out = new Set<Category>()
  if (LEGACY_UTILITY.test(utility)) out.add('legacy')
  if (PALETTE_UTILITY.test(utility)) out.add('color')

  const bare = utility.replace(/^-/, '')
  const rounded = ROUNDED.exec(bare)
  if (rounded && rounded[1] !== undefined && !['none', 'round'].includes(rounded[1])) out.add('radius')

  const shadowSuffix = /^(?:drop-)?shadow(?:-(.+))?$/.exec(bare)
  if (shadowSuffix && !bare.startsWith('shadow-[') && !bare.startsWith('drop-shadow-[')) {
    const suffix = shadowSuffix[1]
    if (bare.startsWith('shadow') && (suffix === undefined || DEFAULT_SHADOW_SCALE.test(suffix))) out.add('shadow')
    if (bare.startsWith('drop-shadow') && suffix !== undefined && suffix !== 'none') out.add('shadow')
  }

  // Arbitrary property: [border-radius:8px]
  const property = /^\[([a-z-]+):(.+)\]$/.exec(bare)
  if (property) for (const category of checkDeclaration(property[1], property[2].replace(/_/g, ' '))) out.add(category)

  // Arbitrary value: bg-[...], rounded-tl-[...], text-[length:...], with an optional /opacity.
  const arbitrary = /^(.+?)-\[(.+)\](?:\/[\w.]+)?$/.exec(bare)
  if (arbitrary) {
    const category = checkArbitrary(arbitrary[1], arbitrary[2])
    if (category) out.add(category)
  }
  return [...out]
}

const CLASS_STRINGS = /'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*"|`(?:\\.|[^`\\])*`/g

function tailwindFindings(code: string): Array<{ index: number; category: Category; text: string }> {
  const found: Array<{ index: number; category: Category; text: string }> = []
  for (const literal of code.matchAll(CLASS_STRINGS)) {
    for (const word of literal[0].matchAll(/\S+/g)) {
      const trimmed = word[0].replace(/^[\s'"`,;(){}]+|[\s'"`,;(){}]+$/g, '')
      if (!trimmed) continue
      const utility = classUtility(trimmed)
      for (const category of checkUtility(utility)) {
        found.push({ index: literal.index + word.index, category, text: trimmed })
      }
    }
  }
  return found
}

// ---------------------------------------------------------------------------------------------
// Entry point

/** Replace comments with spaces (newlines kept) so line numbers still match the original. */
function blankComments(source: string, kind: SourceKind): string {
  const pattern = kind === 'css' ? /\/\*[\s\S]*?\*\//g : kind === 'svg' ? /<!--[\s\S]*?-->|\/\*[\s\S]*?\*\//g : /\/\*[\s\S]*?\*\/|(?<!:)\/\/[^\n]*/g
  return source.replace(pattern, (comment) => comment.replace(/[^\n]/g, ' '))
}

const LEGACY_PROPERTY = new RegExp(`(?<![\\w-])--(?:${LEGACY_NAMES.join('|')})(?![\\w-])`, 'i')

export function findViolations(source: string, options: { file?: string; kind?: SourceKind } = {}): Violation[] {
  const kind = options.kind ?? 'script'
  const code = blankComments(source, kind)
  const found: Violation[] = []
  const lineAt = (index: number) => code.slice(0, index).split('\n').length
  const add = (category: Category, line: number, text: string) =>
    found.push({ category, file: options.file, line, text: text.trim().slice(0, 140) })

  // 1. Global line scan.
  code.split('\n').forEach((text, i) => {
    if (HEX.test(text) || COLOR_FUNCTION.test(text)) add('color', i + 1, text)
    if (LEGACY_PROPERTY.test(text)) add('legacy', i + 1, text)
  })

  // 2. Declarations.
  if (kind === 'css') {
    parseCss(code).walkDecls((decl) => {
      for (const category of checkDeclaration(decl.prop, decl.value)) {
        add(category, decl.source?.start?.line ?? 1, `${decl.prop}: ${decl.value}`)
      }
    })
  } else {
    for (const decl of scriptDeclarations(code)) {
      for (const category of checkDeclaration(decl.prop, decl.value)) {
        add(category, lineAt(decl.index), `${decl.prop}: ${decl.value}`)
      }
    }
  }

  // 3. Tailwind classes (only in script source: that is where class strings live).
  if (kind === 'script') {
    for (const item of tailwindFindings(code)) add(item.category, lineAt(item.index), item.text)
  }

  const seen = new Set<string>()
  return found
    .filter((v) => {
      const key = `${v.category}|${v.line}|${v.text}`
      if (seen.has(key)) return false
      seen.add(key)
      return true
    })
    .sort((a, b) => a.line - b.line)
}

export function formatViolation(v: Violation): string {
  return `${v.file ?? '<fixture>'}:${v.line} [${v.category}] ${v.text}`
}
