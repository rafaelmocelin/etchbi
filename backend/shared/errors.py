"""Every error maps to a (retry_policy, surface) outcome — no bare Exception."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

__all__ = [
    "RetryPolicy",
    "Surface",
    "ErrorBehavior",
    "EtchBIError",
    "SafetyHarnessError",
    "BreakdownSlotError",
    "PeriodSlotError",
    "ReportBuildRefused",
    "RecordedRefreshFailure",
    "ReadingUpdateFailed",
    "PredicateInjectionError",
    "ParameterInjectionError",
    "BreakdownInjectionError",
    "ModelTransientError",
    "ModelRateLimitError",
    "ModelConfigurationError",
    "ModelRequestRejected",
    "ContextLengthExceeded",
    "WidgetSpecError",
    "PermissionDenied",
    "FileDatasetNotFound",
    "SnapshotConflict",
    "ImportStorageError",
    "ConnectionChanged",
    "ConnectionValidationFailed",
    "ReadOnlyRoleRequired",
    "ConnectionRefused",
    "CustomerConnectionError",
    "StatementTimeout",
    "RowLimitExceeded",
    "CustomerDBQueryError",
    "RelationNotFoundError",
    "PinSafetyRejectedError",
    "PinDataShapeMismatchError",
    "PinNotFoundError",
    "DuplicatePendingInvitation",
    "InvalidInvitationToken",
    "InvitationExpired",
    "InvitationRevoked",
    "InvitationAlreadyAccepted",
    "InvitationEmailAlreadyRegistered",
    "InvitationEmailMismatch",
    "InvitationAlreadyMember",
    "InvalidCredentials",
    "SignInThrottled",
    "OperationNotFoundError",
    "OperationNotUndoableError",
    "OperationStateConflictError",
    "SessionInvalidCode",
    "SessionInvalidError",
    "WorkspaceSwitchDenied",
    "InstallAlreadySetUp",
    "SetupEmailAlreadyRegistered",
]


class RetryPolicy(StrEnum):
    NONE = "none"
    EXPONENTIAL = "exponential"
    RESPECT_RETRY_AFTER = "respect_retry_after"


class Surface(StrEnum):
    NONE = "none"
    BANNER = "banner"
    INLINE = "inline"
    USER = "user"


@dataclass(frozen=True)
class ErrorBehavior:
    retry: RetryPolicy
    surface: Surface


class EtchBIError(Exception):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)

    def user_message(self) -> str:
        """Copy that may be shown to an ordinary user. Provider names stay out."""
        return str(self)


class SafetyHarnessError(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class PeriodSlotError(EtchBIError):
    """A view names a period slot EtchBI does not fill, or a period is invalid.

    The message is written for the model that wrote the SQL (it is handed back
    as a tool error), so it names exactly what to fix.
    """

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class BreakdownSlotError(PeriodSlotError):
    """A view's breakdown declaration or choice is not usable.

    A subclass of `PeriodSlotError` so every place that hands a slot problem
    back to the model, or answers it as a bad request, treats it the same way.
    """

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class PredicateInjectionError(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class ParameterInjectionError(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class BreakdownInjectionError(EtchBIError):
    """View-time grouping-grain swap rejected (ineligible SQL or column)."""

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class ModelTransientError(EtchBIError):
    """Retryable model-transport failure. User copy names EtchBI, not a vendor."""

    USER_MESSAGE = "EtchBI couldn't complete this request. Please try again."
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.EXPONENTIAL, Surface.BANNER)

    def user_message(self) -> str:
        return self.USER_MESSAGE


class ModelRateLimitError(ModelTransientError):
    behavior: ErrorBehavior = ErrorBehavior(
        RetryPolicy.RESPECT_RETRY_AFTER,
        Surface.BANNER,
    )


class ModelConfigurationError(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.BANNER)


class ModelRequestRejected(EtchBIError):
    """The model provider refused the request itself (a non-retryable 4xx).

    Retrying the same request cannot help: the route, key or payload is what the
    provider objects to. The message keeps the provider's own text for logs and
    the trace; `user_message` names EtchBI, not a vendor.
    """

    USER_MESSAGE = (
        "The AI model refused this request, so trying again won't help. "
        "An admin needs to check EtchBI's model settings."
    )
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.BANNER)

    def user_message(self) -> str:
        return self.USER_MESSAGE


class ContextLengthExceeded(EtchBIError):
    """Triggers conversation summarization, not retry."""

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.NONE)


class WidgetSpecError(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class PermissionDenied(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.USER)


class FileDatasetNotFound(EtchBIError):
    """No such managed Dataset in this workspace."""

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class SnapshotConflict(EtchBIError):
    """The reviewed snapshot or one of its dependencies has changed."""

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class ImportStorageError(EtchBIError):
    """A recoverable install or reader configuration problem."""

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class ConnectionChanged(EtchBIError):
    """Credentials changed while a connection was being tested."""

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class ConnectionValidationFailed(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class ReadOnlyRoleRequired(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class CredentialDecryptionFailed(EtchBIError):
    """The stored credential blob could not be decrypted.

    Distinct from `CustomerDBQueryError` on purpose: the customer database was
    never contacted, so attributing this to it makes an unreadable secret look
    like a database fault. It is also *permanent* for a given row — a wrong or
    rotated `KMS_MASTER_KEY`, or a blob written by something other than the
    vault — so it belongs to that connection's own health, not to the transient
    degradation signal, which a forever-failing row would otherwise pin on.
    """

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class ConnectionRefused(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.USER)


class CustomerConnectionError(EtchBIError):
    """A customer database connection was unavailable during query execution."""

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.USER)


class StatementTimeout(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class RowLimitExceeded(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class CustomerDBQueryError(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.USER)


class RelationNotFoundError(EtchBIError):
    """The requested schema/table has no columns in the catalog — either it
    never existed or it was dropped since the caller last listed tables.

    Deliberately distinct from ``CustomerDBQueryError``: that type means the
    query itself failed (timeout, connectivity, a driver error); this means
    the query succeeded and definitively found nothing to preview.
    """

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class PinSafetyRejectedError(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class PinDataShapeMismatchError(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class UnboundWidgetError(PinDataShapeMismatchError):
    """This widget never said which column its values came from.

    A subclass of shape mismatch, because every caller that copes with drift
    should cope with this the same way, but its own type because the remedy is
    different in kind: the columns are all present and the numbers are all
    there — the spec simply does not say which of them it means. Nothing may
    answer that question on the spec's behalf.
    """

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class PinResultEmptyError(EtchBIError):
    """The saved query ran and returned nothing.

    Deliberately not a shape mismatch. An empty result is a *correct* answer to
    a question whose window no longer contains data, and conflating the two made
    every aged-out pin report a widget defect it did not have.
    """

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class PinNotFoundError(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class DuplicatePendingInvitation(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class InvalidInvitationToken(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class InvitationExpired(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class InvitationRevoked(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class InvitationAlreadyAccepted(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class InvitationEmailAlreadyRegistered(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class InvitationEmailMismatch(EtchBIError):
    """UX-004 authenticated acceptance: the signed-in session's email does
    not match the invitation's.

    Deliberately distinct from `InvalidCredentials`: there is no password on
    this path (identity is derived from the session), so a mismatch here
    means "you are signed in as the wrong account for this invitation," not
    "you typed the wrong password."
    """

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class InvitationAlreadyMember(EtchBIError):
    """UX-004 authenticated acceptance: the signed-in User already holds an
    active `workspace_members` row in the invitation's Workspace, from
    before this call.

    Distinct from `InvitationAlreadyAccepted` (this invitation's own token
    was already spent) and from the permissive signed-out acceptance paths
    (`accept_for_existing_user` silently no-ops a pre-existing membership
    rather than raising, matching its existing contract). The UX-004 spec
    names "already a member" as its own actionable frontend state, so the
    authenticated path reports it rather than folding it into silent
    success — a User who is already active in the Workspace has nothing to
    accept.
    """

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class InvalidCredentials(EtchBIError):
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.USER)


class SecondFactorRequired(InvalidCredentials):
    """The password was right; an authenticator or backup code is still needed."""

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)

    def __init__(self) -> None:
        super().__init__("second_factor_required")


class InvalidSecondFactor(InvalidCredentials):
    """A wrong, reused or expired authenticator or backup code."""

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)

    def __init__(self) -> None:
        super().__init__("invalid_second_factor")


class SecondFactorStateConflict(EtchBIError):
    """The account's second factor is not in the state this change needs."""

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class SignInThrottled(EtchBIError):
    """Too many recent password failures for one sign-in identity."""

    behavior: ErrorBehavior = ErrorBehavior(
        RetryPolicy.RESPECT_RETRY_AFTER, Surface.USER
    )

    def __init__(
        self, retry_after_seconds: int, *, authenticator_only: bool = False
    ) -> None:
        self.authenticator_only = authenticator_only
        super().__init__("Too many sign-in attempts. Try again later.")
        self.retry_after_seconds = retry_after_seconds


