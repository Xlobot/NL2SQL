import logging
import re
import threading
import time
from typing import Any

from rapidfuzz import fuzz, process
from sqlalchemy import inspect, text

from app.database.connection import get_database_engine

logger = logging.getLogger(__name__)


class SchemaMatcher:
    def __init__(self, schema_ttl: int = 60):
        self.engine = get_database_engine()
        self._inspector = None
        self._schema_ttl = schema_ttl
        self._schema_lock = threading.Lock()
        self._cached_schema: dict[str, list[str]] | None = None
        self._cached_meta: dict[str, Any] | None = None
        self._cached_at = 0.0

        self.table_aliases = {
            "customers": ["customer", "client", "clients", "buyer", "buyers", "user", "users", "grahak"],
            "orders": ["order", "purchase", "purchases", "bought", "transaction", "transactions", "spend", "spending", "sales"],
            "products": ["product", "item", "items", "goods", "merchandise"],
        }

        self.column_aliases = {
            "name": ["name", "customer name", "product name", "full name"],
            "city": ["location", "customer location", "town", "city", "cities"],
            "price": ["cost", "costing", "priced", "product cost", "unit price", "price", "expensive", "cheapest"],
            "amount": ["order value", "order amount", "total amount", "amount", "spending", "spend", "revenue", "value"],
            "category": ["type", "product type", "category", "categories"],
            "order_date": ["purchase date", "date of order", "order date", "recent", "newest", "latest"],
        }

    @property
    def inspector(self):
        if self._inspector is None:
            self._inspector = inspect(self.engine)
        return self._inspector

    @staticmethod
    def normalize(text_val: str) -> str:
        return text_val.lower().replace("_", "").strip()

    @staticmethod
    def _classify_type(type_str: str) -> str:
        t = type_str.upper()
        if any(k in t for k in ("INT", "NUMERIC", "DECIMAL", "FLOAT", "DOUBLE", "REAL")):
            return "numeric"
        if any(k in t for k in ("DATE", "TIME")):
            return "date"
        return "text"

    def get_schema_metadata(self, force_refresh: bool = False) -> dict[str, Any]:
        """
        Return rich metadata:
          {
            "tables": {table: [col_names...]},
            "column_types": {table: {col: "numeric"|"text"|"date"}},
            "foreign_keys": {table: [...]},
            "value_index": [(lower_val, exact_val, table, col), ...]
          }
        """
        now = time.monotonic()
        if (
            not force_refresh
            and self._cached_meta is not None
            and (now - self._cached_at) < self._schema_ttl
        ):
            return self._cached_meta

        with self._schema_lock:
            now = time.monotonic()
            if (
                not force_refresh
                and self._cached_meta is not None
                and (now - self._cached_at) < self._schema_ttl
            ):
                return self._cached_meta

            insp = inspect(self.engine)
            tables_list = sorted(insp.get_table_names(schema="public"))

            tables_cols: dict[str, list[str]] = {}
            column_types: dict[str, dict[str, str]] = {}
            foreign_keys: dict[str, list[dict[str, Any]]] = {}
            value_index: list[tuple[str, str, str, str]] = []

            with self.engine.connect() as conn:
                for table in tables_list:
                    cols = insp.get_columns(table, schema="public")
                    tables_cols[table] = [c["name"] for c in cols]
                    column_types[table] = {
                        c["name"]: self._classify_type(str(c["type"])) for c in cols
                    }
                    foreign_keys[table] = insp.get_foreign_keys(table, schema="public")

                    for col in cols:
                        cname = col["name"]
                        if column_types[table][cname] != "text":
                            continue
                        try:
                            rows = conn.execute(
                                text(f'SELECT DISTINCT "{cname}" FROM public."{table}" WHERE "{cname}" IS NOT NULL LIMIT 30')
                            ).fetchall()
                            for (val,) in rows:
                                sval = str(val).strip()
                                if len(sval) >= 2:
                                    value_index.append((sval.lower(), sval, table, cname))
                        except Exception:
                            pass

            # Sort longer values first so multi-word product names match before shorter substrings
            value_index.sort(key=lambda item: len(item[0]), reverse=True)

            meta = {
                "tables": tables_cols,
                "column_types": column_types,
                "foreign_keys": foreign_keys,
                "value_index": value_index,
            }
            self._cached_schema = tables_cols
            self._cached_meta = meta
            self._cached_at = now
            return meta

    def get_schema(self, force_refresh: bool = False) -> dict[str, list[str]]:
        return self.get_schema_metadata(force_refresh=force_refresh)["tables"]

    def match_phrase(self, phrase: str, candidates: list[str], threshold: int = 75):
        phrase = self.normalize(phrase)
        for candidate in candidates:
            if phrase == self.normalize(candidate):
                return candidate, 100
        result = process.extractOne(phrase, candidates, scorer=fuzz.WRatio)
        if result and result[1] >= threshold:
            return result[0], result[1]
        return None, 0

    def match_tables(self, question: str, meta: dict[str, Any]) -> list[dict]:
        schema = meta["tables"]
        q_lower = question.lower()
        normalized_q = self.normalize(question)
        matches = []
        matched_set: set[str] = set()

        for table in schema:
            aliases = self.table_aliases.get(table, [])
            candidates = [table] + aliases
            for candidate in candidates:
                norm_candidate = self.normalize(candidate)
                if norm_candidate and re.search(rf"\b{re.escape(norm_candidate)}\b", normalized_q):
                    matches.append({
                        "table": table,
                        "matched_phrase": norm_candidate,
                        "score": 100,
                    })
                    matched_set.add(table)
                    break

        # Also infer table when an exact DB value (e.g. 'Clothing', 'Mumbai') appears in the question
        for lower_val, _exact_val, table, _col in meta.get("value_index", []):
            if table in matched_set:
                continue
            if re.search(rf"(?<!\w){re.escape(lower_val)}(?!\w)", q_lower):
                matches.append({
                    "table": table,
                    "matched_phrase": lower_val,
                    "score": 95,
                })
                matched_set.add(table)

        return matches

    def match_columns(self, question: str, meta: dict[str, Any], matched_tables: list[dict]) -> list[dict]:
        schema = meta["tables"]
        col_types = meta["column_types"]
        q_lower = question.lower()
        normalized_q = self.normalize(question)
        matches: list[dict] = []
        seen: set[tuple[str, str]] = set()

        def add_match(table: str, column: str, phrase: str, score: int, value: Any = None):
            if (table, column) in seen:
                return
            seen.add((table, column))
            entry = {
                "table": table,
                "column": column,
                "matched_phrase": phrase,
                "score": score,
            }
            if value is not None:
                entry["matched_value"] = value
            matches.append(entry)

        matched_table_names = [item["table"] for item in matched_tables]

        # 1. Exact value matching from live database categorical values (works for ANY text column)
        for lower_val, exact_val, table, col in meta.get("value_index", []):
            if matched_table_names and table not in matched_table_names:
                continue
            if re.search(rf"(?<!\w){re.escape(lower_val)}(?!\w)", q_lower):
                add_match(table, col, lower_val, 98, value=exact_val)

        # 2. Explicit column-name & alias matching
        for table_match in matched_tables:
            table = table_match["table"]
            for column in schema[table]:
                aliases = self.column_aliases.get(column, [])
                for candidate in [column] + aliases:
                    norm_candidate = self.normalize(candidate)
                    if norm_candidate and re.search(rf"(?<!\w){re.escape(norm_candidate)}(?!\w)", normalized_q):
                        add_match(table, column, norm_candidate, 100)
                        break

        # 3. Dynamic location fallback if city exists in matched tables
        if "customers" in matched_table_names and ("customers", "city") not in seen:
            loc = re.search(r"\b(?:from|in|at)\s+([a-z]+)\b", q_lower)
            if loc and loc.group(1) not in ("the", "each", "every", "all", "this", "that"):
                add_match("customers", "city", loc.group(0), 90, value=loc.group(1).title())

        # 4. Dynamic numeric comparison matching across any numeric (non-PK/FK) column in matched tables
        numeric_pattern = (
            r"\b(above|over|greater than|more than|higher than|at least|"
            r"below|under|less than|lower than|at most)\s+"
            r"(\d+(?:\.\d+)?)\b"
        )
        numeric_match = re.search(numeric_pattern, q_lower)
        if numeric_match:
            # Prefer a numeric column already matched by alias, else pick primary numeric column (e.g. amount/price)
            preferred_cols = [
                (t, c)
                for t in matched_table_names
                for c in schema[t]
                if col_types[t].get(c) == "numeric" and c != "id" and not c.endswith("_id")
            ]
            # Order so explicitly mentioned column comes first
            explicit = [(t, c) for (t, c) in preferred_cols if (t, c) in seen]
            targets = explicit or preferred_cols[:1]
            for tbl, col in targets:
                if (tbl, col) not in seen:
                    add_match(tbl, col, numeric_match.group(0), 90)
                else:
                    # Update matched_phrase if already added via alias
                    for m in matches:
                        if m["table"] == tbl and m["column"] == col:
                            m["matched_phrase"] = numeric_match.group(0)

        return matches

    def match(self, question: str) -> dict[str, Any]:
        meta = self.get_schema_metadata()
        table_matches = self.match_tables(question, meta)
        column_matches = self.match_columns(question, meta, table_matches)
        return {
            "question": question,
            "tables": table_matches,
            "columns": column_matches,
        }


if __name__ == "__main__":
    matcher = SchemaMatcher()
    for q in [
        "Customers from Delhi with orders under 7500",
        "Customers who bought Clothing",
        "Top 3 most expensive products",
    ]:
        print(q, "->", matcher.match(q))
