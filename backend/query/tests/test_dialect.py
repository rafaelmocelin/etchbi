"""The persisted connection is the only input to SQL adapter selection."""

import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import TypeAdapter, ValidationError

from backend.query.adapters import registry
from backend.query.adapters.packages import driver_requirements
from backend.query.connection_validator import ConnectionEngine, DatabaseEngine
from backend.query.dialect import Dialect


def test_every_selectable_database_has_a_dedicated_adapter() -> None:
    public = TypeAdapter(DatabaseEngine)
    assert set(Dialect) == set(public.json_schema()["enum"])
    for dialect in Dialect:
        assert public.validate_python(dialect.value) == dialect.value
    with pytest.raises(ValidationError):
        public.validate_python("file")
    assert TypeAdapter(ConnectionEngine).validate_python("file") == "file"
    assert len({dialect.adapter for dialect in Dialect}) == len(Dialect)
    assert Dialect.of(SimpleNamespace(engine="file")) is Dialect.POSTGRESQL
    assert Dialect.of(SimpleNamespace()) is Dialect.POSTGRESQL
    with pytest.raises(ValueError):
        Dialect.of(SimpleNamespace(engine="unknown"))


def _package(root: Path, name: str) -> Path:
    package = root / name
    package.mkdir()
    (package / "__init__.py").write_text("raise AssertionError('unexpected import')")
    (package / "engine.json").write_text(
        registry.database_settings("postgresql").model_dump_json()
    )
    return package


def test_discovery_uses_only_declared_packages_and_imports_no_code(tmp_path: Path):
    _package(tmp_path, "postgresql")
    _package(tmp_path, "test_reader")
    (tmp_path / "other.py").write_text("raise AssertionError('unexpected import')")
    (tmp_path / "helpers").mkdir()
    assert list(registry.discover(tmp_path)) == ["postgresql", "test_reader"]


@pytest.mark.parametrize("name", ["file", "Bad", "a.b", "a" * 33, "1driver"])
def test_invalid_or_reserved_engine_ids_fail_discovery(tmp_path: Path, name: str):
    _package(tmp_path, "postgresql")
    _package(tmp_path, name)
    with pytest.raises(ValueError, match="adapter"):
        registry.discover(tmp_path)


@pytest.mark.parametrize(
    "field,value",
    [("module", "other"), ("default_port", 0), ("verified_tls_option", "false")],
)
def test_invalid_metadata_is_rejected_before_import(tmp_path: Path, field, value):
    path = _package(tmp_path, "postgresql") / "engine.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), field: value}))
    with pytest.raises(ValidationError):
        registry.discover(tmp_path)


def test_incomplete_or_linked_adapter_is_not_a_registration(tmp_path: Path):
    package = _package(tmp_path, "postgresql")
    (tmp_path / "linked").symlink_to(package, target_is_directory=True)
    with pytest.raises(ValueError, match="adapter"):
        registry.discover(tmp_path)
    (tmp_path / "linked").unlink()
    (package / "__init__.py").unlink()
    with pytest.raises(ValueError, match="adapter"):
        registry.discover(tmp_path)


def test_unregistered_identifier_cannot_import_a_driver(monkeypatch):
    from backend.shared.errors import ConnectionValidationFailed

    def fail_import(*args):
        raise AssertionError("unexpected import")

    monkeypatch.setattr(registry, "import_module", fail_import)
    with pytest.raises(ConnectionValidationFailed):
        registry.database_adapter("other.module")


def test_adapter_locks_are_combined_in_order_only_for_packages(tmp_path: Path):
    for name in ("zeta", "first"):
        package = _package(tmp_path, name)
        (package / "requirements.lock").write_text(f"{name}==1")
    assert driver_requirements(tmp_path) == "first==1\nzeta==1"
    (tmp_path / "first" / "engine.json").unlink()
    with pytest.raises(ValueError, match="adapter"):
        driver_requirements(tmp_path)


def test_linked_driver_lock_fails_before_dependency_install(tmp_path: Path):
    package = _package(tmp_path, "example")
    (package / "requirements.lock").symlink_to(package / "engine.json")
    with pytest.raises(ValueError, match="adapter"):
        driver_requirements(tmp_path)


