import type { SectionHeadingWidgetSpec } from "@/lib/widgetSpecs";

interface SectionHeadingProps {
  spec: SectionHeadingWidgetSpec
}

export function SectionHeading({ spec }: SectionHeadingProps) {
  return (
    <section className="widget-section-heading">
      {spec.eyebrow ? <p className="widget-label">{spec.eyebrow}</p> : null}
      <h2>{spec.text}</h2>
    </section>
  );
}
