import type { ProseWidgetSpec } from "@/lib/widgetSpecs";
import { Markdown } from "@/components/Markdown";

export interface ProseProps {
  spec: ProseWidgetSpec;
}

const KIND_LABELS: Record<NonNullable<ProseWidgetSpec["kind"]>, string> = {
  answer: "ANSWER",
  insight: "KEY FINDING",
  anomaly: "ANOMALY",
  summary: "SUMMARY",
};

export function Prose({ spec }: ProseProps) {
  const eyebrow = spec.kind ? KIND_LABELS[spec.kind] : null;

  return (
    <article className="widget-frame space-y-4">
      {eyebrow ? <p className="widget-label">{eyebrow}</p> : null}
      <div className="widget-prose-body">
        <Markdown content={spec.markdown} variant="widget" />
      </div>
      {spec.source && (spec.source.table || spec.source.rows_scanned != null) ? (
        <div className="widget-meta">
          {spec.source.table ? (
            <span>
              based on <code>{spec.source.table}</code>
            </span>
          ) : (
            <span />
          )}
          {spec.source.rows_scanned != null ? (
            <span>{spec.source.rows_scanned.toLocaleString()} rows scanned</span>
          ) : null}
        </div>
      ) : null}
    </article>
  );
}
