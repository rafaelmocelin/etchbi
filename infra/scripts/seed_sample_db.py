from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import asyncpg  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SQL_PATH = ROOT / "infra" / "sample-db" / "init.sql"


async def main() -> None:
    host = os.getenv("ETCHBI_SAMPLE_DB_HOST", "127.0.0.1")
    port = int(os.getenv("ETCHBI_SAMPLE_DB_PORT", "5433"))
    database = os.getenv("ETCHBI_SAMPLE_DB_NAME", "sample")
    user = os.getenv("ETCHBI_SAMPLE_DB_ADMIN_USER", "postgres")
    password = os.getenv("ETCHBI_SAMPLE_DB_ADMIN_PASSWORD", "postgres")
    sql_path = Path(os.getenv("ETCHBI_SAMPLE_DB_SQL_PATH", str(DEFAULT_SQL_PATH)))
    sql = sql_path.read_text(encoding="utf-8")
    deadline = time.monotonic() + 30.0
    connection: asyncpg.Connection | None = None

    while time.monotonic() < deadline:
        try:
            connection = await asyncpg.connect(
                host=host,
                port=port,
                database=database,
                user=user,
                password=password,
                timeout=10.0,
                command_timeout=30.0,
                ssl="disable",
            )
            break
        except (asyncpg.PostgresError, OSError, ConnectionResetError):
            await asyncio.sleep(1.0)

    if connection is None:
        raise TimeoutError(
            f"Timed out connecting to sample DB at {host}:{port}/{database}."
        )

    try:
        await connection.execute(sql)
    finally:
        await connection.close()

    print(f"Seeded sample DB at {host}:{port}/{database} using {sql_path}.")


if __name__ == "__main__":
    asyncio.run(main())
