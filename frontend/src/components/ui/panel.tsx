import * as React from "react"

import { cn } from "@/lib/utils"

export type PanelProps = React.HTMLAttributes<HTMLDivElement>

const Panel = React.forwardRef<HTMLDivElement, PanelProps>(
  ({ className, ...props }, ref) => (
    <div
      ref={ref}
      className={cn(
        "border border-[var(--rule)] bg-[var(--raised)] text-[var(--ink)]",
        className,
      )}
      {...props}
    />
  ),
)
Panel.displayName = "Panel"

export { Panel }