def test_new_package_alone_extends_the_api_and_the_native_reader(tmp_path: Path):
    # Use a separate interpreter to exercise real startup and avoid changing
    # the app's enum or driver cache for other tests.
    root = Path(registry.__file__).parent
    packages = tmp_path / "adapters"
    shutil.copytree(root, packages, ignore=shutil.ignore_patterns("__pycache__"))
    package = _package(packages, "extra_reader")
    (package / "__init__.py").write_text(
        "from backend.query.adapters.postgresql import PostgreSQL\n"
        "class Extra(PostgreSQL):\n"
        "    numeric_cast = '::decimal'\n"
        "ADAPTER = Extra()\n"
    )
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            """
import sys
sys.path.insert(0, sys.argv[1])
from backend.query import adapters
adapters.__path__.insert(0, sys.argv[2])
from backend.query.adapters.registry import Dialect, check_installation
from backend.api.routes.connections import ConnectionCreateRequest

check_installation()
engines = ConnectionCreateRequest.model_json_schema()['properties']['engine']['enum']
assert 'extra_reader' in engines and 'file' not in engines
request = ConnectionCreateRequest.model_validate(dict(
    name='Extra', host='localhost', port=5432, database_name='demo',
    username='reader', password='unused', engine='extra_reader'
))
engine = Dialect.of(request.target())
assert engine.value == 'extra_reader'
assert engine.adapter.numeric_cast == '::decimal'
engine.check('SELECT SUM(units)' + engine.adapter.numeric_cast + ' FROM sales')
""",
            str(root.parents[2]),
            str(packages),
        ],
        check=True,
        timeout=30,
    )


@pytest.mark.parametrize("dialect", list(Dialect))
def test_picker_queries_and_scalar_evidence_use_the_registered_parser(
    dialect: Dialect,
) -> None:
    adapter = dialect.adapter
    dialect.check(adapter.relations_sql)
    dialect.check(adapter.catalog_sql("gold", "daily's kpis"))
    dialect.check(adapter.columns_sql("gold", "daily's kpis"))
    relation = dialect.relation("gold", "daily.kpis")
    amount = dialect.identifier("order")
    ratio = f"SUM({amount}){adapter.numeric_cast} / NULLIF(COUNT(*), 0)"
    dialect.check_scalar(ratio)
    dialect.check(f"SELECT {ratio} FROM {relation}")


@pytest.mark.asyncio
@pytest.mark.parametrize("engine", ["unknown", "file", ""])
async def test_non_database_targets_are_rejected_before_any_network_call(
    engine: str,
) -> None:
    from unittest.mock import AsyncMock
    from uuid import uuid4

    from backend.query.connection_health import ConnectionHealthProber
    from backend.query.connection_validator import ConnectionTarget, ConnectionValidator
    from backend.query.schema_browser import list_columns, list_relations
    from backend.shared.errors import ConnectionValidationFailed

    target = ConnectionTarget("invalid", 5432, "db", "reader", "secret", engine=engine)
    connector = AsyncMock(side_effect=AssertionError("unexpected connection"))
    scope = (uuid4(), uuid4())
    lookup = AsyncMock(return_value=target)
    with pytest.raises(ConnectionValidationFailed):
        await ConnectionValidator(connector=connector).validate(target)
    with pytest.raises(ConnectionValidationFailed):
        await ConnectionHealthProber(connector=connector).probe(target)
    with pytest.raises(ConnectionValidationFailed):
        await list_relations(*scope, connection_lookup=lookup, connector=connector)
    with pytest.raises(ConnectionValidationFailed):
        await list_columns(
            *scope, "a", "b", connection_lookup=lookup, connector=connector
        )
    connector.assert_not_called()


@pytest.mark.parametrize("dialect", list(Dialect))
def test_setup_matches_the_registered_native_engine(dialect: Dialect) -> None:
    from backend.query.adapters.registry import database_settings, verified_tls

    setup = database_settings(dialect)
    assert setup.label == dialect.label
    assert setup.default_port > 0
    quote = setup.identifier_quote
    assert dialect.identifier(quote) == quote * 4
    assert verified_tls(dialect, None) == setup.verified_tls_option
    assert not verified_tls(dialect, False)
    assert verified_tls(dialect, True) == setup.verified_tls_option
    user = f"reader{quote}1"
    snippet = dialect.adapter.privilege_snippet("gold", user, existing_reader=True)
    assert "GRANT SELECT" in snippet
    assert dialect.identifier(user) in snippet
    assert "ALL TABLES" not in snippet
