import backend.shared.errors as errors_module
from backend.shared.errors import (
    ContextLengthExceeded,
    ErrorBehavior,
    EtchBIError,
    ModelTransientError,
    RetryPolicy,
    Surface,
)


def concrete_etchbi_errors() -> set[type[EtchBIError]]:
    pending = [EtchBIError]
    concrete: set[type[EtchBIError]] = set()

    while pending:
        parent = pending.pop()
        children = parent.__subclasses__()
        pending.extend(children)
        concrete.update(children)

    return concrete


def test_error_taxonomy_exposes_retry_and_surface_contract() -> None:
    assert EtchBIError.behavior == ErrorBehavior(RetryPolicy.NONE, Surface.INLINE)
    assert ModelTransientError.behavior == ErrorBehavior(
        RetryPolicy.EXPONENTIAL,
        Surface.BANNER,
    )
    assert ContextLengthExceeded.behavior == ErrorBehavior(
        RetryPolicy.NONE,
        Surface.NONE,
    )


def test_model_errors_use_etchbi_user_copy() -> None:
    message = ModelTransientError("Opper HTTP 503: vendor detail").user_message()
    assert message == "EtchBI couldn't complete this request. Please try again."
    assert "Opper" not in message
    assert "Bedrock" not in message
    assert "Fireworks" not in message
    assert "Cloudflare" not in message


