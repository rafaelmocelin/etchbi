import { Link } from 'react-router-dom'

import { Button } from '@/components/ui/button'

interface IncompleteConfigurationBannerProps {
  canContinue: boolean
  href: string
}

export function IncompleteConfigurationBanner({
  canContinue,
  href,
}: IncompleteConfigurationBannerProps) {
  return (
    <div role="region" aria-label="Configuration incomplete" className="ds-incomplete">
      <div className="ds-incomplete__txt">
        <p className="ds-incomplete__title">This dataset is still being configured</p>
        <p className="ds-incomplete__body">
          {canContinue
            ? 'Finish the remaining questions so Chat and dashboards have a complete semantic layer.'
            : 'Waiting on an admin to finish configuration.'}
        </p>
      </div>
      {canContinue ? (
        <Button asChild>
          <Link to={href}>Continue configuration</Link>
        </Button>
      ) : null}
    </div>
  )
}
