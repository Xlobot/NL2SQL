import logging
import re
import threading
from sqlalchemy import MetaData, select, and_, bindparam, func, desc, asc, literal_column

from app.database.connection import get_database_engine

logger = logging.getLogger(__name__)


class SQLGenerator:
    def __init__(self):
        self.engine = get_database_engine()
        self.metadata = MetaData()
        self._lock = threading.Lock()
        self._reflected = False

    def _ensure_reflected(self) -> None:
        if self._reflected:
            return
        with self._lock:
            if self._reflected:
                return
            self.metadata.reflect(bind=self.engine, schema="public")
            self._reflected = True
            logger.debug("DATABASE TABLES REFLECTED: %s", list(self.metadata.tables.keys()))

    def get_table(self, table_name: str):
        self._ensure_reflected()
        full_table_name = f"public.{table_name}"
        if full_table_name not in self.metadata.tables:
            raise ValueError(f"Table '{table_name}' does not exist.")
        return self.metadata.tables[full_table_name]

    def _resolve_select_expr(self, expr_str: str):
        expr_str = expr_str.strip()
        if expr_str.endswith(".*"):
            tbl = expr_str[:-2]
            return self.get_table(tbl)

        agg_match = re.match(
            r"^(COUNT|SUM|AVG|MIN|MAX)\(([^)]+)\)(?:\s+AS\s+([a-zA-Z_][a-zA-Z0-9_]*))?$",
            expr_str,
            flags=re.IGNORECASE,
        )
        if agg_match:
            fn_name = agg_match.group(1).upper()
            arg = agg_match.group(2).strip()
            alias = agg_match.group(3)
            if arg == "*":
                col_expr = literal_column("*")
            else:
                tbl_name, col_name = arg.split(".")
                col_expr = self.get_table(tbl_name).c[col_name]
            sa_fn = getattr(func, fn_name.lower())(col_expr)
            return sa_fn.label(alias) if alias else sa_fn

        if "." in expr_str:
            tbl_name, col_name = expr_str.split(".", 1)
            return self.get_table(tbl_name).c[col_name]

        raise ValueError(f"Unsupported select expression: {expr_str}")

    def build_query(self, query_plan: dict):
        primary_table = self.get_table(query_plan["from"])
        select_items = [self._resolve_select_expr(s) for s in query_plan.get("select", [f"{query_plan['from']}.*"])]
        statement = select(*select_items).select_from(primary_table)

        joined_tables = {query_plan["from"]}
        for join_info in query_plan.get("joins", []):
            left_table_name, left_column_name = join_info["left"].split(".")
            right_table_name, right_column_name = join_info["right"].split(".")

            left_table = self.get_table(left_table_name)
            right_table = self.get_table(right_table_name)

            target_table = right_table if right_table_name not in joined_tables else left_table
            target_name = right_table_name if right_table_name not in joined_tables else left_table_name
            if target_name in joined_tables:
                continue

            join_condition = left_table.c[left_column_name] == right_table.c[right_column_name]
            statement = statement.join(target_table, join_condition)
            joined_tables.add(target_name)

        conditions = []
        parameters = {}

        operator_map = {
            "=": lambda column, value: column == value,
            ">": lambda column, value: column > value,
            "<": lambda column, value: column < value,
            ">=": lambda column, value: column >= value,
            "<=": lambda column, value: column <= value,
            "ILIKE": lambda column, value: column.ilike(value),
        }

        for index, condition in enumerate(query_plan.get("conditions", [])):
            table_name, column_name = condition["column"].split(".")
            table = self.get_table(table_name)
            column = table.c[column_name]

            operator = condition["operator"].upper()
            if operator not in operator_map:
                raise ValueError(f"Unsupported operator: {operator}")

            parameter_name = f"param_{index}"
            conditions.append(operator_map[operator](column, bindparam(parameter_name)))
            parameters[parameter_name] = condition["value"]

        if conditions:
            statement = statement.where(and_(*conditions))

        for grp_col in query_plan.get("group_by", []):
            tbl_name, col_name = grp_col.split(".")
            statement = statement.group_by(self.get_table(tbl_name).c[col_name])

        for ord_item in query_plan.get("order_by", []):
            col_ref = ord_item["column"]
            direction = ord_item.get("direction", "ASC").upper()
            if "." in col_ref:
                tbl_name, col_name = col_ref.split(".")
                col_obj = self.get_table(tbl_name).c[col_name]
            else:
                col_obj = literal_column(col_ref)
            statement = statement.order_by(desc(col_obj) if direction == "DESC" else asc(col_obj))

        if query_plan.get("limit"):
            statement = statement.limit(int(query_plan["limit"]))

        return statement, parameters


if __name__ == "__main__":
    generator = SQLGenerator()
    query_plan = {
        "select": ["customers.*"],
        "from": "customers",
        "joins": [{"left": "customers.id", "right": "orders.customer_id"}],
        "conditions": [
            {"column": "customers.city", "operator": "=", "value": "Delhi"},
            {"column": "orders.amount", "operator": "<", "value": 7500},
        ],
        "group_by": [],
        "order_by": [],
        "limit": None,
    }
    statement, parameters = generator.build_query(query_plan)
    print("GENERATED SQL:", statement)
    print("PARAMETERS:", parameters)
