import { Banner } from '@/components/ui/banner'
import { SectionLabel } from '@/components/ui/section-label'

interface DegradationBannerProps {
  reason: string | null
}

export function DegradationBanner({ reason }: DegradationBannerProps) {
  return (
    <Banner
      role="status"
      aria-live="polite"
      variant="warning"
      className="shell-degradation-banner"
    >
      <SectionLabel className="shell-degradation-label text-[var(--warning)]">
        Degraded
      </SectionLabel>
      <span className="shell-degradation-reason">
        {reason ?? 'The system is degraded. Please retry shortly.'}
      </span>
    </Banner>
  )
}
