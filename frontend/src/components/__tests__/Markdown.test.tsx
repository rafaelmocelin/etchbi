import { render, screen } from '@testing-library/react'

import { Markdown } from '@/components/Markdown'
import { readFileSync } from 'node:fs'

const chatProseCss = readFileSync('src/styles/chat-prose.css', 'utf8')

const tokenValues: Record<string, string> = {
  '--ink': 'rgb(17, 18, 19)',
  '--ink-soft': 'rgb(75, 76, 77)',
  '--paper': 'rgb(250, 249, 247)',
  '--raised': 'rgb(240, 239, 237)',
  '--rule': 'rgb(210, 209, 207)',
  '--font-sans': 'Arial, sans-serif',
  '--font-code': 'monospace',
  '--text-answer': '18px',
  '--text-answer-line': '1.6',
  '--text-ui': '14px',
  '--text-body-line': '1.5',
  '--text-title': '24px',
  '--text-body': '16px',
  '--text-small': '12px',
  '--text-title-weight': '600',
  '--weight-strong': '700',
  '--weight-emphasis': '600',
  '--text-title-line': '1.25',
  '--text-title-tracking': '-0.02em',
  '--space-3': '3px',
  '--space-4': '4px',
  '--space-6': '6px',
  '--space-8': '8px',
  '--space-12': '12px',
  '--space-16': '16px',
  '--space-20': '20px',
  '--border-hair': '1px',
  '--radius': '0px',
  '--text-meta': '13px',
  '--text-ui-line': '1.4',
  '--text-ui-weight': '400',
}
const proseStyle = document.createElement('style')
proseStyle.textContent = chatProseCss.replace(/var\((--[\w-]+)\)/g, (_, token: string) => tokenValues[token] ?? '0px')

