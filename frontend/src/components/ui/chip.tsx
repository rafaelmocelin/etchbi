import * as React from "react"

import { cn } from "@/lib/utils"

export type ChipProps = React.HTMLAttributes<HTMLSpanElement>

const Chip = React.forwardRef<HTMLSpanElement, ChipProps>(
  ({ className, ...props }, ref) => (
    <span
      ref={ref}
      className={cn(
        "inline-flex items-center font-code text-[length:var(--text-meta)] font-[var(--text-meta-weight)] leading-[var(--text-meta-line)] text-[var(--muted)]",
        className,
      )}
      {...props}
    />
  ),
)
Chip.displayName = "Chip"

export { Chip }
