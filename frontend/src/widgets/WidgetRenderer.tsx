import { Component, type ErrorInfo, type ReactNode } from "react"

import { Banner } from "@/components/ui/banner"
import { PivotTable } from "@/widgets/PivotTable"
import { RankedBreakdown } from "@/widgets/RankedBreakdown"
import { Prose } from "@/widgets/Prose"
import { SectionHeading } from "@/widgets/SectionHeading"
import { SingleNumber } from "@/widgets/SingleNumber"
import { Tabular } from "@/widgets/Tabular"
import { TimeTrend } from "@/widgets/TimeTrend"
import { degradeWidgetSpec } from "@/widgets/degradeToResultTable"
import { WidgetSpecSchema, type WidgetSpec } from "@/lib/widgetSpecs"
import { fillMissingFormats } from "@/widgets/fillMissingFormats"
import { widgetCaption, widgetNote } from "@/widgets/widgetCaption"

export interface WidgetRendererProps {
  spec: unknown
  /** SQL result rows for never-blank table fallback when the spec will not parse/render. */
  rows?: Record<string, unknown>[] | null
  /** Optional question text used as a table title on degrade. */
  question?: string
  /**
   * Suppress the widget body's own title/label headline. Set on dashboard
   * tiles, where the single tile headline is rendered in the card header
   * (ADR 0010) — the widget body must not restate it.
   */
  suppressTitle?: boolean
  /** Edit-mode table column reorder. Ignored for other widget kinds. */
  onReorderColumns?: (orderedKeys: string[]) => void
  /**
   * Leave the widget's caption out. A report view carries its caption in the
   * view's info popover instead of under the visual (AV-7); chat answers and
   * Kept Answers keep it inline.
   */
  hideCaption?: boolean
  /** Context for a saved note, separate from the author's words. */
  noteLabel?: string
}

interface WidgetErrorBoundaryProps {
  children: ReactNode
  fallback: ReactNode
}

interface WidgetErrorBoundaryState {
  hasError: boolean
}

class WidgetErrorBoundary extends Component<
  WidgetErrorBoundaryProps,
  WidgetErrorBoundaryState
> {
  override state: WidgetErrorBoundaryState = {
    hasError: false,
  }

  static getDerivedStateFromError() {
    return { hasError: true }
  }

  override componentDidCatch(error: Error, errorInfo: ErrorInfo) {
    console.error("Widget renderer failed", error, errorInfo)
  }

  override render() {
    if (this.state.hasError) {
      return this.props.fallback
    }

    return this.props.children
  }
}

function renderWidget(
  spec: WidgetSpec,
  suppressTitle?: boolean,
  onReorderColumns?: (orderedKeys: string[]) => void,
) {
  switch (spec.widget) {
    case "prose":
      return <Prose spec={spec} />
    case "section_heading":
      return <SectionHeading spec={spec} />
    case "single_number":
      return <SingleNumber spec={spec} suppressTitle={suppressTitle} />
    case "time_trend":
      return <TimeTrend spec={spec} suppressTitle={suppressTitle} />
    case "ranked_breakdown":
      return <RankedBreakdown spec={spec} suppressTitle={suppressTitle} />
    case "tabular":
      return (
        <Tabular
          spec={spec}
          suppressTitle={suppressTitle}
          onReorderColumns={onReorderColumns}
        />
      )
    case "pivot_table":
      return <PivotTable spec={spec} suppressTitle={suppressTitle} />
  }
}

function renderDegradedTable(
  input: Pick<
    WidgetRendererProps,
    "spec" | "rows" | "question" | "suppressTitle" | "onReorderColumns"
  >,
) {
  const degraded = degradeWidgetSpec({
    spec: input.spec,
    rows: input.rows,
    question: input.question,
  })
  if (!degraded || degraded.widget !== "tabular") {
    return null
  }
  return renderWidget(degraded, input.suppressTitle, input.onReorderColumns)
}

export function WidgetRenderer({
  spec,
  rows,
  question,
  suppressTitle,
  onReorderColumns,
  hideCaption = false,
  noteLabel,
}: WidgetRendererProps) {
  const parsedSpec = WidgetSpecSchema.safeParse(fillMissingFormats(spec))

  if (!parsedSpec.success) {
    const degraded = renderDegradedTable({
      spec,
      rows,
      question,
      suppressTitle,
      onReorderColumns,
    })
    if (degraded) {
      return degraded
    }
    return (
      <Banner role="alert" variant="negative">
        Invalid widget specification.
      </Banner>
    )
  }

  const degradedFallback = renderDegradedTable({
    spec,
    rows,
    question,
    suppressTitle,
    onReorderColumns,
  })

  const widget = (
    <WidgetErrorBoundary
      fallback={
        degradedFallback ?? (
          <Banner role="alert" variant="negative">
            Unable to render widget.
          </Banner>
        )
      }
    >
      {renderWidget(parsedSpec.data, suppressTitle, onReorderColumns)}
    </WidgetErrorBoundary>
  )

  const caption = hideCaption ? null : widgetCaption(parsedSpec.data)
  // The model's note belongs to the visual, so (unlike the caption) a report
  // tile keeps it.
  const note = widgetNote(parsedSpec.data)
  if (caption === null && note === null) {
    return widget
  }
  // A fragment, so a widget with neither keeps exactly the layout it had. The
  // caption is what EtchBI could not draw of the request.
  return (
    <>
      {widget}
      {note !== null ? (
        <p className="widget-note" data-testid="widget-note">
          {noteLabel && (
            <>
              <span className="widget-note__label">{noteLabel}</span> ·{" "}
            </>
          )}
          {note}
        </p>
      ) : null}
      {caption !== null ? (
        <p className="widget-caption" data-testid="widget-caption">
          {caption}
        </p>
      ) : null}
    </>
  )
}
