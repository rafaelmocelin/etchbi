import { useEffect, useState } from 'react'

import { Badge } from '@/components/ui/badge'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import {
  VersionsApiError,
  getVersions,
  type StalePinInfo,
  type SkillVersionInfo,
  type VersionsResponse,
} from '@/features/versions/api'

export function VersionsPage() {
  const [data, setData] = useState<VersionsResponse | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)

  async function load() {
    setIsLoading(true)
    try {
      const response = await getVersions()
      setData(response)
      setErrorMessage(null)
    } catch (error) {
      if (error instanceof VersionsApiError && error.status === 403) {
        setErrorMessage('You do not have access to version diagnostics.')
      } else {
        setErrorMessage(
          error instanceof Error ? error.message : 'Unable to load versions.',
        )
      }
    } finally {
      setIsLoading(false)
    }
  }

  useEffect(() => {
    const timeoutId = window.setTimeout(() => {
      void load()
    }, 0)
    return () => window.clearTimeout(timeoutId)
  }, [])

  if (isLoading) {
    return (
      <div className="admin-versions admin-state">
        <p className="admin-muted">Loading…</p>
      </div>
    )
  }

  if (errorMessage) {
    return (
      <div className="admin-versions admin-state">
        <p
          role="alert"
          className="admin-error"
        >
          {errorMessage}
        </p>
      </div>
    )
  }

  if (!data) return null

  return (
    <div className="admin-versions">
      <div>
        <h1 className="admin-page-title">
          Versions
        </h1>
        <p className="admin-page-description">
          Current skill versions, widget catalog, and pin staleness.
        </p>
      </div>

      {/* Skills */}
      <Card>
        <CardHeader>
          <CardTitle className="admin-section-title">Skills</CardTitle>
          <CardDescription>Agent skills shipped with this deployment.</CardDescription>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Role</TableHead>
                <TableHead>Current version</TableHead>
                <TableHead>Available versions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.skills.map((skill: SkillVersionInfo) => (
                <TableRow key={skill.role}>
                  <TableCell className="admin-code">
                    {skill.role}
                  </TableCell>
                  <TableCell>
                    <Badge variant="secondary" className="admin-code">
                      v{skill.current_version}
                    </Badge>
                  </TableCell>
                  <TableCell className="admin-muted">
                    {skill.available_versions.map((v) => `v${v}`).join(', ')}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      {/* Widget catalog */}
      <Card>
        <CardHeader>
          <CardTitle className="admin-section-title">
            Widget catalog
            <Badge
              variant="secondary"
              className="admin-catalog-version admin-code"
            >
              {data.widget_catalog.catalog_version}
            </Badge>
          </CardTitle>
          <CardDescription>
            Registered widget types and their current spec versions.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Widget</TableHead>
                <TableHead>Spec version</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.widget_catalog.widgets.map((w) => (
                <TableRow key={`${w.widget}@${w.version}`}>
                  <TableCell className="admin-code">
                    {w.widget}
                  </TableCell>
                  <TableCell>
                    <Badge variant="secondary" className="admin-code">
                      v{w.version}
                    </Badge>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      {/* Staleness panel */}
      <Card>
        <CardHeader>
          <CardTitle className="admin-section-title">Pins on an older skill</CardTitle>
          <CardDescription>
            Pins whose SQL was generated with an older Insight skill. Existing pins are
            immortal — a skill upgrade only affects new chat turns.{' '}
            <span className="admin-muted">
              Datasets are not shown here — the Configurator skill has only one version.
            </span>
          </CardDescription>
        </CardHeader>
        <CardContent>
          <StalenessPanel
            currentVersion={data.current_pin_skill_version}
            stale={data.stale_pins}
          />
        </CardContent>
      </Card>
    </div>
  )
}

function StalenessPanel({
  currentVersion,
  stale,
}: {
  currentVersion: string
  stale: StalePinInfo[]
}) {
  if (stale.length === 0) {
    return (
      <p
        data-testid="all-on-latest"
        className="admin-muted"
      >
        All pins are on the latest skill ({currentVersion}).
      </p>
    )
  }

  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Dataset</TableHead>
          <TableHead>Pin</TableHead>
          <TableHead>Pin skill</TableHead>
          <TableHead>Latest skill</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {stale.map((pin: StalePinInfo) => (
          <TableRow key={pin.pin_id}>
            <TableCell className="admin-muted">
              {pin.dataset_name}
            </TableCell>
            <TableCell className="admin-table-copy">{pin.title}</TableCell>
            <TableCell>
              <Badge
                variant="secondary"
                className="admin-stale-version admin-code"
              >
                {pin.skill_version}
              </Badge>
            </TableCell>
            <TableCell className="admin-muted admin-code">
              {currentVersion}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}
