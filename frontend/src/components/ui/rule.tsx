import * as React from "react"

import { cn } from "@/lib/utils"

export type RuleProps = React.HTMLAttributes<HTMLHRElement>

function Rule({ className, ...props }: RuleProps) {
  return (
    <hr
      aria-orientation="horizontal"
      className={cn("m-0 border-0 border-t border-[var(--rule)]", className)}
      {...props}
    />
  )
}

export { Rule }