class SampleDatasetRestriction(EtchBIError):
    """Sample datasets are evaluation-only: no pins, no dashboards."""

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class RecordedRefreshFailure(EtchBIError):
    """The target already recorded this attempt. Leave retry to its owner."""

    behavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class ReportBuildRefused(EtchBIError):
    """The report cannot be written here (for example, on the sample Dataset)."""

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class ReadingUpdateFailed(EtchBIError):
    """The model did not return a rewritten Reading (Update reading, RB-5)."""

    USER_MESSAGE = "Couldn't update the reading; try again."
    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)

    def user_message(self) -> str:
        return self.USER_MESSAGE


class OperationNotFoundError(EtchBIError):
    """The referenced dashboard operation does not exist in this workspace."""

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class OperationNotUndoableError(EtchBIError):
    """The operation is structurally not reversible.

    Raised for failed/noop outcome records, operations already undone, and
    payloads whose op type carries no reversible state.
    """

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class OperationStateConflictError(EtchBIError):
    """The dashboard no longer matches the operation's recorded next state.

    The scoped target (title, layout item, widget override, controls blob,
    or pin title) drifted since the operation was recorded, so undo would
    clobber newer work. Nothing is modified.
    """

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class InstallAlreadySetUp(EtchBIError):
    """First-run setup was asked for an install that already has a human admin."""

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class SetupEmailAlreadyRegistered(EtchBIError):
    """First-run setup named an email that belongs to a different user."""

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)


