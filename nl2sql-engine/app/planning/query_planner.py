import logging
import re
from collections import deque
from typing import Any

from app.matching.schema_matcher import SchemaMatcher

logger = logging.getLogger(__name__)

_STOP_NOUNS = {
    "show", "list", "get", "find", "display", "give", "fetch", "tell", "select",
    "all", "every", "each", "per", "the", "a", "an", "of", "for", "with", "who",
    "that", "which", "where", "from", "in", "at", "by", "on", "to", "and", "or",
    "placed", "made", "bought", "ordered", "cost", "costing", "priced", "worth",
    "above", "over", "greater", "more", "higher", "below", "under", "less",
    "lower", "least", "most", "between", "top", "first", "last", "limit",
    "count", "many", "how", "total", "sum", "average", "avg", "mean", "min",
    "minimum", "cheapest", "lowest", "max", "maximum", "expensive", "highest",
    "largest", "biggest", "recent", "newest", "latest", "order", "sorted", "sort",
    "asc", "desc", "ascending", "descending", "than", "their", "them", "are", "is",
    "was", "were", "have", "has", "had", "what", "which", "whose", "me", "rows",
    "records", "entries", "data", "details", "info",
}


class QueryPlanner:
    def __init__(self):
        self.matcher = SchemaMatcher()

    @property
    def inspector(self):
        return self.matcher.inspector

    def extract_conditions(
        self, question: str, column_matches: list[dict], meta: dict[str, Any]
    ) -> list[dict]:
        q_lower = question.lower()
        col_types = meta["column_types"]
        conditions: list[dict] = []
        seen_cols: set[str] = set()

        # 1. Exact value matches (any text/categorical column detected from live DB values or city rule)
        for match in column_matches:
            val = match.get("matched_value")
            if val is not None:
                col_key = f"{match['table']}.{match['column']}"
                if col_key not in seen_cols:
                    seen_cols.add(col_key)
                    conditions.append({
                        "column": col_key,
                        "operator": "=",
                        "value": val,
                    })

        # 2. Numeric range ("between X and Y") or comparison ("above/under/less than N")
        between_match = re.search(r"\bbetween\s+(\d+(?:\.\d+)?)\s+and\s+(\d+(?:\.\d+)?)\b", q_lower)
        numeric = re.search(
            r"\b(above|over|greater than|more than|higher than|at least|"
            r"below|under|less than|lower than|at most)\s+(\d+(?:\.\d+)?)\b",
            q_lower,
        )

        numeric_target = next(
            (
                m for m in column_matches
                if col_types.get(m["table"], {}).get(m["column"]) == "numeric"
                and m["column"] != "id"
                and not m["column"].endswith("_id")
            ),
            None,
        )

        if numeric_target and between_match:
            lo, hi = float(between_match.group(1)), float(between_match.group(2))
            lo = int(lo) if lo.is_integer() else lo
            hi = int(hi) if hi.is_integer() else hi
            col_key = f"{numeric_target['table']}.{numeric_target['column']}"
            conditions.append({"column": col_key, "operator": ">=", "value": lo})
            conditions.append({"column": col_key, "operator": "<=", "value": hi})
        elif numeric_target and numeric:
            operator_map = {
                "above": ">",
                "over": ">",
                "greater than": ">",
                "more than": ">",
                "higher than": ">",
                "at least": ">=",
                "below": "<",
                "under": "<",
                "less than": "<",
                "lower than": "<",
                "at most": "<=",
            }
            phrase = numeric.group(1)
            value = float(numeric.group(2))
            if value.is_integer():
                value = int(value)
            col_key = f"{numeric_target['table']}.{numeric_target['column']}"
            conditions.append({
                "column": col_key,
                "operator": operator_map[phrase],
                "value": value,
            })

        return conditions

    def discover_joins(self, tables: list[str], meta: dict[str, Any]) -> tuple[list[dict], list[str]]:
        """
        Use BFS over the foreign-key graph to find join paths connecting all requested
        tables, automatically bridging intermediate tables (e.g. customers -> orders -> products).
        Returns (joins, ordered_tables_included).
        """
        if len(tables) <= 1:
            return [], list(tables)

        fks = meta["foreign_keys"]
        adj: dict[str, list[tuple[str, str, str]]] = {t: [] for t in meta["tables"]}
        for tbl, fk_list in fks.items():
            for fk in fk_list:
                ref = fk["referred_table"]
                for lc, rc in zip(fk.get("constrained_columns", []), fk.get("referred_columns", [])):
                    adj.setdefault(tbl, []).append((ref, f"{tbl}.{lc}", f"{ref}.{rc}"))
                    adj.setdefault(ref, []).append((tbl, f"{ref}.{rc}", f"{tbl}.{lc}"))

        root = tables[0]
        included: set[str] = {root}
        joins: list[dict] = []

        for target in tables[1:]:
            if target in included:
                continue
            # BFS from all currently included tables to target
            queue = deque([(t, []) for t in included])
            visited = set(included)
            found_path = None
            while queue:
                cur, path = queue.popleft()
                if cur == target:
                    found_path = path
                    break
                for nxt, left_ref, right_ref in adj.get(cur, []):
                    if nxt not in visited:
                        visited.add(nxt)
                        queue.append((nxt, path + [(nxt, left_ref, right_ref)]))

            if found_path:
                for nxt, left_ref, right_ref in found_path:
                    if nxt not in included:
                        joins.append({"left": left_ref, "right": right_ref, "table": nxt})
                        included.add(nxt)

        return joins, list(included)

    def _extract_agg_order_limit(
        self, question: str, tables: list[str], column_matches: list[dict], meta: dict[str, Any]
    ) -> tuple[list[str] | None, list[str], list[dict], int | None]:
        q_lower = question.lower()
        col_types = meta["column_types"]
        schema = meta["tables"]

        primary_table = tables[0]
        select_cols: list[str] | None = None
        group_by: list[str] = []
        order_by: list[dict] = []
        limit: int | None = None

        # Limit extraction ("top 5", "first 3", "cheapest", "most expensive")
        top_match = re.search(r"\b(?:top|first|last)\s+(\d+)\b", q_lower)
        if top_match:
            limit = min(int(top_match.group(1)), 500)
        elif re.search(r"\b(?:cheapest|most expensive|highest|lowest)\s+(?:product|order|customer)\b", q_lower):
            limit = 1

        # Group-by extraction ("per city", "each category", "by city")
        grp_match = re.search(r"\b(?:per|for each|each|by)\s+([a-z_]+)\b", q_lower)
        group_col_ref = None
        if grp_match:
            grp_word = self.matcher.normalize(grp_match.group(1))
            search_order = list(dict.fromkeys(list(tables) + list(schema.keys())))
            for tbl in search_order:
                for col in schema[tbl]:
                    aliases = [col] + self.matcher.column_aliases.get(col, [])
                    if any(self.matcher.normalize(a) == grp_word for a in aliases):
                        group_col_ref = f"{tbl}.{col}"
                        break
                if group_col_ref:
                    break

        # Detect aggregate function
        numeric_col_ref = None
        for m in column_matches:
            if col_types.get(m["table"], {}).get(m["column"]) == "numeric" and m["column"] != "id":
                numeric_col_ref = f"{m['table']}.{m['column']}"
                break
        if numeric_col_ref is None:
            for tbl in tables:
                for col in schema[tbl]:
                    if col_types[tbl][col] == "numeric" and col != "id" and not col.endswith("_id"):
                        numeric_col_ref = f"{tbl}.{col}"
                        break
                if numeric_col_ref:
                    break

        agg_expr = None
        if re.search(r"\b(how many|count)\b", q_lower):
            agg_expr = "COUNT(*)"
        elif re.search(r"\b(total|sum|spending)\b", q_lower) and numeric_col_ref:
            agg_expr = f"SUM({numeric_col_ref})"
        elif re.search(r"\b(average|avg|mean)\b", q_lower) and numeric_col_ref:
            agg_expr = f"AVG({numeric_col_ref})"
        elif re.search(r"\b(minimum|min)\b", q_lower) and numeric_col_ref and not group_col_ref:
            agg_expr = f"MIN({numeric_col_ref})"
        elif re.search(r"\b(maximum|max)\b", q_lower) and numeric_col_ref and not group_col_ref:
            agg_expr = f"MAX({numeric_col_ref})"

        if agg_expr:
            if group_col_ref:
                select_cols = [group_col_ref, f"{agg_expr} AS result_value"]
                group_by = [group_col_ref]
            else:
                select_cols = [f"{agg_expr} AS result_value"]

        # Ordering extraction
        order_col = numeric_col_ref
        if order_col is None and any(c == "order_date" for c in schema.get(primary_table, [])):
            if re.search(r"\b(recent|newest|latest)\b", q_lower):
                order_col = f"{primary_table}.order_date"

        if order_col:
            if re.search(r"\b(highest|largest|biggest|most expensive|descending|desc|top|recent|newest|latest)\b", q_lower):
                if agg_expr and group_col_ref:
                    order_by.append({"column": "result_value", "direction": "DESC"})
                elif not agg_expr:
                    order_by.append({"column": order_col, "direction": "DESC"})
            elif re.search(r"\b(lowest|cheapest|smallest|ascending|asc)\b", q_lower):
                if agg_expr and group_col_ref:
                    order_by.append({"column": "result_value", "direction": "ASC"})
                elif not agg_expr:
                    order_by.append({"column": order_col, "direction": "ASC"})

        return select_cols, group_by, order_by, limit

    def _check_unmatched_intent(
        self, question: str, matching_result: dict, conditions: list[dict], select_cols: list[str] | None, order_by: list[dict], meta: dict[str, Any]
    ) -> None:
        """
        Prevent silently returning `SELECT * FROM table` when the user asked about
        concepts/columns that do not exist in the schema (e.g. 'salary', 'department').
        """
        if conditions or select_cols or order_by:
            return

        # Gather all known vocabulary words in the schema
        known_words: set[str] = set(_STOP_NOUNS)
        for tbl, cols in meta["tables"].items():
            known_words.add(self.matcher.normalize(tbl))
            for a in self.matcher.table_aliases.get(tbl, []):
                known_words.update(w for w in self.matcher.normalize(a).split())
            for col in cols:
                known_words.add(self.matcher.normalize(col))
                for a in self.matcher.column_aliases.get(col, []):
                    known_words.update(w for w in self.matcher.normalize(a).split())
        for lower_val, _, _, _ in meta.get("value_index", []):
            known_words.update(lower_val.split())

        words = re.findall(r"[a-z]+", question.lower())
        unknown = [w for w in words if len(w) > 2 and w not in known_words]
        if unknown:
            schema_summary = "; ".join(f"{t}({', '.join(c)})" for t, c in meta["tables"].items())
            raise ValueError(
                f"Term(s) {unknown} do not match any table, column, or value in the schema. "
                f"Available schema: {schema_summary}."
            )

    def build_plan_with_matches(self, question: str) -> tuple[dict, dict]:
        meta = self.matcher.get_schema_metadata()
        table_matches = self.matcher.match_tables(question, meta)
        column_matches = self.matcher.match_columns(question, meta, table_matches)
        matching_result = {
            "question": question,
            "tables": table_matches,
            "columns": column_matches,
        }

        tables = [item["table"] for item in table_matches]
        if not tables:
            schema_summary = "; ".join(f"{t}({', '.join(c)})" for t, c in meta["tables"].items())
            raise ValueError(
                f"No matching tables found for the question. Available schema: {schema_summary}."
            )

        conditions = self.extract_conditions(question, column_matches, meta)
        select_cols, group_by, order_by, limit = self._extract_agg_order_limit(
            question, tables, column_matches, meta
        )
        for grp_ref in group_by:
            grp_tbl = grp_ref.split(".")[0]
            if grp_tbl not in tables:
                tables.append(grp_tbl)
        joins, _joined_tables = self.discover_joins(tables, meta)

        self._check_unmatched_intent(question, matching_result, conditions, select_cols, order_by, meta)

        primary_table = tables[0]
        query_plan = {
            "select": select_cols or [f"{primary_table}.*"],
            "from": primary_table,
            "joins": joins,
            "conditions": conditions,
            "group_by": group_by,
            "order_by": order_by,
            "limit": limit,
        }
        return query_plan, matching_result

    def build_plan(self, question: str) -> dict:
        plan, _ = self.build_plan_with_matches(question)
        return plan


if __name__ == "__main__":
    planner = QueryPlanner()
    for q in [
        "Customers from Delhi with orders under 7500",
        "Customers who bought Clothing",
        "What is the average price per category?",
        "Top 3 most expensive products",
    ]:
        print("Q:", q)
        print("PLAN:", planner.build_plan(q))
