import { Link } from 'react-router-dom'

import { routePath } from '@/lib/routePolicy'
import { useCapabilities } from '@/lib/useCapabilities'

export type ModelSetup = 'workspace' | 'installation'

export function ModelSetupHint({ setup }: { setup: ModelSetup }) {
  const { hasCapability } = useCapabilities()
  if (setup === 'installation') return <>Ask the installation administrator to set up a model.</>
  if (!hasCapability('manage_workspace')) return <>Ask a workspace admin to set up a model.</>
  return (
    <Link className="font-medium underline" to={routePath('workspaceSettings')}>
      Set up a model in Workspace settings
    </Link>
  )
}