class SessionInvalidCode(StrEnum):
    """Machine-readable reasons a signed session no longer resolves.

    The client (UX-016) branches on this value, never on `detail` copy.
    """

    SESSION_INVALID = "session_invalid"
    MEMBERSHIP_REVOKED = "membership_revoked"
    WORKSPACE_UNAVAILABLE = "workspace_unavailable"


class SessionInvalidError(EtchBIError):
    """The signed session no longer resolves to a usable actor.

    Deliberately distinct from `PermissionDenied` (403): `PermissionDenied`
    means an ACTIVE member of THIS Workspace attempted something their role
    does not carry — a legitimate, capability-scoped denial. This error means
    the cookie no longer corresponds to a usable session at all — the User
    was deleted, the Workspace disappeared, or membership in the signed
    Workspace was revoked. The caller already believes they are signed in
    (unlike a request with no auth context at all, which the auth middleware
    already rejects at 401 before this ever runs), so 401 with a typed
    `code` is the deliberate choice over reusing 403 or this codebase's
    resource non-enumeration 404 convention: a session failure is a
    different kind of thing than "you don't have this capability" or "this
    resource id doesn't exist/isn't yours," and the client needs to tell them
    apart to run session recovery instead of rendering a page-local denial.
    """

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.USER)

    def __init__(
        self,
        code: SessionInvalidCode,
        message: str,
        *,
        other_workspaces: tuple[dict[str, str], ...] = (),
    ) -> None:
        super().__init__(message)
        self.code = code
        # Plain dicts, not a dataclass import from backend.auth.session_context —
        # this module is generic/low-level and must not import a higher-level
        # auth module (that module already imports THIS one to raise this
        # error, so the reverse import would be circular).
        self.other_workspaces = other_workspaces


class ModelCheckSetupError(EtchBIError):
    """MP-6a: `model-check setup` cannot run against the configured metadata database.

    An operator-facing CLI failure, never shown to a user, so it renders nowhere
    (Surface.NONE) and is not retried.
    """

    behavior = ErrorBehavior(RetryPolicy.NONE, Surface.NONE)


class ModelCheckFixtureError(EtchBIError):
    """MP-6a: the model-check Dataset fixture is missing, malformed or unsafe to write.

    An operator-facing CLI failure, never shown to a user (Surface.NONE).
    """

    behavior = ErrorBehavior(RetryPolicy.NONE, Surface.NONE)


class SampleDataError(EtchBIError):
    """C-4: the sample daily_kpis Connection and Dataset cannot be provisioned.

    An operator-facing failure, never shown to a user (Surface.NONE), not retried.
    """

    behavior = ErrorBehavior(RetryPolicy.NONE, Surface.NONE)


class WorkspaceSwitchDenied(EtchBIError):
    """UX-004: the requested switch-target Workspace does not authorize this
    User.

    Deliberately NOT a `SessionInvalidError`, even though it reuses
    `SessionInvalidCode`'s vocabulary (`membership_revoked`,
    `workspace_unavailable`) for the same underlying facts.
    `SessionInvalidError`'s one app-level handler clears the session cookie
    unconditionally, because that error always means the CURRENT signed
    session itself is dead and must not be replayed. A rejected SWITCH
    attempt means only that the requested *target* is invalid — the
    caller's existing session in its current Workspace is untouched and
    must stay that way, so this type carries its own exception handler
    (`backend/api/app.py`) that never touches the cookie. The switch route
    re-raises a genuine `SessionInvalidError` as-is (never wraps it) when
    the code is `session_invalid` — that means the caller's own User row is
    gone, which is a dead-session fact independent of any switch target and
    the cookie-clearing/global-401 path is exactly right for it.
    """

    behavior: ErrorBehavior = ErrorBehavior(RetryPolicy.NONE, Surface.USER)

    def __init__(self, code: SessionInvalidCode, message: str) -> None:
        super().__init__(message)
        self.code = code
