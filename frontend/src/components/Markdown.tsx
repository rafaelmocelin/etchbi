import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

export interface MarkdownProps {
  content: string
  variant?: 'chat' | 'widget'
  /** Keep rendered link labels readable without adding keyboard stops. */
  disableLinks?: boolean
}

export function Markdown({ content, variant = 'chat', disableLinks = false }: MarkdownProps) {
  const textClass = `chat-markdown-text chat-markdown--${variant}`
  const headingClass = (level: string) => `chat-markdown-heading chat-markdown-heading--${variant}-${level}`

  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      components={{
        h1: ({ children }) => <h1 className={headingClass('h1')}>{children}</h1>,
        h2: ({ children }) => <h2 className={headingClass('h2')}>{children}</h2>,
        h3: ({ children }) => <h3 className={headingClass('h3')}>{children}</h3>,
        h4: ({ children }) => <h4 className={headingClass('h4')}>{children}</h4>,
        h5: ({ children }) => <h5 className={headingClass('h5')}>{children}</h5>,
        h6: ({ children }) => <h6 className={headingClass('h6')}>{children}</h6>,
        p: ({ children }) => <p className={textClass}>{children}</p>,
        em: ({ children }) => <em className="chat-markdown-emphasis">{children}</em>,
        strong: ({ children }) => <strong className="chat-markdown-strong">{children}</strong>,
        a: ({ children, href }) => href && !disableLinks ? (
          <a href={href} className="chat-markdown-link">{children}</a>
        ) : <span>{children}</span>,
        ul: ({ children }) => <ul className={`chat-markdown-list ${textClass}`}>{children}</ul>,
        ol: ({ children }) => <ol className={`chat-markdown-list chat-markdown-list--ordered ${textClass}`}>{children}</ol>,
        li: ({ children }) => <li className={`chat-markdown-list-item ${textClass}`}>{children}</li>,
        blockquote: ({ children }) => <blockquote className="chat-markdown-quote">{children}</blockquote>,
        table: ({ children }) => (
          <div style={{ width: '100%', minWidth: 0, overflowX: 'auto' }}>
            <table className="chat-markdown-table">{children}</table>
          </div>
        ),
        th: ({ children }) => <th className="chat-markdown-th">{children}</th>,
        td: ({ children }) => <td className="chat-markdown-td">{children}</td>,
        code: ({ children, className }) => className ? (
          <code className={`${className} chat-markdown-code-block`}>{children}</code>
        ) : <code className="chat-markdown-inline-code">{children}</code>,
        pre: ({ children }) => <pre className="chat-markdown-pre">{children}</pre>,
      }}
    >
      {content}
    </ReactMarkdown>
  )
}