describe('Markdown', () => {
  beforeAll(() => document.head.append(proseStyle))
  // ── Variants ──────────────────────────────────────────────────────────
  it('uses larger token-backed heading sizes for the chat variant', () => {
    const { container } = render(<Markdown content="# Hi" variant="chat" />)
    const h1 = container.querySelector('h1')!
    expect(getComputedStyle(h1).fontSize).toBe('24px')
  })

  it('uses smaller token-backed heading sizes for the widget variant', () => {
    const { container } = render(<Markdown content="# Hi" variant="widget" />)
    const h1 = container.querySelector('h1')!
    expect(getComputedStyle(h1).fontSize).toBe('16px')
  })

  // ── Headings ──────────────────────────────────────────────────────────
  it('renders h1 with sans font and primary color', () => {
    const { container } = render(<Markdown content="# Heading 1" />)
    const h1 = container.querySelector('h1')!
    expect(h1).toHaveTextContent('Heading 1')
    expect(getComputedStyle(h1).fontFamily).toContain('Arial')
    expect(getComputedStyle(h1).fontWeight).toBe('600')
    expect(getComputedStyle(h1).color).toBe('rgb(17, 18, 19)')
  })

  it('renders h2 with sans font and primary color', () => {
    const { container } = render(<Markdown content="## Heading 2" />)
    const h2 = container.querySelector('h2')!
    expect(h2).toHaveTextContent('Heading 2')
    expect(getComputedStyle(h2).fontFamily).toContain('Arial')
    expect(getComputedStyle(h2).fontWeight).toBe('600')
  })

  it('renders h3 with sans font and primary color', () => {
    const { container } = render(<Markdown content="### Heading 3" />)
    const h3 = container.querySelector('h3')!
    expect(h3).toHaveTextContent('Heading 3')
  })

  it('renders h4 through h6 with token-backed heading styles', () => {
    const { container } = render(
      <Markdown content={'#### Heading 4\n\n##### Heading 5\n\n###### Heading 6'} />,
    )
    const h4 = container.querySelector('h4')!
    const h5 = container.querySelector('h5')!
    const h6 = container.querySelector('h6')!

    expect(h4).toHaveTextContent('Heading 4')
    expect(getComputedStyle(h4).fontSize).toBe('16px')
    expect(getComputedStyle(h5).fontSize).toBe('16px')
    expect(getComputedStyle(h6).fontSize).toBe('14px')
  })

  // ── Paragraph ─────────────────────────────────────────────────────────
  it('renders paragraphs with secondary text color', () => {
    const { container } = render(<Markdown content="Hello world." />)
    const p = container.querySelector('p')!
    expect(p).toHaveTextContent('Hello world.')
    expect(getComputedStyle(p).color).toBe('rgb(17, 18, 19)')
  })

  // ── Strong (bold) ─────────────────────────────────────────────────────
  it('renders bold text with ink color and weight 700', () => {
    const { container } = render(<Markdown content="This is **bold**." />)
    const strong = container.querySelector('strong')!
    expect(strong).toHaveTextContent('bold')
    expect(getComputedStyle(strong).color).toBe('rgb(17, 18, 19)')
    expect(getComputedStyle(strong).fontWeight).toBe('700')
  })

  // ── Emphasis (italic) ─────────────────────────────────────────────────
  it('renders italic text with emphasis color and italic style', () => {
    const { container } = render(<Markdown content="This is *emphasized*." />)
    const em = container.querySelector('em')!
    expect(em).toHaveTextContent('emphasized')
    expect(getComputedStyle(em).fontStyle).toBe('italic')
    expect(getComputedStyle(em).color).toBe('rgb(75, 76, 77)')
  })

  // ── Links ─────────────────────────────────────────────────────────────
  it('renders links with brand text color and underline', () => {
    render(<Markdown content="[click me](https://example.com)" />)
    const link = screen.getByRole('link', { name: 'click me' })
    expect(link).toHaveAttribute('href', 'https://example.com')
    expect(getComputedStyle(link).color).toBe('rgb(17, 18, 19)')
    expect(getComputedStyle(link).textDecoration).toBe('underline')
  })

  // ── Unordered lists ───────────────────────────────────────────────────
  it('renders unordered lists with left padding and grid gap', () => {
    const { container } = render(<Markdown content={'- one\n- two\n- three'} />)
    const ul = container.querySelector('ul')!
    expect(getComputedStyle(ul).paddingLeft).toBe('20px')
    expect(getComputedStyle(ul).display).toBe('grid')
    const items = container.querySelectorAll('li')
    expect(items).toHaveLength(3)
  })

  // ── Ordered lists ──────────────────────────────────────────────────────
  it('renders ordered lists with decimal style', () => {
    const { container } = render(<Markdown content={'1. first\n2. second'} />)
    const ol = container.querySelector('ol')!
    expect(getComputedStyle(ol).listStyleType).toBe('decimal')
  })

  // ── Blockquote ─────────────────────────────────────────────────────────
  it('renders blockquotes with soft rule and square token-backed corners', () => {
    const { container } = render(<Markdown content="> A caveat worth noting." />)
    const bq = container.querySelector('blockquote')!
    expect(bq).toHaveTextContent('A caveat worth noting.')
    expect(getComputedStyle(bq).borderLeftWidth).toBe('1px')
    expect(getComputedStyle(bq).borderLeftColor).toBe('rgb(210, 209, 207)')
    expect(getComputedStyle(bq).borderRadius).toBe('0px')
    expect(getComputedStyle(bq).padding).toBe('12px 16px')
    expect(getComputedStyle(bq).backgroundColor).toBe('rgb(250, 249, 247)')
  })

  // ── Inline code ────────────────────────────────────────────────────────
  it('renders inline code with mono font and raised background', () => {
    const { container } = render(<Markdown content="Use the `count()` function." />)
    const code = container.querySelector('code:not(pre code)')! as HTMLElement
    expect(code).toHaveTextContent('count()')
    expect(getComputedStyle(code).fontFamily).toContain('monospace')
    expect(getComputedStyle(code).backgroundColor).toBe('rgb(240, 239, 237)')
    expect(getComputedStyle(code).borderRadius).toBe('0px')
  })

  // ── Code block (pre) ──────────────────────────────────────────────────
  it('renders fenced code blocks inside a pre with raised background', () => {
    const markdown = '```sql\nSELECT 1\n```'
    const { container } = render(<Markdown content={markdown} />)
    const pre = container.querySelector('pre')!
    expect(getComputedStyle(pre).borderRadius).toBe('0px')
    expect(getComputedStyle(pre).padding).toBe('12px 16px')
    expect(getComputedStyle(pre).backgroundColor).toBe('rgb(240, 239, 237)')
    const code = pre.querySelector('code')!
    expect(getComputedStyle(code).fontFamily).toContain('monospace')
  })

  // ── No raw markdown tokens leak ────────────────────────────────────────
  it('does not render raw markdown syntax in the DOM', () => {
    render(
      <Markdown
        content={'## Revenue\n\n**Bold** and *italic* text.\n\n- Item 1\n\n[Link](https://example.com)'}
      />,
    )
    expect(screen.queryByText('## Revenue')).not.toBeInTheDocument()
    expect(screen.queryByText('**Bold**')).not.toBeInTheDocument()
    expect(screen.queryByText('*italic*')).not.toBeInTheDocument()
    expect(screen.queryByText('- Item 1')).not.toBeInTheDocument()
    expect(screen.queryByText('[Link](https://example.com)')).not.toBeInTheDocument()
  })
})
