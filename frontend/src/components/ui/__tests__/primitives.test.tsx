import { fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import { Banner } from "../banner"
import { EmptyState } from "../empty-state"
import { StatusDot } from "../status-dot"

describe("editorial UI primitives", () => {
  it("announces negative banners as alerts and other banners as status updates", () => {
    const { rerender } = render(<Banner variant="negative">Could not save</Banner>)

    expect(screen.getByRole("alert")).toHaveTextContent("Could not save")

    rerender(<Banner variant="warning">Data may be stale</Banner>)
    expect(screen.getByRole("status")).toHaveTextContent("Data may be stale")
  })

  it("exposes a named status dot to assistive technology", () => {
    render(<StatusDot status="positive" label="Connected" />)

    expect(screen.getByRole("img", { name: "Connected" })).toBeInTheDocument()
  })

  it("renders an empty state action and lets it be activated", () => {
    const onClick = vi.fn()

    render(
      <EmptyState
        data-testid="empty-state"
        title="No reports yet"
        description="Create a report to get started."
        icon={<span>Icon</span>}
        action={<button onClick={onClick}>Create report</button>}
      />,
    )

    expect(screen.getByRole("heading", { name: "No reports yet", level: 2 })).toBeInTheDocument()
    expect(screen.getByTestId("empty-state")).toContainElement(screen.getByText("Icon"))
    expect(screen.getByText("Icon").parentElement).toHaveAttribute("aria-hidden", "true")
    fireEvent.click(screen.getByRole("button", { name: "Create report" }))
    expect(onClick).toHaveBeenCalledOnce()
  })
})
