"""The same PostgreSQL relation and access rules for setup and discovery.

All fragments use c for pg_class and n for pg_namespace. Column-level SELECT
alone cannot support the full-row preview and Dataset profiler.
"""

USER_SCHEMA = "n.nspname <> 'information_schema' AND n.nspname !~ '^pg_'"
USER_RELATION = f"c.relkind IN ('r', 'p', 'v', 'm', 'f') AND {USER_SCHEMA}"
SELECT_ACCESS = """
has_schema_privilege(current_user, n.oid, 'USAGE')
  AND has_table_privilege(current_user, c.oid, 'SELECT')
""".strip()
READABLE_RELATION = f"{USER_RELATION} AND {SELECT_ACCESS}"

RELATIONS_SQL = f"""
SELECT
    n.nspname AS schema_name,
    c.relname AS table_name,
    CASE WHEN c.relkind IN ('v', 'm') THEN 'view' ELSE 'table' END AS kind,
    CASE WHEN c.reltuples < 0 THEN NULL
         ELSE GREATEST(c.reltuples::bigint, 0) END AS row_estimate
FROM pg_catalog.pg_class AS c
JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
WHERE {READABLE_RELATION}
ORDER BY n.nspname, c.relname
"""


PRIVILEGE_SNAPSHOT_SQL = f"""
WITH user_relations AS (
    SELECT c.oid, ({SELECT_ACCESS}) AS readable
    FROM pg_catalog.pg_class AS c
    JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
    WHERE {USER_RELATION}
)
SELECT
    r.rolsuper AS is_superuser,
    has_database_privilege(current_user, current_database(), 'CREATE')
    OR EXISTS (
        SELECT 1
        FROM pg_catalog.pg_namespace AS n
        WHERE {USER_SCHEMA}
          AND has_schema_privilege(current_user, n.oid, 'CREATE')
    )
    OR EXISTS (
        SELECT 1
        FROM user_relations AS rel
        WHERE has_any_column_privilege(
                  current_user, rel.oid, 'INSERT,UPDATE,REFERENCES'
              )
           OR has_table_privilege(current_user, rel.oid, 'DELETE,TRUNCATE,TRIGGER')
    ) AS can_write,
    EXISTS (SELECT 1 FROM user_relations WHERE readable) AS has_select_privilege
FROM pg_catalog.pg_roles AS r
WHERE r.rolname = current_user
"""


SERVER_VERSION_SQL = "SELECT current_setting('server_version') AS server_version"

# "Visible" = the probing role can actually SELECT from it — matches what the
# schema browser would show, not merely what exists in the catalog.
# ``schema_names`` rides along in the same round trip that already computes
# ``table_count`` — best-effort like every other detail this query gathers;
# ``array_agg(DISTINCT ...)`` is NULL (not an empty array) when zero rows
# match, which ``_normalize_schema_names`` treats the same as "unknown".
TABLE_COUNT_SQL = f"""
SELECT
    count(*) AS table_count,
    array_agg(DISTINCT n.nspname) AS schema_names
FROM pg_catalog.pg_class AS c
JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
WHERE {READABLE_RELATION}
"""


LIST_COLUMNS_SQL = f"""
SELECT
    a.attname AS column_name,
    pg_catalog.format_type(a.atttypid, a.atttypmod) AS data_type,
    NOT a.attnotnull AS is_nullable,
    pg_catalog.pg_get_expr(d.adbin, d.adrelid) AS column_default
FROM pg_catalog.pg_attribute AS a
JOIN pg_catalog.pg_class AS c ON c.oid = a.attrelid
JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
LEFT JOIN pg_catalog.pg_attrdef AS d ON d.adrelid = c.oid AND d.adnum = a.attnum
WHERE n.nspname = $1 AND c.relname = $2
  AND a.attnum > 0 AND NOT a.attisdropped
  AND {READABLE_RELATION}
ORDER BY a.attnum
"""


def _esc_literal(value: str) -> str:
    return value.replace("'", "''")


def catalog_sql(schema_name: str, table_name: str) -> str:
    s, t = _esc_literal(schema_name), _esc_literal(table_name)
    return (
        "SELECT c.relkind AS relkind,"
        " CASE WHEN c.reltuples < 0 THEN NULL"
        " ELSE GREATEST(c.reltuples::bigint, 0) END AS row_estimate"
        " FROM pg_catalog.pg_class c"
        " JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace"
        f" WHERE n.nspname = '{s}'"
        f" AND c.relname = '{t}'"
        f" AND {READABLE_RELATION}"
    )


def columns_sql(schema_name: str, table_name: str) -> str:
    s, t = _esc_literal(schema_name), _esc_literal(table_name)
    return (
        "SELECT a.attname AS name,"
        " pg_catalog.format_type(a.atttypid, a.atttypmod) AS data_type"
        " FROM pg_catalog.pg_attribute a"
        " JOIN pg_catalog.pg_class c ON c.oid = a.attrelid"
        " JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace"
        f" WHERE n.nspname = '{s}'"
        f" AND c.relname = '{t}'"
        f" AND {READABLE_RELATION}"
        " AND a.attnum > 0"
        " AND NOT a.attisdropped"
        " ORDER BY a.attnum"
    )
