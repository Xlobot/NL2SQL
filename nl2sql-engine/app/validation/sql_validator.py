"""
AST-based SQL safety & schema validator using sqlglot.
Enforces read-only SELECT execution, blocks dangerous Postgres functions/schemas,
validates table/column references against live metadata, and caps result limits.
"""

import logging
import threading
import time
from typing import Any

import sqlglot
from sqlglot import exp
from sqlalchemy import inspect

from app.database.connection import get_database_engine

logger = logging.getLogger(__name__)

_DISALLOWED_EXPR_NAMES = (
    "Insert",
    "Update",
    "Delete",
    "Drop",
    "Create",
    "Alter",
    "Merge",
    "Command",
    "Commit",
    "Rollback",
    "Into",
    "Lock",
    "Grant",
    "Set",
    "Copy",
    "TruncateTable",
    "Execute",
)
_DISALLOWED_AST_TYPES = tuple(
    cls for name in _DISALLOWED_EXPR_NAMES if (cls := getattr(exp, name, None)) is not None
)

_BLOCKED_FUNCTIONS = {
    "pg_sleep",
    "pg_read_file",
    "pg_read_binary_file",
    "pg_ls_dir",
    "pg_stat_file",
    "lo_import",
    "lo_export",
    "lo_get",
    "lo_put",
    "dblink",
    "dblink_exec",
    "dblink_connect",
    "dblink_send_query",
    "query_to_xml",
    "current_setting",
    "set_config",
    "pg_terminate_backend",
    "pg_cancel_backend",
    "pg_reload_conf",
    "inet_server_addr",
    "inet_client_addr",
}

_ALLOWED_SCHEMAS = {"", "public"}


