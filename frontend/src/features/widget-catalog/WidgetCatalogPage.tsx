import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { SectionLabel } from '@/components/ui/section-label'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import {
  getWidgetCatalogSamples,
  WidgetCatalogApiError,
} from '@/features/widget-catalog/api'
import { routePath } from '@/lib/routePolicy'
import { WidgetSpecSchema, type WidgetSpec } from '@/lib/widgetSpecs'
import { WidgetRenderer } from '@/widgets/WidgetRenderer'

const PREVIEW_SIZES = [
  { key: 'sm', label: 'SM', className: 'max-w-sm' },
  { key: 'lg', label: 'LG', className: 'max-w-3xl' },
] as const

function titleForWidget(widget: WidgetSpec['widget']): string {
  const label = widget.split('_').join(' ')
  return label.charAt(0).toUpperCase() + label.slice(1)
}

export function WidgetCatalogPage() {
  const [samples, setSamples] = useState<WidgetSpec[]>([])
  const [isLoading, setIsLoading] = useState(true)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [pastedText, setPastedText] = useState('')
  const [pastedSpec, setPastedSpec] = useState<WidgetSpec | null>(null)
  const [pasteError, setPasteError] = useState<string | null>(null)

  async function loadSamples() {
    setIsLoading(true)
    try {
      const loaded = await getWidgetCatalogSamples()
      setSamples(loaded)
      setErrorMessage(null)
    } catch (error) {
      if (error instanceof WidgetCatalogApiError && error.status === 403) {
        setErrorMessage('Widget catalog is restricted to workspace admins.')
      } else {
        setErrorMessage(
          error instanceof Error
            ? error.message
            : 'Unable to load widget catalog.',
        )
      }
    } finally {
      setIsLoading(false)
    }
  }

  useEffect(() => {
    const timeoutId = window.setTimeout(() => {
      void loadSamples()
    }, 0)

    return () => window.clearTimeout(timeoutId)
  }, [])

  function handlePasteSpecChange(value: string) {
    setPastedText(value)

    if (value.trim() === '') {
      setPastedSpec(null)
      setPasteError(null)
      return
    }

    try {
      const parsedJson = JSON.parse(value) as unknown
      const parsedSpec = WidgetSpecSchema.safeParse(parsedJson)

      if (!parsedSpec.success) {
        setPastedSpec(null)
        setPasteError(
          parsedSpec.error.issues
            .map((issue) => {
              const path = issue.path.length > 0 ? `${issue.path.join('.')}: ` : ''
              return `${path}${issue.message}`
            })
            .join('\n'),
        )
        return
      }

      setPastedSpec(parsedSpec.data)
      setPasteError(null)
    } catch (error) {
      setPastedSpec(null)
      setPasteError(
        error instanceof Error ? error.message : 'Invalid JSON payload.',
      )
    }
  }

  return (
    <main
      aria-label="Widget catalog page"
      className="widget-catalog-page min-h-screen bg-paper px-6 py-8 text-ink md:px-10"
    >
      <section className="mx-auto flex max-w-7xl flex-col gap-6">
        <Card className="overflow-hidden border-rule bg-paper">
          <CardHeader className="border-b border-rule bg-paper">
            <SectionLabel>
              Admin diagnostics
            </SectionLabel>
            <CardTitle className="admin-page-title">Widget catalog</CardTitle>
            <CardDescription className="max-w-3xl text-base text-ink-soft">
              Render one vetted sample for every widget type at two preview sizes
              before those specs show up in chat and dashboard surfaces.
            </CardDescription>
            <Link
              to={routePath('connections')}
              className="widget-catalog-back-link"
            >
              Back to connections
            </Link>
          </CardHeader>
          <CardContent className="pt-6">
            {errorMessage ? (
              <div
                className="rounded-none border border-negative bg-raised px-4 py-3 text-sm text-ink"
                role="alert"
              >
                {errorMessage}
              </div>
            ) : null}

            {isLoading ? (
              <div className="rounded-none border border-dashed border-rule bg-raised px-6 py-12 text-center text-ink-soft">
                Loading widget catalog...
              </div>
            ) : (
              <div className="grid gap-5 xl:grid-cols-2">
                {samples.map((sample) => (
                  <Card
                    className="overflow-hidden border-rule bg-paper"
                    key={sample.widget}
                  >
                    <CardHeader className="gap-2 border-b border-rule bg-paper">
                      <p className="widget-catalog-id">
                        {sample.widget}
                      </p>
                      <CardTitle className="admin-section-title">
                        {titleForWidget(sample.widget)}
                      </CardTitle>
                    </CardHeader>
                    <CardContent className="grid gap-5 pt-6">
                      {PREVIEW_SIZES.map((preview) => (
                        <section
                          className="rounded-none border border-rule bg-paper/50 p-4"
                          key={preview.key}
                        >
                          <div className="mb-3 flex items-center justify-between">
                            <h3 className="text-sm font-semibold text-ink">
                              {preview.label}
                            </h3>
                            <span className="widget-catalog-size">
                              {preview.key}
                            </span>
                          </div>
                          <div className={preview.className}>
                            <WidgetRenderer spec={sample} />
                          </div>
                        </section>
                      ))}
                    </CardContent>
                  </Card>
                ))}
              </div>
            )}
          </CardContent>
        </Card>

        <Card className="overflow-hidden border-rule bg-paper">
          <CardHeader className="border-b border-rule bg-paper">
            <SectionLabel>
              Paste spec
            </SectionLabel>
            <CardTitle className="admin-section-title">Validate and preview</CardTitle>
            <CardDescription className="max-w-3xl text-base text-ink-soft">
              Paste any widget JSON payload to validate it against the shared
              Zod schema and preview the rendered result inline.
            </CardDescription>
          </CardHeader>
          <CardContent className="grid gap-6 pt-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
            <label className="grid gap-2" htmlFor="paste-spec-json">
              <span className="text-sm font-medium text-ink">
                Paste spec JSON
              </span>
              <textarea
                className="min-h-80 rounded-none border border-rule bg-raised px-4 py-3 font-code text-sm text-ink outline-none transition focus:border-ink"
                id="paste-spec-json"
                onChange={(event) => handlePasteSpecChange(event.target.value)}
                placeholder='{"widget":"single_number","version":1}'
                value={pastedText}
              />
            </label>

            <div className="grid gap-3">
              <div>
                <p className="text-sm font-medium text-ink">Preview</p>
                <p className="mt-1 text-sm text-ink-soft">
                  Valid specs render below. Invalid specs show parser and schema
                  errors without breaking the page.
                </p>
              </div>

              {pasteError ? (
                <pre
                  className="overflow-x-auto whitespace-pre-wrap rounded-none border border-negative bg-raised px-4 py-3 text-sm text-ink"
                  role="alert"
                >
                  {pasteError}
                </pre>
              ) : null}

              {pastedSpec ? (
                <div className="max-w-3xl rounded-none border border-rule bg-paper/50 p-4">
                  <WidgetRenderer spec={pastedSpec} />
                </div>
              ) : (
                <div className="rounded-none border border-dashed border-rule bg-raised px-6 py-12 text-center text-ink-soft">
                  Paste a widget spec to render a live preview.
                </div>
              )}
            </div>
          </CardContent>
        </Card>
      </section>
    </main>
  )
}
