import { useEffect, useState } from 'react'
import {
  AlertTriangle,
  Loader2,
  LayoutGrid,
  MessageSquare,
  Bookmark as PinIcon,
  Table2,
  type LucideIcon,
} from 'lucide-react'

import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import type { ConnectionRemovalImpact, ConnectionSummary } from '@/features/connections/api'
import { ConnectionsApiError, getConnectionRemovalImpact } from '@/features/connections/api'

/**
 * What's being removed. `single` is resolved entirely from the server here —
 * this dialog fetches the real removal-impact for the connection itself
 * rather than accepting a caller-computed blast radius, so the index page
 * and the detail page can never disagree about what depends on a connection.
 * `bulk` is the sample-cleanup case, which by construction only ever
 * contains unused connections (nothing at stake), so it skips the fetch
 * entirely and never needs confirmation beyond a single click.
 */
export type RemoveConnectionTarget =
  | { kind: 'single'; connection: ConnectionSummary }
  | { kind: 'bulk'; connections: ConnectionSummary[] }

interface RemoveConnectionDialogProps {
  /** `null` closes the dialog. */
  target: RemoveConnectionTarget | null
  onOpenChange: (open: boolean) => void
  /** Performs the actual removal(s). Rejecting keeps the dialog open with the error shown. */
  onConfirm: (target: RemoveConnectionTarget) => Promise<void>
}

type ImpactState =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'ready'; impact: ConnectionRemovalImpact }
  | { status: 'error'; message: string }

interface DependentRow {
  count: number
  icon: LucideIcon
  singular: string
  /** What actually happens to this row on removal, when it is not deletion. */
  fate: string | null
}

/**
 * Returns only the noun, correctly pluralised — never the count. The count is
 * rendered separately in its own `<b>` so it picks up tabular-nums; folding it
 * in here renders it twice ("1 1 dataset will be deleted").
 */
function pluralNoun(count: number, singular: string): string {
  return count === 1 ? singular : `${singular}s`
}

/**
 * One row per dependent type that is actually nonzero. Order mirrors the
 * backend's own `ConnectionRemovalImpact.as_payload()` field order, so the
 * dialog reads the same story the audit log and the API response do.
 */
function dependentRows(impact: ConnectionRemovalImpact): DependentRow[] {
  return [
    { count: impact.dataset_count, icon: Table2, singular: 'dataset', fate: null },
    {
      count: impact.conversation_count,
      icon: MessageSquare,
      singular: 'conversation',
      fate: null,
    },
    { count: impact.pin_count, icon: PinIcon, singular: 'pin', fate: null },
    { count: impact.dashboard_count, icon: LayoutGrid, singular: 'dashboard', fate: null },
    // Active jobs are the one row that is NOT deleted by the cascade: `jobs`
    // has no foreign key to Connection, Dataset or Pin, so removal would leave
    // them pointing at something that no longer exists. Saying "deleted" here
    // would be the same kind of inaccuracy — in the opposite direction — that
    // this dialog exists to stop telling.
    {
      count: impact.active_job_count,
      icon: Loader2,
      singular: 'active job',
      fate: 'left without a target',
    },
  ].filter((row) => row.count > 0)
}

/**
 * Turns the small `{reason, dependents}` shape carried on a 409
 * `ConnectionsApiError` into the same `ConnectionRemovalImpact` shape the
 * read-only endpoint returns, so a stale-impact failure can render through
 * the exact same blocked view as a normal open — see the "stale impact"
 * handling in `handleConfirm` below.
 */
function impactFromDependents(
  connectionId: string,
  dependents: NonNullable<ConnectionsApiError['dependents']>,
): ConnectionRemovalImpact {
  return {
    connection_id: connectionId,
    ...dependents,
    has_dependents:
      dependents.dataset_count > 0 ||
      dependents.conversation_count > 0 ||
      dependents.pin_count > 0 ||
      dependents.dashboard_count > 0 ||
      dependents.active_job_count > 0,
  }
}

/**
 * Replaces the old bare "Remove" menu item, which fired immediately with no
 * confirmation and never said what it destroyed — and, once the backend
 * started guarding dependent connections, replaces a dialog that let you
 * type a name and confirm a delete guaranteed to fail with a raw "Request
 * failed with status 409". The confirmation is now entirely server-derived:
 * a connection with any dependents shows their exact counts and offers only
 * cancellation. A dependency-free connection still deletes in one click.
 */
