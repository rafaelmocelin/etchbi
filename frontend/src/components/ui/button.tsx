import * as React from "react"
import { Slot } from "@radix-ui/react-slot"
import { cva, type VariantProps } from "class-variance-authority"

import { cn } from "@/lib/utils"

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-[var(--radius)] text-sm font-semibold transition-colors disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:size-[14px] [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        default:
          "bg-[var(--ink)] text-[var(--paper)] hover:bg-[var(--ink-soft)]",
        destructive:
          "border border-[var(--negative)] bg-transparent text-[var(--negative)] hover:bg-[var(--highlight)]",
        "destructive-solid":
          "border border-[var(--negative)] bg-[var(--negative)] text-[var(--paper)] hover:opacity-90",
        link: "text-[var(--ink)] underline-offset-4 hover:underline",
        secondary:
          "border border-[var(--ink)] bg-transparent text-[var(--ink)] hover:bg-[var(--highlight)]",
        // Alias of secondary, kept so existing call sites read the same.
        outline:
          "border border-[var(--ink)] bg-transparent text-[var(--ink)] hover:bg-[var(--highlight)]",
        ghost: "text-[var(--ink-soft)] hover:bg-[var(--highlight)] hover:text-[var(--ink)]",
      },
      size: {
        default: "h-10 px-4 py-2",
        sm: "h-9 px-3",
        lg: "h-11 px-8",
        icon: "h-10 w-10",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  }
)

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  asChild?: boolean
}

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : "button"
    return (
      <Comp
        className={cn(buttonVariants({ variant, size, className }))}
        ref={ref}
        {...props}
      />
    )
  }
)
Button.displayName = "Button"

export { Button, buttonVariants }
