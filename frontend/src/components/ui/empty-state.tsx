import * as React from "react"

import { cn } from "@/lib/utils"

export interface EmptyStateProps
  extends Omit<React.HTMLAttributes<HTMLDivElement>, "title"> {
  title: React.ReactNode
  description?: React.ReactNode
  icon?: React.ReactNode
  action?: React.ReactNode
}

function EmptyState({
  title,
  description,
  icon,
  action,
  className,
  ...props
}: EmptyStateProps) {
  return (
    <div
      className={cn("flex flex-col items-center gap-2 text-center", className)}
      {...props}
    >
      {icon ? (
        <div aria-hidden="true" className="text-[var(--ink-soft)]">
          {icon}
        </div>
      ) : null}
      <h2 className="text-[length:var(--text-title)] font-[var(--text-title-weight)] leading-[var(--text-title-line)] text-[var(--ink)]">
        {title}
      </h2>
      {description ? (
        <p className="max-w-[420px] text-[length:var(--text-body)] font-[var(--text-body-weight)] leading-[var(--text-body-line)] text-[var(--ink-soft)]">
          {description}
        </p>
      ) : null}
      {action ? <div className="mt-2">{action}</div> : null}
    </div>
  )
}

export { EmptyState }