export function RemoveConnectionDialog({
  target,
  onOpenChange,
  onConfirm,
}: RemoveConnectionDialogProps) {
  const [isRemoving, setIsRemoving] = useState(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [impactState, setImpactState] = useState<ImpactState>({ status: 'idle' })
  const [retryNonce, setRetryNonce] = useState(0)

  const isSingle = target !== null && target.kind === 'single'
  const singleConnectionId = isSingle ? target.connection.id : null

  // Fresh local state every time a new target is presented (including
  // re-opening on the same connection after a previous attempt failed), and
  // on every manual retry of a failed impact fetch.
  useEffect(() => {
    setIsRemoving(false)
    setErrorMessage(null)

    if (singleConnectionId === null) {
      setImpactState({ status: 'idle' })
      return
    }

    let ignore = false
    setImpactState({ status: 'loading' })
    getConnectionRemovalImpact(singleConnectionId)
      .then((impact) => {
        if (!ignore) setImpactState({ status: 'ready', impact })
      })
      .catch((error: unknown) => {
        if (!ignore) {
          setImpactState({
            status: 'error',
            message:
              error instanceof Error
                ? error.message
                : 'Could not check what depends on this connection.',
          })
        }
      })
    return () => {
      ignore = true
    }
  }, [singleConnectionId, retryNonce])

  if (target === null) return null

  const isBulk = target.kind === 'bulk'
  const connectionName = isBulk ? null : target.connection.name
  const impact = !isBulk && impactState.status === 'ready' ? impactState.impact : null
  const isBlocked = impact !== null && impact.has_dependents
  const isImpactLoading = !isBulk && impactState.status === 'loading'
  const impactFetchFailed = !isBulk && impactState.status === 'error'
  // Never render counts we don't have, and never treat "we don't know yet"
  // (loading) or "the check itself failed" as "nothing depends on this" —
  // the confirm action is only ever offered once the server has actually
  // said there is nothing to protect.
  const canConfirm = isBulk || (impact !== null && !isBlocked)
  const confirmDisabled = isRemoving || !canConfirm

  async function handleConfirm() {
    if (target === null) return
    setIsRemoving(true)
    setErrorMessage(null)
    try {
      await onConfirm(target)
      onOpenChange(false)
    } catch (error) {
      if (
        target.kind === 'single' &&
        error instanceof ConnectionsApiError &&
        error.status === 409 &&
        error.dependents
      ) {
        // Stale impact: the dialog opened when this connection looked
        // dependency-free, but the DELETE guard's own recheck found
        // dependents. Surface the real reason and refresh the displayed
        // impact from that same failure rather than showing a generic
        // failure and leaving a confirm button that will just fail again.
        setImpactState({
          status: 'ready',
          impact: impactFromDependents(target.connection.id, error.dependents),
        })
        setErrorMessage(error.message)
      } else {
        setErrorMessage(error instanceof Error ? error.message : 'Could not remove the connection.')
      }
      setIsRemoving(false)
    }
  }

  const title = isBulk
    ? `Remove ${target.connections.length} unused sample ${pluralNoun(
        target.connections.length,
        'connection',
      )}?`
    : isBlocked
      ? `Can't remove ${connectionName}`
      : `Remove ${connectionName}?`

  const description = isBulk
    ? 'None of these have a dataset configured on them.'
    : isImpactLoading
      ? 'Checking what depends on this connection…'
      : impactFetchFailed
        ? 'Could not check what depends on this connection.'
        : isBlocked
          ? `${connectionName} can't be removed while other things depend on it — removing it would permanently delete the data below.`
          : 'Nothing depends on this connection, so it can be removed right away.'

  return (
    <Dialog open onOpenChange={(next) => !isRemoving && onOpenChange(next)}>
      <DialogContent className="cxi-dialog-content sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>

        {isBulk ? (
          <div className="cxi-blast cxi-blast--calm">
            <p className="cxi-blast-row">
              <Table2 aria-hidden="true" />
              <span>
                <b>{target.connections.length}</b> unused sample{' '}
                {pluralNoun(target.connections.length, 'connection')} will be removed.
              </span>
            </p>
          </div>
        ) : isImpactLoading ? (
          <p className="cxi-loading" data-testid="connection-removal-impact-loading">
            Checking datasets, conversations, pins, dashboards, and active jobs…
          </p>
        ) : impactFetchFailed && impactState.status === 'error' ? (
          <div className="cxi-blast" data-testid="connection-removal-impact-error">
            <p className="cxi-blast-row">
              <AlertTriangle aria-hidden="true" />
              <span>{impactState.message}</span>
            </p>
            <Button
              variant="ghost"
              size={null}
              type="button"
              className="cxi-btn"
              onClick={() => setRetryNonce((current) => current + 1)}
            >
              Try again
            </Button>
          </div>
        ) : isBlocked && impact ? (
          <div className="cxi-blast" data-testid="connection-removal-blocked">
            {dependentRows(impact).map((row) => (
              <p className="cxi-blast-row" key={row.singular}>
                <row.icon aria-hidden="true" />
                <span>
                  <b>{row.count}</b> {pluralNoun(row.count, row.singular)}
                  {row.fate === null ? '' : ` — ${row.fate}`}
                </span>
              </p>
            ))}
            <p className="cxi-blast-note">
              Decommission unavailable — there&apos;s no way yet to disconnect this source without
              losing the history above. Remove the dependents first, or leave this connection as-is.
            </p>
          </div>
        ) : (
          <div className="cxi-blast cxi-blast--calm">
            <p className="cxi-blast-row">
              <AlertTriangle aria-hidden="true" />
              <span>
                No datasets, conversations, pins, dashboards, or active jobs use this connection.
              </span>
            </p>
          </div>
        )}

        {errorMessage && (
          <p className="cxi-error" role="alert">
            {errorMessage}
          </p>
        )}

        <DialogFooter>
          <Button
            variant="ghost"
            size={null}
            type="button"
            className="cxi-btn"
            disabled={isRemoving}
            onClick={() => onOpenChange(false)}
          >
            Cancel
          </Button>
          {canConfirm && (
            <Button
              variant="ghost"
              size={null}
              type="button"
              className="cxi-btn cxi-btn--danger"
              disabled={confirmDisabled}
              onClick={() => void handleConfirm()}
            >
              {isRemoving
                ? 'Removing…'
                : isBulk
                  ? `Remove ${target.connections.length} connections`
                  : 'Remove connection'}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
