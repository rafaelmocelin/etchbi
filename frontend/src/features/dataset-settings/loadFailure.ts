/**
 * UX-007 Slice C item 2 — one load failure, one identity.
 *
 * The Settings page's load path used to have exactly one named branch (403)
 * and swept everything else — 404, 422, 500, a dropped socket — into a single
 * crimson banner carrying the raw server string, printed ALONGSIDE a second,
 * contradictory "Dataset settings are unavailable." card, under a header that
 * still promised "Schema reference, semantic layer editor, and access
 * configuration for this dataset". Three answers, none of them the same, and
 * no retry anywhere on the load path.
 *
 * These five kinds are the distinctions that change what the reader should
 * DO, and nothing finer:
 *
 * - `forbidden` — ask someone. **Says nothing about whether the dataset
 *   exists**, deliberately: the backend answers 403 to a non-admin for a
 *   never-created id exactly as it does for one they were excluded from
 *   (`evaluate_dataset_access` denies on a `None` join result), so a member
 *   cannot enumerate the workspace's private datasets. Copy that implied
 *   existence would leak the property the backend is protecting.
 * - `missing` — admin-reachable only, by the same construction. Note we do
 *   NOT say "it was deleted": `storage.datasets.get()` carries no
 *   `soft_deleted_at` filter, so a 404 is not evidence of a deletion.
 * - `invalid` — the route declares `dataset_id: uuid.UUID`, so a malformed id
 *   is a FastAPI 422 before any dependency runs. It's the link that's wrong,
 *   not the permission and not the data.
 * - `session` — some backend 401s carry no typed session-invalid `code`, so
 *   `reportTypedSessionInvalidation` returns early and central recovery never
 *   fires. The page has to say it itself.
 * - `retryable` — everything else, and the only kind that gets a Retry.
 *
 * Classification keys on the HTTP status, DUCK-TYPED rather than via
 * `instanceof DatasetSettingsApiError`, so that this module imports nothing.
 * It has to classify rejections it did not construct and that are genuinely
 * not that class: a dropped socket throws a `TypeError` from `fetch`, and a
 * malformed settings payload throws a `TypeError` from inside
 * `applyLoadedDataset`, which runs in the same `try`. Reading the shape covers
 * that whole space uniformly, and keeps the module free of any dependency on
 * one feature's error class.
 *
 * (An earlier version of this comment claimed `instanceof` would break because
 * the page suite mocks `@/features/dataset-settings/api`. That was wrong —
 * `vi.mock` replaces the module for every importer in the graph, so the class
 * identities would still agree. The reason to duck-type is the one above.)
 */

export type LoadFailureKind = 'forbidden' | 'missing' | 'invalid' | 'session' | 'retryable'

export interface LoadFailure {
  kind: LoadFailureKind
  /** Server-supplied text where there is one. Shown for `retryable` only —
   * the other kinds have copy that already says the true thing, and a raw
   * backend string under it would only add noise. */
  message: string
}

const FALLBACK_MESSAGE = 'Unable to load semantic-layer settings.'

/**
 * Only statuses whose meaning we can actually stand behind get a named kind.
 * Anything absent — including the 200 that `readEtag` throws with when the
 * `etag` header is missing — falls through to `retryable`, which is both the
 * honest answer and the one with a recovery action.
 */
const KIND_BY_STATUS: Readonly<Record<number, LoadFailureKind>> = {
  401: 'session',
  403: 'forbidden',
  404: 'missing',
  422: 'invalid',
}

export function classifyLoadFailure(error: unknown): LoadFailure {
  const status = readStatus(error)
  const message = readMessage(error) ?? FALLBACK_MESSAGE
  if (status === null) {
    return { kind: 'retryable', message }
  }
  return { kind: KIND_BY_STATUS[status] ?? 'retryable', message }
}

function readStatus(error: unknown): number | null {
  if (typeof error !== 'object' || error === null || !('status' in error)) {
    return null
  }
  const { status } = error as { status: unknown }
  return typeof status === 'number' ? status : null
}

function readMessage(error: unknown): string | null {
  if (typeof error !== 'object' || error === null || !('message' in error)) {
    return null
  }
  const { message } = error as { message: unknown }
  return typeof message === 'string' && message.length > 0 ? message : null
}
