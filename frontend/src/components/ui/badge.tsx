import * as React from "react"
import { cva, type VariantProps } from "class-variance-authority"

import { cn } from "@/lib/utils"

/*
 * Status and meta labels are plain text. Meaning (bad / good / warning) is carried by the text colour
 * and a small square marker; versions, roles and other meta are plain muted text. No border, no fill.
 */
const badgeVariants = cva(
  "inline-flex items-center gap-1.5 text-[length:var(--text-meta)] font-[var(--text-meta-weight)] leading-[var(--text-meta-line)]",
  {
    variants: {
      variant: {
        default: "text-[var(--muted)]",
        secondary: "text-[var(--muted)]",
        outline: "text-[var(--muted)]",
        destructive:
          "text-[var(--negative)] before:inline-block before:size-[7px] before:shrink-0 before:bg-[var(--negative)] before:content-['']",
        warning:
          "text-[var(--warning)] before:inline-block before:size-[7px] before:shrink-0 before:bg-[var(--warning)] before:content-['']",
        positive:
          "text-[var(--positive)] before:inline-block before:size-[7px] before:shrink-0 before:bg-[var(--positive)] before:content-['']",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  }
)

export interface BadgeProps
  extends React.HTMLAttributes<HTMLDivElement>,
    VariantProps<typeof badgeVariants> {}

function Badge({ className, variant, ...props }: BadgeProps) {
  return (
    <div className={cn(badgeVariants({ variant }), className)} {...props} />
  )
}

export { Badge, badgeVariants }
