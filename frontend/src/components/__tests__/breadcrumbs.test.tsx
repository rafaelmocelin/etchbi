import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import { Breadcrumbs } from '@/components/Breadcrumbs'
import { resolveBreadcrumbs } from '@/components/breadcrumbResolver'

describe('resolveBreadcrumbs', () => {
  it('resolves dataset sub-routes to a single dataset crumb', () => {
    expect(
      resolveBreadcrumbs(
        '/datasets/dataset-1/conversations',
        { datasetId: 'dataset-1' },
        { 'dataset-1': 'Orders' },
      ),
    ).toEqual([{ label: 'Orders' }])

    expect(
      resolveBreadcrumbs(
        '/datasets/dataset-1/chat',
        { datasetId: 'dataset-1' },
        { 'dataset-1': 'Orders' },
      ),
    ).toEqual([{ label: 'Orders' }])

    expect(
      resolveBreadcrumbs(
        '/datasets/dataset-1/kept-answers',
        { datasetId: 'dataset-1' },
        { 'dataset-1': 'Orders' },
      ),
    ).toEqual([{ label: 'Orders' }])
  })

  // Found by driving the real UI: Dashboards-list, Pins, and the public share
  // surface rendered the raw dataset UUID because no label was supplied. An
  // opaque id helps nobody — a neutral word is strictly better, and on an
  // anonymous share there is deliberately no Dataset name to resolve at all.
  it('falls back to a neutral word, never a raw id, when the name is unknown', () => {
    expect(
      resolveBreadcrumbs('/datasets/0e412fd0-b99c-4d94-94e7-f3afd0308930/kept-answers', {
        datasetId: '0e412fd0-b99c-4d94-94e7-f3afd0308930',
      }, {}),
    ).toEqual([{ label: 'Dataset' }])

    expect(
      resolveBreadcrumbs(
        '/datasets/0e412fd0-b99c-4d94-94e7-f3afd0308930/reports/dash-1',
        { datasetId: '0e412fd0-b99c-4d94-94e7-f3afd0308930', dashboardId: 'dash-1' },
        {},
      ),
    ).toEqual([{ label: 'Dataset', to: '/datasets' }, { label: 'Reports' }])
  })

  it('resolves dashboard detail to dataset then dashboards', () => {
    expect(
      resolveBreadcrumbs(
        '/datasets/dataset-1/reports/dash-1',
        { datasetId: 'dataset-1', dashboardId: 'dash-1' },
        { 'dataset-1': 'Orders', 'dash-1': 'Revenue Overview' },
      ),
    ).toEqual([
      { label: 'Orders', to: '/datasets' },
      { label: 'Reports' },
    ])
  })

  it('uses the safe Dataset index when a granted Dashboard has no Dataset label', () => {
    expect(
      resolveBreadcrumbs(
        '/datasets/dataset-private/reports/dash-granted',
        { datasetId: 'dataset-private', dashboardId: 'dash-granted' },
        {},
      ),
    ).toEqual([
      { label: 'Dataset', to: '/datasets' },
      { label: 'Reports' },
    ])
  })

  it('resolves connection detail to the connections crumb', () => {
    expect(
      resolveBreadcrumbs(
        '/connections/conn-1',
        { connectionId: 'conn-1' },
        { 'conn-1': 'Warehouse' },
      ),
    ).toEqual([{ label: 'Connections' }])
  })

  it('returns empty breadcrumbs for root and unknown routes', () => {
    expect(resolveBreadcrumbs('/datasets', {}, {})).toEqual([])
    expect(resolveBreadcrumbs('/connections', {}, {})).toEqual([])
    expect(resolveBreadcrumbs('/admin/jobs', {}, {})).toEqual([])
    expect(resolveBreadcrumbs('/unknown', {}, {})).toEqual([])
  })

  // Previously asserted a raw-id fallback. That read as reasonable only because
  // the fixture id ('dataset-1') is human-friendly; against a real UUID the
  // crumb rendered as "0e412fd0-b99c-4d94-94e7-f3afd0308930", which is what
  // driving the real UI actually showed.
  it('never surfaces a raw id when no label match exists', () => {
    expect(
      resolveBreadcrumbs(
        '/datasets/dataset-1/settings',
        { datasetId: 'dataset-1' },
        {},
      ),
    ).toEqual([{ label: 'Dataset' }])
  })
})

describe('Breadcrumbs', () => {
  it('renders links for ancestors and plain text for the last segment', () => {
    render(
      <MemoryRouter initialEntries={['/datasets/dataset-1/reports/dash-1']}>
        <Routes>
          <Route
            path="/datasets/:datasetId/reports/:dashboardId"
            element={<Breadcrumbs labels={{ 'dataset-1': 'Orders' }} />}
          />
        </Routes>
      </MemoryRouter>,
    )

    const datasetLink = screen.getByRole('link', { name: 'Orders' })
    expect(datasetLink).toHaveAttribute('href', '/datasets')
    expect(screen.getByText('Reports')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Reports' })).not.toBeInTheDocument()
  })

  it('can render public-share breadcrumbs without source navigation', () => {
    render(
      <MemoryRouter initialEntries={['/datasets/dataset-1/reports/dash-1']}>
        <Routes>
          <Route
            path="/datasets/:datasetId/reports/:dashboardId"
            element={(
              <Breadcrumbs
                labels={{ 'dataset-1': 'Orders' }}
                disableLinks
              />
            )}
          />
        </Routes>
      </MemoryRouter>,
    )

    expect(screen.getByText('Orders')).toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })
})
