import { Link } from 'react-router-dom'

import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import type { ConnectionSummary } from '@/features/configurator/api'
import {
  connectionUnusableReason,
  datasetsBuiltHereLabel,
  isConnectionUsable,
  readySourceSummary,
} from '@/features/configurator/connectionPicker'
import { CheckIcon } from '@/features/configurator/components/icons'
import { DATABASE_CHOICES, engineLabel } from '@/features/connections/connectionEngine'
import { fileImportPath } from '@/features/imports/importModel'
import { routePath } from '@/lib/routePolicy'

interface Step1ConnectionProps {
  connections: ConnectionSummary[]
  errorMessage: string | null
  isLoading: boolean
  selectedConnectionId: string | null
  onSelect: (connectionId: string) => void
}

function SourceCard({
  connection,
  isSelected,
  onSelect,
}: {
  connection: ConnectionSummary
  isSelected: boolean
  onSelect: (connectionId: string) => void
}) {
  const usable = isConnectionUsable(connection)

  if (!usable) {
    return (
      <div className="cf-drv" data-disabled="1">
        <div className="cf-extracted-96">
          <span className="cf-badge cf-extracted-97">{engineLabel(connection.engine)}</span>
          <span className="cf-extracted-98">{connection.name}</span>
        </div>
        <span className="cf-extracted-99">
          <span className="cf-extracted-100" />
          {connectionUnusableReason(connection)}
        </span>
      </div>
    )
  }

  return (
    <button
      aria-label={`Select ${connection.name}`}
      aria-pressed={isSelected}
      className="cf-drv"
      data-on={isSelected ? '1' : '0'}
      onClick={() => onSelect(connection.id)}
      type="button"
    >
      <div className="cf-extracted-101">
        <span className="cf-badge">{engineLabel(connection.engine)}</span>
        <span className="cf-extracted-102">{connection.name}</span>
        <div className="cf-extracted-103" />
        {isSelected ? (
          <span className="cf-extracted-104">
            <CheckIcon size={10} strokeWidth={3} />
          </span>
        ) : null}
      </div>
      <span className="cf-mono cf-extracted-105">
        {connection.host}:{connection.port} / {connection.database_name}
      </span>
      <span className="cf-extracted-106">{datasetsBuiltHereLabel(connection.dataset_count)}</span>
    </button>
  )
}

export function Step1Connection({
  connections,
  errorMessage,
  isLoading,
  selectedConnectionId,
  onSelect,
}: Step1ConnectionProps) {
  return (
    <div className="space-y-6">
      <section aria-label="Existing database connections" className="space-y-3">
        <h2 className="text-[length:var(--text-title)] font-bold">Use an existing database connection</h2>
        {isLoading ? (
          <p role="status" className="text-sm text-[var(--muted)]">Loading connections…</p>
        ) : errorMessage ? (
          <Banner variant="negative">
            <strong>Unable to load connections</strong>
            <p>{errorMessage}</p>
          </Banner>
        ) : (
          <p className="text-sm text-[var(--muted)]">{readySourceSummary(connections)}</p>
        )}
        <div className="cf-source-grid">
          {connections.map((connection) => (
            <SourceCard
              connection={connection}
              isSelected={connection.id === selectedConnectionId}
              key={connection.id}
              onSelect={onSelect}
            />
          ))}
        </div>
      </section>

      <div className="divide-y divide-[var(--rule)] border-y border-[var(--rule)]">
        <div className="flex flex-wrap items-center justify-between gap-3 py-4">
          <div>
            <h2 className="text-[length:var(--text-title)] font-bold">Connect a database</h2>
            <p className="mt-1 text-sm text-[var(--muted)]">
              Use read-only credentials for {DATABASE_CHOICES} to query live data.
            </p>
          </div>
          <Button asChild variant="secondary">
            <Link to={routePath('connectionNew')}>Add a connection</Link>
          </Button>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 py-4">
          <div>
            <h2 className="text-[length:var(--text-title)] font-bold">Use a file snapshot</h2>
            <p className="mt-1 text-sm text-[var(--muted)]">
              Preview an approved export, worksheet or PDF before creating a dataset.
            </p>
          </div>
          <Button asChild variant="secondary">
            <Link to={fileImportPath()}>Import a file</Link>
          </Button>
        </div>
      </div>
    </div>
  )
}
