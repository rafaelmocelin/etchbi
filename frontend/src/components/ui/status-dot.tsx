import * as React from "react"
import { cva, type VariantProps } from "class-variance-authority"

import { cn } from "@/lib/utils"

const statusDotVariants = cva("inline-block size-[7px] shrink-0", {
  variants: {
    status: {
      positive: "bg-[var(--positive)]",
      negative: "bg-[var(--negative)]",
      warning: "bg-[var(--warning)]",
      muted: "bg-[var(--muted)]",
    },
  },
  defaultVariants: { status: "muted" },
})

export interface StatusDotProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof statusDotVariants> {
  label?: string
}

function StatusDot({ className, status, label, ...props }: StatusDotProps) {
  return (
    <span
      aria-label={label}
      aria-hidden={label ? undefined : true}
      role={label ? "img" : undefined}
      className={cn(statusDotVariants({ status }), className)}
      {...props}
    />
  )
}

export { StatusDot, statusDotVariants }
