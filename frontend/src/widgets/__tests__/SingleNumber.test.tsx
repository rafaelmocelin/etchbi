import { render, screen } from "@testing-library/react";

import { WidgetRenderer } from "@/widgets/WidgetRenderer";
import { stripGridTemplate } from "@/widgets/cardStrip";

function card(over: Record<string, unknown> = {}) {
  return {
    widget: "single_number",
    version: 1,
    eyebrow: "Metric",
    label: "Revenue · August 2026",
    value: "$4,942,150.43",
    value_key: "revenue",
    format: "currency",
    comparison: {
      direction: "up",
      delta: "+29.1%",
      label: "July",
      baseline_key: "july_revenue",
      baseline: 3828691.37,
    },
    ...over,
  };
}

describe("SingleNumber as a card read at a glance", () => {
  it("keeps the same percentage as the imported source, including after filtering", () => {
    const props = { comparison: null, format: "percent", value: "3.13%" };
    const { rerender } = render(<WidgetRenderer spec={card(props)} />);
    expect(screen.getByText("3.1%")).toHaveAttribute("title", "3.13%");
    rerender(<WidgetRenderer spec={card({ ...props, source_values: true })} />);
    expect(screen.getByText("3.13%")).toHaveAttribute("title", "3.13%");
    rerender(<WidgetRenderer spec={card({ ...props, source_values: true, value: "0.02%" })} />);
    expect(screen.getByText("0.02%")).toBeInTheDocument();
  });

  it("shows the compact value, the change and what it is compared with", () => {
    render(<WidgetRenderer spec={card()} />);

    const value = screen.getByText("$4.94M");
    expect(value).toHaveAttribute("title", "$4,942,150.43");
    expect(screen.getByTestId("single-number-change")).toHaveTextContent(
      "+$1.11M (+29.1%)",
    );
    expect(screen.getByTestId("single-number-versus")).toHaveTextContent(
      "vs July $3.83M",
    );
    expect(screen.queryByText("vs previous")).not.toBeInTheDocument();
    expect(screen.queryByText("$4,942,150.43")).not.toBeInTheDocument();
  });

  it("draws no eyebrow but keeps the card's own title", () => {
    render(<WidgetRenderer spec={card()} />);

    expect(screen.queryByText("Metric")).not.toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Revenue · August 2026" }),
    ).toBeInTheDocument();
  });

  it("colours a good change positive and a bad one negative", () => {
    const { rerender } = render(<WidgetRenderer spec={card()} />);
    expect(screen.getByTestId("single-number-change")).toHaveStyle({
      color: "var(--positive)",
    });

    rerender(
      <WidgetRenderer
        spec={card({
          value: "$319,200",
          comparison: {
            direction: "down",
            delta: "-50.3%",
            label: "August 1-4",
            baseline_key: "prior",
            baseline: 642400,
          },
        })}
      />,
    );
    expect(screen.getByTestId("single-number-change")).toHaveStyle({
      color: "var(--negative)",
    });
    expect(screen.getByTestId("single-number-change")).toHaveTextContent(
      "-$323K (-50.3%)",
    );
    expect(screen.getByTestId("single-number-versus")).toHaveTextContent(
      "vs August 1-4 $642K",
    );
  });

  it("states a rate's change in points, with no relative part", () => {
    render(
      <WidgetRenderer
        spec={card({
          label: "Deposits per click",
          value: "10.4%",
          format: "percent",
          comparison: {
            direction: "up",
            delta: "+2.8 pts",
            label: "July",
            baseline_key: "prior",
            baseline: 0.0753,
          },
        })}
      />,
    );

    expect(screen.getByText("10.4%")).toBeInTheDocument();
    expect(screen.getByTestId("single-number-change")).toHaveTextContent(
      /^\+2\.9 pts$/,
    );
    expect(screen.getByTestId("single-number-versus")).toHaveTextContent(
      "vs July 7.5%",
    );
  });

  it("leaves out the relative change against a zero baseline", () => {
    render(
      <WidgetRenderer
        spec={card({
          value: "120",
          value_key: "orders",
          format: "number",
          comparison: { direction: "up", delta: "+120", label: "July", baseline_key: "prior", baseline: 0 },
        })}
      />,
    );

    expect(screen.getByTestId("single-number-change")).toHaveTextContent(/^\+120$/);
    expect(screen.getByTestId("single-number-versus")).toHaveTextContent(
      "vs July 0",
    );
  });

  it("handles a negative value", () => {
    render(
      <WidgetRenderer
        spec={card({
          value: "-$12,000",
          comparison: { direction: "down", delta: "-20%", label: "July", baseline_key: "prior", baseline: -10000 },
        })}
      />,
    );

    expect(screen.getByText("-$12K")).toBeInTheDocument();
    expect(screen.getByTestId("single-number-change")).toHaveTextContent(
      "-$2,000 (-20.0%)",
    );
  });

  it("does not say vs twice when the label already does", () => {
    render(
      <WidgetRenderer
        spec={card({
          comparison: {
            direction: "up",
            delta: "+29.1%",
            label: "vs. previous 30 days",
            baseline_key: "prior",
            baseline: 3828691.37,
          },
        })}
      />,
    );

    expect(screen.getByTestId("single-number-versus")).toHaveTextContent(
      "vs. previous 30 days $3.83M",
    );
  });

  it("draws an older spec, with no baseline, as it always did", () => {
    render(
      <WidgetRenderer
        spec={card({
          comparison: {
            direction: "up",
            delta: "+29.1%",
            label: "vs previous",
            baseline_key: "july_revenue",
          },
        })}
      />,
    );

    expect(screen.getByText("$4.94M")).toBeInTheDocument();
    expect(screen.getByText("+29.1%")).toBeInTheDocument();
    expect(screen.getByText("vs previous")).toBeInTheDocument();
    expect(screen.queryByTestId("single-number-change")).not.toBeInTheDocument();
  });

  it("draws a card with no comparison as just the value", () => {
    render(<WidgetRenderer spec={card({ comparison: undefined })} />);

    expect(screen.getByText("$4.94M")).toBeInTheDocument();
    expect(screen.queryByTestId("single-number-change")).not.toBeInTheDocument();
  });

  it("leaves the title to the tile when the title is suppressed", () => {
    render(<WidgetRenderer spec={card()} suppressTitle />);

    expect(screen.queryByRole("heading")).not.toBeInTheDocument();
    expect(screen.getByText("$4.94M")).toBeInTheDocument();
  });

  describe("as a strip of cards", () => {
    const strip = () =>
      card({
        label: "Revenue",
        cards: [
          { label: "Sessions", value: "106,152", value_key: "sessions", format: "number" },
          {
            label: "Deposit rate",
            value: "10.4%",
            value_key: "deposit_rate",
            format: "percent",
            comparison: {
              direction: "up",
              delta: "+2.9 pts",
              label: "July",
              baseline_key: "july_deposit_rate",
              baseline: 0.075,
            },
          },
        ],
      });

    it("draws one card per measure, each under its own name", () => {
      render(<WidgetRenderer spec={strip()} />);

      expect(screen.getByTestId("single-number-strip")).toBeInTheDocument();
      expect(
        screen.getAllByTestId("single-number-label").map((node) => node.textContent),
      ).toEqual(["Revenue", "Sessions", "Deposit rate"]);
      expect(screen.getByText("$4.94M")).toBeInTheDocument();
      expect(screen.getByText("106K")).toHaveAttribute("title", "106,152");
      expect(screen.getByText("10.4%")).toBeInTheDocument();
    });

    it("compares each card that carries a comparison", () => {
      render(<WidgetRenderer spec={strip()} />);

      const changes = screen
        .getAllByTestId("single-number-change")
        .map((node) => node.textContent);
      expect(changes).toEqual(["+$1.11M (+29.1%)", "+2.9 pts"]);
    });

    it("draws every later card's own change and what it was compared with", () => {
      render(<WidgetRenderer spec={strip()} />);

      const versus = screen
        .getAllByTestId("single-number-versus")
        .map((node) => node.textContent);
      expect(versus).toEqual(["vs July $3.83M", "vs July 7.5%"]);
    });

    it("draws the headline card's value in its own, larger size class", () => {
      render(<WidgetRenderer spec={strip()} />);

      // The size itself is a CSS clamp over the card's width (cardStrip.test.ts);
      // jsdom drops container query units, so the variant is what is checked.
      const variant = (text: string) => screen.getByText(text).getAttribute("data-variant");
      expect(variant("$4.94M")).toBe("strip");
      expect(variant("106K")).toBe("stripMore");
      expect(variant("10.4%")).toBe("stripMore");
    });

    it("lays cards in one row while they fit, wrapping below a minimum width", () => {
      render(<WidgetRenderer spec={strip()} />);

      expect(screen.getByTestId("single-number-strip").style.gridTemplateColumns).toBe(
        stripGridTemplate(),
      );
    });

    it("keeps each card's name when the tile carries the title", () => {
      render(<WidgetRenderer spec={strip()} suppressTitle />);

      expect(
        screen.getAllByTestId("single-number-label").map((node) => node.textContent),
      ).toEqual(["Revenue", "Sessions", "Deposit rate"]);
    });

    it("draws a card with no strip exactly as before", () => {
      render(<WidgetRenderer spec={card()} />);

      expect(screen.queryByTestId("single-number-strip")).not.toBeInTheDocument();
    });
  });

  it("reads a points card in points, with its change in points", () => {
    render(
      <WidgetRenderer
        spec={card({
          label: "Conversion gap",
          value: "-7.8 pts",
          value_key: "gap",
          format: "points",
          comparison: {
            direction: "down",
            delta: "-4.3 pts",
            label: "July",
            baseline_key: "july_gap",
            baseline: -0.035,
          },
        })}
      />,
    );

    expect(screen.getByText("-7.8 pts")).toBeInTheDocument();
    expect(screen.getByTestId("single-number-change")).toHaveTextContent(/^-4\.3 pts$/);
    expect(screen.getByTestId("single-number-versus")).toHaveTextContent("vs July -3.5 pts");
  });
});
