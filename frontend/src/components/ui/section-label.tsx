import * as React from "react"

import { cn } from "@/lib/utils"

export type SectionLabelProps = React.HTMLAttributes<HTMLSpanElement>

function SectionLabel({ className, ...props }: SectionLabelProps) {
  return (
    <span
      className={cn(
        "font-sans text-[length:var(--text-label)] font-[var(--text-label-weight)] leading-[var(--text-label-line)] uppercase tracking-[var(--text-label-tracking)] text-[var(--muted)]",
        className,
      )}
      {...props}
    />
  )
}

export { SectionLabel }
