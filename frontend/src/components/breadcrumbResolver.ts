export interface BreadcrumbItem {
  label: string
  to?: string
}

type BreadcrumbParams = Record<string, string | undefined>
type BreadcrumbLabels = Record<string, string | undefined>

/**
 * Falls back to a neutral word rather than the raw id.
 *
 * Found by driving the real UI: an unlabelled crumb rendered a bare dataset
 * UUID on Dashboards-list, Pins, and the public share surface. An opaque id
 * tells a user nothing, and on an anonymous share there is deliberately no
 * Dataset name to resolve — UX-005 keeps the public page off the Dataset
 * summary entirely — so an id is the ONLY thing that could ever appear there.
 * Callers that do know the name pass it via `labels`.
 */
function labelFor(id: string | undefined, labels: BreadcrumbLabels): string {
  if (!id) {
    return ''
  }
  return labels[id] ?? 'Dataset'
}

function isDatasetChat(pathname: string): boolean {
  return /^\/datasets\/[^/]+\/(?:chat|conversations)(?:\/[^/]+)?$/.test(pathname)
}

function isDatasetPins(pathname: string): boolean {
  return /^\/datasets\/[^/]+\/(kept-answers|pins)$/.test(pathname)
}

function isDatasetSettings(pathname: string): boolean {
  return /^\/datasets\/[^/]+\/settings$/.test(pathname)
}

function isDatasetDashboards(pathname: string): boolean {
  return /^\/datasets\/[^/]+\/(reports|dashboards)$/.test(pathname)
}

function isDashboardDetail(pathname: string): boolean {
  return /^\/datasets\/[^/]+\/(reports|dashboards)\/[^/]+$/.test(pathname)
}

function isConnectionDetail(pathname: string): boolean {
  return /^\/connections\/[^/]+$/.test(pathname)
}

export function resolveBreadcrumbs(
  pathname: string,
  params: BreadcrumbParams,
  labels: BreadcrumbLabels,
): BreadcrumbItem[] {
  if (
    pathname === '/datasets'
    || pathname === '/connections'
    || pathname.startsWith('/admin/')
  ) {
    return []
  }

  if (
    isDatasetChat(pathname)
    || isDatasetPins(pathname)
    || isDatasetSettings(pathname)
    || isDatasetDashboards(pathname)
  ) {
    return [{ label: labelFor(params.datasetId, labels) }]
  }

  if (isDashboardDetail(pathname) && params.datasetId) {
    return [
      {
        label: labelFor(params.datasetId, labels),
        to: '/datasets',
      },
      { label: 'Reports' },
    ]
  }

  if (isConnectionDetail(pathname)) {
    return [{ label: 'Connections' }]
  }

  return []
}
