import * as React from "react"
import { cva, type VariantProps } from "class-variance-authority"

import { cn } from "@/lib/utils"

const bannerVariants = cva(
  "border-l-[3px] px-4 py-3 text-[length:var(--text-ui)] font-[var(--text-ui-weight)] leading-[var(--text-ui-line)] text-[var(--ink)]",
  {
  variants: {
    variant: {
      positive: "border-l-[var(--positive)] bg-[var(--positive-tint)]",
      negative: "border-l-[var(--negative)] bg-[var(--negative-tint)]",
      warning: "border-l-[var(--warning)] bg-[var(--warning-tint)]",
    },
  },
  defaultVariants: { variant: "warning" },
  },
)

export interface BannerProps
  extends React.HTMLAttributes<HTMLDivElement>,
    VariantProps<typeof bannerVariants> {
  role?: "alert" | "status"
}

function Banner({ className, variant, role, ...props }: BannerProps) {
  return (
    <div
      role={role ?? (variant === "negative" ? "alert" : "status")}
      className={cn(bannerVariants({ variant }), className)}
      {...props}
    />
  )
}

export { Banner, bannerVariants }
