"""Engine-specific examples for versioned role instructions.

Only the fixed role text passes through these functions. The Dataset, history,
user request and model output are always outside the template. PostgreSQL uses
the original skill verbatim, including for historical benchmark versions.
"""

from backend.query.dialect import Dialect


def instruction_version(base: str, dialect: Dialect) -> str:
    return dialect.adapter.instructions.instruction_version(base)


def answer_instructions(body: str, dialect: Dialect) -> str:
    return dialect.adapter.instructions.answer_instructions(body)


def configurator_instructions(body: str, dialect: Dialect) -> str:
    return dialect.adapter.instructions.configurator_instructions(body)
