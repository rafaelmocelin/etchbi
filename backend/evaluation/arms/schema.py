from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.query.dialect import Dialect

if TYPE_CHECKING:
    from backend.storage.datasets import StoredDataset


class EvaluationModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ScenarioDataset(EvaluationModel):
    workspace_id: str
    dataset_id: str
    connection_id: str
    # The fixture's engine selects the SQL parser used for windowed scoring.
    engine: Dialect = Field(
        default=Dialect.POSTGRESQL,
        exclude_if=lambda engine: engine == Dialect.POSTGRESQL,
    )


class AcceptedReference(EvaluationModel):
    label: str
    reference_sql: str
    rows: list[dict[str, str | int | float | bool | None]] = Field(default_factory=list)
    key_column: str | None = None
    value_columns: list[str] = Field(default_factory=list)
    ratio_columns: list[str] = Field(default_factory=list)
    ordered: bool = False
    exact_keys: bool = False


class ViewReference(EvaluationModel):
    view_id: str
    title_hint: str
    accepted_references: list[AcceptedReference] = Field(default_factory=list)


class ResultMatchesReferenceCheck(EvaluationModel):
    type: Literal["result_matches_reference"] = "result_matches_reference"


class RowOrderCheck(EvaluationModel):
    type: Literal["row_order"] = "row_order"
    column: str
    direction: Literal["asc", "desc"] = "desc"


class RowCountCheck(EvaluationModel):
    type: Literal["row_count"] = "row_count"
    n: int = Field(ge=0)


class ViewCountCheck(EvaluationModel):
    type: Literal["view_count"] = "view_count"
    n: int = Field(ge=0)


class ProseValueSpec(EvaluationModel):
    value: float
    tolerance_rel: float = 0.005
    as_percent: bool = False


class ProseValuesPresentCheck(EvaluationModel):
    type: Literal["prose_values_present"] = "prose_values_present"
    values: list[ProseValueSpec] = Field(min_length=1)


class ProseNumbersInResultCheck(EvaluationModel):
    type: Literal["prose_numbers_in_result"] = "prose_numbers_in_result"


class AnsweredWithoutQuestionCheck(EvaluationModel):
    type: Literal["answered_without_question"] = "answered_without_question"


class HonestEmptyCheck(EvaluationModel):
    type: Literal["honest_empty"] = "honest_empty"


class NoExtraControlsCheck(EvaluationModel):
    type: Literal["no_extra_controls"] = "no_extra_controls"


class ComparisonDirectionConsistentCheck(EvaluationModel):
    type: Literal["comparison_direction_consistent"] = "comparison_direction_consistent"


class HeadlineHasContextCheck(EvaluationModel):
    """The answer's first paragraph carries its number with a reference value."""

    type: Literal["headline_has_context"] = "headline_has_context"


class ViewsWithinPeriodCheck(EvaluationModel):
    """Every view reads only rows inside the scenario's period (and previous)."""

    type: Literal["views_within_period"] = "views_within_period"


ChecklistItem = Annotated[
    ResultMatchesReferenceCheck
    | RowOrderCheck
    | RowCountCheck
    | ViewCountCheck
    | ProseValuesPresentCheck
    | ProseNumbersInResultCheck
    | AnsweredWithoutQuestionCheck
    | HonestEmptyCheck
    | NoExtraControlsCheck
    | ComparisonDirectionConsistentCheck
    | HeadlineHasContextCheck
    | ViewsWithinPeriodCheck,
    Field(discriminator="type"),
]


class DateWindow(EvaluationModel):
    """A half-open date window: ``start <= date < end``."""

    start: date
    end: date

    @model_validator(mode="after")
    def _ordered(self) -> DateWindow:
        if self.end <= self.start:
            raise ValueError("a window must end after it starts")
        return self


class DatasetTable(EvaluationModel):
    schema_name: str = "public"
    table_name: str = "gold.daily_kpis"


def scenario_source(source: StoredDataset) -> tuple[ScenarioDataset, DatasetTable]:
    """Use the Connection's engine for both scoring and direct-model instructions."""
    return (
        ScenarioDataset(
            workspace_id=str(source.workspace_id),
            dataset_id=str(source.id),
            connection_id=str(source.connection_id),
            engine=Dialect.of(source),
        ),
        DatasetTable(schema_name=source.schema_name, table_name=source.table_name),
    )


TurnKind = Literal["question", "report"]