def test_every_concrete_etchbi_error_declares_behavior() -> None:
    expected_behaviors = {
        "SafetyHarnessError": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "PeriodSlotError": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "BreakdownSlotError": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "ReadingUpdateFailed": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "PredicateInjectionError": ErrorBehavior(
            RetryPolicy.NONE,
            Surface.INLINE,
        ),
        "ParameterInjectionError": ErrorBehavior(
            RetryPolicy.NONE,
            Surface.INLINE,
        ),
        "BreakdownInjectionError": ErrorBehavior(
            RetryPolicy.NONE,
            Surface.INLINE,
        ),
        "ModelTransientError": ErrorBehavior(
            RetryPolicy.EXPONENTIAL,
            Surface.BANNER,
        ),
        "ModelRateLimitError": ErrorBehavior(
            RetryPolicy.RESPECT_RETRY_AFTER,
            Surface.BANNER,
        ),
        "ModelConfigurationError": ErrorBehavior(
            RetryPolicy.NONE,
            Surface.BANNER,
        ),
        "ModelRequestRejected": ErrorBehavior(
            RetryPolicy.NONE,
            Surface.BANNER,
        ),
        "ContextLengthExceeded": ErrorBehavior(RetryPolicy.NONE, Surface.NONE),
        "WidgetSpecError": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "PermissionDenied": ErrorBehavior(RetryPolicy.NONE, Surface.USER),
        "ConnectionChanged": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "FileDatasetNotFound": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "SnapshotConflict": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "ImportStorageError": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "ConnectionValidationFailed": ErrorBehavior(
            RetryPolicy.NONE,
            Surface.INLINE,
        ),
        "ReadOnlyRoleRequired": ErrorBehavior(
            RetryPolicy.NONE,
            Surface.INLINE,
        ),
        # An unreadable credential blob. INLINE, not USER: it belongs beside
        # the connection an operator can fix, and never reaches a share link.
        "CredentialDecryptionFailed": ErrorBehavior(
            RetryPolicy.NONE,
            Surface.INLINE,
        ),
        "ConnectionRefused": ErrorBehavior(RetryPolicy.NONE, Surface.USER),
        "CustomerConnectionError": ErrorBehavior(RetryPolicy.NONE, Surface.USER),
        "StatementTimeout": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "RowLimitExceeded": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "CustomerDBQueryError": ErrorBehavior(RetryPolicy.NONE, Surface.USER),
        # Distinct from CustomerDBQueryError: the query succeeded and
        # definitively found nothing, not a failed query attempt.
        "RelationNotFoundError": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "PinSafetyRejectedError": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "PinDataShapeMismatchError": ErrorBehavior(
            RetryPolicy.NONE,
            Surface.INLINE,
        ),
        # A shape mismatch whose cause is the spec, not the schema: it never
        # declared which column it reads. Retrying cannot help and no amount of
        # looking at the result can answer it, so the tile says so inline.
        "UnboundWidgetError": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "PinResultEmptyError": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "PinNotFoundError": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "DuplicatePendingInvitation": ErrorBehavior(
            RetryPolicy.NONE,
            Surface.INLINE,
        ),
        "InvalidInvitationToken": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "InvitationExpired": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "InvitationRevoked": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "InvitationAlreadyAccepted": ErrorBehavior(
            RetryPolicy.NONE,
            Surface.INLINE,
        ),
        "InvitationEmailAlreadyRegistered": ErrorBehavior(
            RetryPolicy.NONE,
            Surface.INLINE,
        ),
        # UX-004. Field-level, not shell-level: unlike SessionInvalidError,
        # the caller's OWN session is fine — only this specific invitation
        # attempt is rejected, so it renders inline on the accept screen.
        "InvitationEmailMismatch": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "InvitationAlreadyMember": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "InvalidCredentials": ErrorBehavior(RetryPolicy.NONE, Surface.USER),
        # M7-0n. The code step stays on the form that asked for it.
        "SecondFactorRequired": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "InvalidSecondFactor": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "SecondFactorStateConflict": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "SignInThrottled": ErrorBehavior(RetryPolicy.RESPECT_RETRY_AFTER, Surface.USER),
        "SampleDatasetRestriction": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "ReportBuildRefused": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "RecordedRefreshFailure": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "OperationNotFoundError": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "OperationNotUndoableError": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "OperationStateConflictError": ErrorBehavior(
            RetryPolicy.NONE,
            Surface.INLINE,
        ),
        # UX-016. Surface.USER, not INLINE: a dead session is not a field-level
        # problem on the page the user happens to be on — it takes over the
        # whole shell and runs recovery (switch Workspace, or Access revoked).
        # RetryPolicy.NONE because retrying the same request with the same
        # revoked cookie can only fail again.
        "SessionInvalidError": ErrorBehavior(RetryPolicy.NONE, Surface.USER),
        # UX-004. Surface.USER for the same reason as SessionInvalidError:
        # a rejected switch means the account-area switcher needs to show a
        # shell-level denial (not a page-local inline error) even though,
        # unlike SessionInvalidError, the caller's current session and
        # cookie are left completely alone.
        "WorkspaceSwitchDenied": ErrorBehavior(RetryPolicy.NONE, Surface.USER),
        # MP-6a. Operator-facing CLI failures of `model-check`; no user sees them.
        "ModelCheckSetupError": ErrorBehavior(RetryPolicy.NONE, Surface.NONE),
        "ModelCheckFixtureError": ErrorBehavior(RetryPolicy.NONE, Surface.NONE),
        "SampleDataError": ErrorBehavior(RetryPolicy.NONE, Surface.NONE),
        "InstallAlreadySetUp": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
        "SetupEmailAlreadyRegistered": ErrorBehavior(RetryPolicy.NONE, Surface.INLINE),
    }
    concrete_errors = {
        error_class.__name__: error_class for error_class in concrete_etchbi_errors()
    }

    assert errors_module.__doc__ == (
        "Every error maps to a (retry_policy, surface) outcome — no bare Exception."
    )
    assert concrete_errors.keys() == expected_behaviors.keys()

    for error_name, error_class in concrete_errors.items():
        assert "behavior" in error_class.__dict__
        assert isinstance(error_class.behavior, ErrorBehavior)
        assert isinstance(error_class.behavior.retry, RetryPolicy)
        assert isinstance(error_class.behavior.surface, Surface)
        assert error_class.behavior == expected_behaviors[error_name]
