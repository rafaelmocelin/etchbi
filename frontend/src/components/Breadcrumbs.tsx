import { Link, useLocation, useParams } from 'react-router-dom'

import { resolveBreadcrumbs } from '@/components/breadcrumbResolver'

interface BreadcrumbsProps {
  labels?: Record<string, string | undefined>
  disableLinks?: boolean
}

export function Breadcrumbs({ labels = {}, disableLinks = false }: BreadcrumbsProps) {
  const { pathname } = useLocation()
  const params = useParams()
  const items = resolveBreadcrumbs(pathname, params, labels)

  if (items.length === 0) {
    return null
  }

  return (
    <nav
      aria-label="Breadcrumbs"
      className="shell-breadcrumbs"
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        alignItems: 'center',
        gap: 8,
        marginBottom: 12,
      }}
    >
      {items.map((item, index) => (
        <div
          key={`${item.label}-${index}`}
          style={{ display: 'flex', alignItems: 'center', gap: 8 }}
        >
          {item.to && !disableLinks ? (
            <Link className="shell-breadcrumb-link" to={item.to}>
              {item.label}
            </Link>
          ) : (
            <span>{item.label}</span>
          )}
          {index < items.length - 1 ? <span aria-hidden="true">›</span> : null}
        </div>
      ))}
    </nav>
  )
}