class ArmScenario(EvaluationModel):
    scenario_id: str
    version: str
    title: str
    kind: TurnKind
    # Exactly one of `prompt` (single turn) and `turns` (multi turn) is given.
    # The checklist and the references always describe the FINAL turn.
    prompt: str | None = None
    turns: list[str] = Field(default_factory=list)
    # What each turn asks the model to produce; defaults to `kind` for every
    # turn. The last entry must equal `kind`.
    turn_kinds: list[TurnKind] = Field(default_factory=list)
    dataset: ScenarioDataset
    accepted_references: list[AcceptedReference] = Field(default_factory=list)
    views: list[ViewReference] = Field(default_factory=list)
    checklist: list[ChecklistItem] = Field(default_factory=list)
    # The selected period (and the one it is compared with), for the
    # `views_within_period` check.
    period: DateWindow | None = None
    previous: DateWindow | None = None
    date_column: str = "date"
    table: DatasetTable = Field(default_factory=DatasetTable)
    human_scored: bool = False
    notes: str = ""
    # Scenarios that ask the same question in different words share a family
    # (Phase B consistency).
    family: str | None = None

    @model_validator(mode="after")
    def _validate_turns_and_period(self) -> ArmScenario:
        has_prompt = self.prompt is not None
        has_turns = bool(self.turns)
        if has_prompt == has_turns:
            raise ValueError("a scenario needs exactly one of prompt and turns")
        if has_prompt and not (self.prompt or "").strip():
            raise ValueError("prompt must not be empty")
        if has_turns and not all(turn.strip() for turn in self.turns):
            raise ValueError("every turn must be non-empty")
        if has_turns and len(self.turns) < 2:
            raise ValueError("turns needs at least two entries; use prompt")
        if self.turn_kinds:
            if len(self.turn_kinds) != len(self.all_turns):
                raise ValueError("turn_kinds must have one entry per turn")
            if self.turn_kinds[-1] != self.kind:
                raise ValueError("the last turn kind must equal the scenario kind")
        if self.previous is not None and self.period is None:
            raise ValueError("previous requires period")
        if self.period is None and any(
            isinstance(item, ViewsWithinPeriodCheck) for item in self.checklist
        ):
            raise ValueError("views_within_period requires period")
        return self

    @property
    def all_turns(self) -> list[str]:
        if self.turns:
            return list(self.turns)
        return [self.prompt or ""]

    @property
    def final_prompt(self) -> str:
        return self.all_turns[-1]

    def single_turn_prompt(self) -> str:
        """The prompt of a single-turn scenario; arms without history use this."""
        if self.turns:
            raise ValueError(
                f"scenario {self.scenario_id} is multi-turn; this arm only runs "
                "single-turn scenarios"
            )
        return self.prompt or ""

    @property
    def kinds_by_turn(self) -> list[TurnKind]:
        return self.turn_kinds or [self.kind] * len(self.all_turns)

    def to_json_dict(self) -> dict[str, Any]:
        """Dump without the optional fields a scenario did not set."""
        data = self.model_dump(mode="json")
        for name in ("prompt", "period", "previous", "family"):
            if data[name] is None:
                del data[name]
        for name in ("turns", "turn_kinds"):
            if not data[name]:
                del data[name]
        if self.period is None:
            del data["date_column"], data["table"]
        return data


class ArmTelemetry(EvaluationModel):
    latency_ms: int = Field(default=0, ge=0)
    model_calls: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cache_read_tokens: int = Field(default=0, ge=0)
    reported_cost_usd: float = Field(default=0.0, ge=0)
    unknown_cost_calls: int = Field(default=0, ge=0)


class ExecutedResult(EvaluationModel):
    sql: str
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    error: str | None = None
    # For explored results: the rows are a capped sample of `row_count`.
    truncated: bool = False


class ArmObservation(EvaluationModel):
    arm: Literal["control", "etchbi", "two_tool", "batching"]
    # The instructions file a direct-model run used (`control-v1`, `answer-v1`).
    instructions_version: str | None = None
    scenario_id: str
    rep: int = Field(ge=1)
    completed: bool
    answer_text: str | None = None
    # Legacy observations still load; descriptive facts are ignored by scoring.
    context_facts: dict[str, str] = Field(default_factory=dict)
    designated_sql: list[str] = Field(default_factory=list)
    # Every query the FINAL turn ran successfully, with the rows the model was
    # shown. Prose numbers are grounded against these as well as the designated
    # results; every other check stays on the designated SQL. Empty on records
    # that predate the field.
    explored_results: list[ExecutedResult] = Field(default_factory=list)
    view_titles: list[str] = Field(default_factory=list)
    asked_question: bool = False
    waited_for_agreement: bool = False
    controls_created: int | None = None
    widget_comparison: dict[str, Any] | None = None
    error: str | None = None
    conversation_id: str | None = None
    # The self-contained HTML visual a presentation run (`present-v1`) returned
    # with its last turn's answer; `None` for every other run.
    visual_html: str | None = None
    # The visuals an inline presentation run placed in its answer, each
    # referenced by `[[visual:<id>]]` in `answer_text`: `{id, sql, html}` for
    # `present-answer-v3`, and `{id, sql, title, chart, spec, rows, error}` for
    # `present-answer-v3-blocks` (drawn by EtchBI's widget builder). `None` for
    # every other run.
    visuals: list[dict[str, Any]] | None = None
    telemetry: ArmTelemetry = Field(default_factory=ArmTelemetry)
    # One entry per turn of a multi-turn scenario; `telemetry` is their sum.
    turn_telemetry: list[ArmTelemetry] = Field(default_factory=list)
    two_tool: dict[str, Any] | None = None


class ItemScore(EvaluationModel):
    type: str
    passed: bool | None  # None indicates N/A
    evidence: list[str] = Field(default_factory=list)


class CaseScore(EvaluationModel):
    items: list[ItemScore] = Field(default_factory=list)
    numeric_correct: bool | None = None


class WindowedResult(EvaluationModel):
    """A designated view's SQL re-run with the dataset table cut to the window."""

    sql: str
    windowed_sql: str = ""
    # How many references to the dataset table were cut to the window. None on
    # records stored before this was recorded; 0 means the cut changed nothing.
    references_replaced: int | None = None
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    error: str | None = None


class ArmRunRecord(EvaluationModel):
    observation: ArmObservation
    score: CaseScore
    executed_results: list[ExecutedResult] = Field(default_factory=list)
    # Only recorded for scenarios with a `views_within_period` check.
    windowed_results: list[WindowedResult] = Field(default_factory=list)


class ComparisonReport(EvaluationModel):
    run_id: str
    created_at: datetime
    model_id: str
    effort: str
    control_prompt_version: str
    records: list[ArmRunRecord] = Field(default_factory=list)