class SQLValidator:
    def __init__(self, max_limit: int = 500, schema_ttl: int = 60):
        self.engine = get_database_engine()
        self.max_limit = max_limit
        self.schema_ttl = schema_ttl
        self._lock = threading.Lock()
        self._cached_at = 0.0
        self._valid_tables: set[str] = set()
        self._schema_columns: dict[str, set[str]] = {}

    @property
    def inspector(self):
        return inspect(self.engine)

    @property
    def valid_tables(self) -> set[str]:
        self._ensure_schema_cache()
        return self._valid_tables

    def _ensure_schema_cache(self, force_refresh: bool = False) -> None:
        now = time.monotonic()
        if not force_refresh and self._valid_tables and (now - self._cached_at) < self.schema_ttl:
            return

        with self._lock:
            now = time.monotonic()
            if not force_refresh and self._valid_tables and (now - self._cached_at) < self.schema_ttl:
                return

            insp = inspect(self.engine)
            tables = set(insp.get_table_names(schema="public"))
            columns_map: dict[str, set[str]] = {}
            for tbl in tables:
                columns_map[tbl] = {
                    col["name"] for col in insp.get_columns(tbl, schema="public")
                }
            self._valid_tables = tables
            self._schema_columns = columns_map
            self._cached_at = now

    def validate(self, sql: str) -> dict[str, Any]:
        if not sql or not sql.strip():
            return {"valid": False, "message": "SQL query is empty."}

        try:
            statements = sqlglot.parse(sql, read="postgres")

            if not statements or statements[0] is None:
                raise ValueError("SQL query is empty.")

            if len(statements) != 1:
                raise ValueError("Multiple SQL statements are not allowed.")

            parsed_query = statements[0]

            if not isinstance(parsed_query, exp.Select):
                raise ValueError("Only SELECT queries are allowed.")

            if not parsed_query.expressions:
                raise ValueError("SELECT query must specify at least one column or expression.")

            self._validate_safety(parsed_query)
            self._ensure_schema_cache()
            cte_names = self._get_cte_names(parsed_query)
            self.validate_tables(parsed_query, cte_names=cte_names)
            self.validate_columns(parsed_query, cte_names=cte_names)
            self._enforce_limit(parsed_query)

            return {
                "valid": True,
                "message": "SQL validation successful.",
                "sql": parsed_query.sql(dialect="postgres"),
            }

        except sqlglot.errors.ParseError as error:
            return {"valid": False, "message": f"SQL syntax error: {error}"}
        except ValueError as error:
            return {"valid": False, "message": str(error)}

    def _get_cte_names(self, parsed_query: exp.Expression) -> set[str]:
        return {
            cte.alias_or_name
            for cte in parsed_query.find_all(exp.CTE)
            if cte.alias_or_name
        }

    def _validate_safety(self, parsed_query: exp.Expression) -> None:
        """Walk the full AST to block nested writes, INTO clauses, locks, and unsafe functions."""
        for node in parsed_query.walk():
            if _DISALLOWED_AST_TYPES and isinstance(node, _DISALLOWED_AST_TYPES):
                raise ValueError(f"Disallowed SQL operation: {type(node).__name__}.")

            if isinstance(node, exp.Table):
                schema_name = (node.db or "").lower()
                if schema_name not in _ALLOWED_SCHEMAS:
                    raise ValueError(f"Access to schema '{node.db}' is not allowed.")

            if isinstance(node, exp.Anonymous):
                fn_name = (node.name or "").lower()
                if fn_name in _BLOCKED_FUNCTIONS:
                    raise ValueError(f"Disallowed SQL function: '{fn_name}'.")
            elif isinstance(node, exp.Func):
                fn_name = (node.sql_name() or "").lower()
                if fn_name in _BLOCKED_FUNCTIONS:
                    raise ValueError(f"Disallowed SQL function: '{fn_name}'.")

        if parsed_query.args.get("locks"):
            raise ValueError("Row locking clauses (FOR UPDATE / FOR SHARE) are not allowed.")

    def validate_tables(self, parsed_query: exp.Expression, cte_names: set[str] | None = None) -> None:
        cte_names = cte_names or set()
        referenced_tables = {
            table.name
            for table in parsed_query.find_all(exp.Table)
            if table.name and table.name not in cte_names
        }

        if not referenced_tables:
            raise ValueError("Query must reference at least one valid table.")

        invalid_tables = referenced_tables - self._valid_tables
        if invalid_tables:
            raise ValueError(f"Unknown tables: {', '.join(sorted(invalid_tables))}")

    def validate_columns(self, parsed_query: exp.Expression, cte_names: set[str] | None = None) -> None:
        cte_names = cte_names or set()
        tables = {
            table.name: table.alias_or_name
            for table in parsed_query.find_all(exp.Table)
            if table.name and table.name not in cte_names
        }

        alias_map = {alias: table_name for table_name, alias in tables.items()}
        schema_columns = {
            tname: self._schema_columns.get(tname, set())
            for tname in tables
        }

        logger.debug("TABLE MAP: %s | ALIAS MAP: %s", tables, alias_map)

        # Collect SELECT output aliases so ORDER BY / GROUP BY alias references remain valid
        output_aliases = {
            expr.alias
            for expr in parsed_query.expressions
            if isinstance(expr, exp.Alias) and expr.alias
        }

        for column in parsed_query.find_all(exp.Column):
            if column.is_star:
                continue

            column_name = column.name
            table_name = column.table

            if table_name:
                if table_name in cte_names:
                    continue
                actual_table = alias_map.get(table_name, table_name)
                if actual_table not in schema_columns:
                    raise ValueError(f"Unknown table: {actual_table}")
                if column_name not in schema_columns[actual_table]:
                    raise ValueError(f"Unknown column '{column_name}' in table '{actual_table}'.")
            else:
                if column_name in output_aliases and not isinstance(column.parent, exp.Alias):
                    continue
                matching_tables = [
                    tbl for tbl, cols in schema_columns.items() if column_name in cols
                ]
                if not matching_tables:
                    raise ValueError(f"Unknown column: '{column_name}'.")
                if len(matching_tables) > 1:
                    raise ValueError(
                        f"Ambiguous column: '{column_name}'. Found in tables: {matching_tables}"
                    )

    def _enforce_limit(self, parsed_query: exp.Select) -> None:
        if self.max_limit <= 0:
            return
        limit_node = parsed_query.args.get("limit")
        if limit_node is None:
            parsed_query.set("limit", exp.Limit(expression=exp.Literal.number(self.max_limit)))
        elif isinstance(limit_node.expression, exp.Literal) and limit_node.expression.is_int:
            try:
                val = int(limit_node.expression.this)
                if val <= 0 or val > self.max_limit:
                    limit_node.set("expression", exp.Literal.number(self.max_limit))
            except ValueError:
                limit_node.set("expression", exp.Literal.number(self.max_limit))


if __name__ == "__main__":
    validator = SQLValidator()
    test_queries = [
        "SELECT * FROM customers WHERE city = 'Mumbai'",
        "SELECT c.unknown_column FROM customers AS c",
        "WITH d AS (DELETE FROM customers RETURNING *) SELECT * FROM d",
    ]
    for query in test_queries:
        print("=" * 50)
        print("QUERY:", query)
        print("RESULT:", validator.validate(query))
