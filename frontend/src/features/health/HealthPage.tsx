import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'

const SEMANTIC_ROLES = [
  { token: '--paper', label: 'Page background' },
  { token: '--raised', label: 'Inputs and floating surfaces' },
  { token: '--highlight', label: 'Selected and hovered surfaces' },
  { token: '--ink', label: 'Primary text and structural rules' },
  { token: '--ink-soft', label: 'Secondary text' },
  { token: '--muted', label: 'Metadata and captions' },
  { token: '--rule', label: 'Soft dividers and borders' },
  { token: '--positive', label: 'Good changes and success states' },
  { token: '--negative', label: 'Errors and failed states' },
  { token: '--warning', label: 'Warning states' },
  { token: '--focus', label: 'Keyboard focus ring' },
] as const

const FONT_WEIGHTS = [
  { weight: 400, label: 'Regular 400' },
  { weight: 500, label: 'Medium 500' },
  { weight: 600, label: 'SemiBold 600' },
  { weight: 700, label: 'Bold 700' },
  { weight: 800, label: 'ExtraBold 800' },
] as const

export function HealthPage() {
  return (
    <main aria-label="Health page" className="health-page min-h-screen p-8">
      <h1>Design token smoke page</h1>

      <Card className="health-card mb-12 border-rule bg-paper" data-testid="token-card">
        <CardHeader><CardTitle>Token-backed card</CardTitle></CardHeader>
        <CardContent>
          <p className="text-ink-soft">This card proves shadcn primitives read the editorial design tokens.</p>
        </CardContent>
      </Card>

      <section aria-label="Color swatches">
        <h2>Semantic roles</h2>
        <div className="health-swatches">
          {SEMANTIC_ROLES.map(({ token, label }) => (
            <div key={token} className="health-swatch" data-testid={`swatch-${token}`}>
              <div className="health-swatch-color" style={{ background: `var(${token})` }} />
              <div className="health-swatch-labels">
                <p className="health-token-name">{token}</p>
                <p className="health-token-description">{label}</p>
              </div>
            </div>
          ))}
        </div>
      </section>

      <section aria-label="Typography sample">
        <h2>Libre Franklin</h2>
        <div className="health-type-samples">
          {FONT_WEIGHTS.map(({ weight, label }) => (
            <p key={weight} className="health-type-sample" data-weight={weight}>{label} — The quick brown fox</p>
          ))}
        </div>
      </section>

      <section aria-label="Components">
        <h2>shadcn/ui</h2>
        <div className="health-components">
          <Button>Primary button</Button>
          <Button variant="outline">Outline</Button>
          <Button variant="ghost">Ghost</Button>
          <Button variant="secondary">Secondary</Button>
        </div>
      </section>
    </main>
  )
}
