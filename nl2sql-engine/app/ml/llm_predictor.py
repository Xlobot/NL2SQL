"""
Local & Cloud LLM Text-to-SQL generator.
Uses Ollama (e.g. qwen2.5-coder:1.5b) with dynamic live PostgreSQL schema,
foreign-key relationships, and categorical value hints.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from typing import Any, Optional

import requests
from sqlalchemy import inspect, text

from app.database.connection import get_database_engine

logger = logging.getLogger(__name__)


class SchemaUnsupportedError(ValueError):
    """Raised when the LLM detects the question references tables/columns not in the schema."""


class OllamaSQLPredictor:
    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout_seconds: float = 45.0,
        schema_ttl: int = 60,
    ):
        self.base_url = (base_url or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")).rstrip("/")
        self.preferred_model = model or os.getenv("OLLAMA_MODEL", "qwen2.5-coder:1.5b")
        self.timeout_seconds = float(os.getenv("OLLAMA_TIMEOUT_SECONDS", str(timeout_seconds)))
        self.schema_ttl = schema_ttl
        self._lock = threading.Lock()
        self._cached_schema_prompt: str = ""
        self._schema_cached_at: float = 0.0
        self._resolved_model: Optional[str] = None
        self._model_checked_at: float = 0.0

    def resolve_model(self) -> Optional[str]:
        """Check Ollama availability and pick preferred model (or first installed model)."""
        now = time.monotonic()
        if self._resolved_model is not None and (now - self._model_checked_at) < 30:
            return self._resolved_model

        try:
            resp = requests.get(f"{self.base_url}/api/tags", timeout=1.5)
            if not resp.ok:
                return None
            models = [m.get("name", "") for m in resp.json().get("models", []) if m.get("name")]
            if not models:
                return None

            chosen = None
            if self.preferred_model in models:
                chosen = self.preferred_model
            else:
                # Prefer coder / smaller quantized models if preferred isn't exact match
                for candidate in models:
                    if "qwen2.5-coder:1.5b" in candidate or "sql" in candidate.lower():
                        chosen = candidate
                        break
                if chosen is None:
                    for candidate in models:
                        if "coder" in candidate.lower():
                            chosen = candidate
                            break
                if chosen is None:
                    chosen = models[0]

            self._resolved_model = chosen
            self._model_checked_at = now
            return chosen
        except Exception:
            return None

    def is_available(self) -> bool:
        return self.resolve_model() is not None

    def get_live_schema_prompt(self, force_refresh: bool = False) -> str:
        """Build rich DDL-style schema description with FKs and sample categorical values."""
        now = time.monotonic()
        if (
            not force_refresh
            and self._cached_schema_prompt
            and (now - self._schema_cached_at) < self.schema_ttl
        ):
            return self._cached_schema_prompt

        with self._lock:
            now = time.monotonic()
            if (
                not force_refresh
                and self._cached_schema_prompt
                and (now - self._schema_cached_at) < self.schema_ttl
            ):
                return self._cached_schema_prompt

            engine = get_database_engine()
            insp = inspect(engine)
            tables = sorted(insp.get_table_names(schema="public"))

            lines = ["PostgreSQL public schema:"]
            with engine.connect() as conn:
                for table in tables:
                    cols = insp.get_columns(table, schema="public")
                    pk = set(insp.get_pk_constraint(table, schema="public").get("constrained_columns") or [])
                    fks = insp.get_foreign_keys(table, schema="public")
                    fk_map: dict[str, str] = {}
                    for fk in fks:
                        for lc, rc in zip(fk.get("constrained_columns", []), fk.get("referred_columns", [])):
                            fk_map[lc] = f"{fk['referred_table']}.{rc}"

                    col_parts = []
                    sample_notes = []
                    for col in cols:
                        cname = col["name"]
                        ctype = str(col["type"]).split("(")[0].upper()
                        tags = []
                        if cname in pk:
                            tags.append("PK")
                        if cname in fk_map:
                            tags.append(f"FK->{fk_map[cname]}")
                        tag_str = f" {' '.join(tags)}" if tags else ""
                        col_parts.append(f"{cname} {ctype}{tag_str}")

                        if any(t in ctype for t in ("CHAR", "TEXT", "VARCHAR")) and cname != "name":
                            try:
                                rows = conn.execute(
                                    text(f'SELECT DISTINCT "{cname}" FROM public."{table}" WHERE "{cname}" IS NOT NULL LIMIT 8')
                                ).fetchall()
                                vals = [repr(str(r[0])) for r in rows if r[0] is not None]
                                if vals:
                                    sample_notes.append(f"{cname} values: [{', '.join(vals)}]")
                            except Exception:
                                pass

                    lines.append(f"- {table}({', '.join(col_parts)})")
                    for note in sample_notes:
                        lines.append(f"    {note}")

            prompt = "\n".join(lines)
            self._cached_schema_prompt = prompt
            self._schema_cached_at = now
            return prompt

    @staticmethod
    def _clean_sql_output(raw: str) -> str:
        text_out = raw.strip()
        # Strip markdown ```sql ... ``` fences if present
        fence_match = re.search(r"```(?:sql|postgresql)?\s*(.*?)\s*```", text_out, flags=re.IGNORECASE | re.DOTALL)
        if fence_match:
            text_out = fence_match.group(1).strip()

        # Check explicit unsupported signal
        if text_out.upper().startswith("UNSUPPORTED:"):
            raise SchemaUnsupportedError(text_out.split(":", 1)[1].strip() or "Question references columns or tables not present in the database schema.")

        # Strip leading labels like "SQL:"
        text_out = re.sub(r"^(?:sql|query)\s*:\s*", "", text_out, flags=re.IGNORECASE).strip()

        # Keep first statement up to semicolon if extra explanation leaked after
        if ";" in text_out:
            text_out = text_out.split(";", 1)[0].strip() + ";"
        elif text_out:
            text_out += ";"

        return text_out

    def generate_sql(self, question: str) -> tuple[str, str]:
        """Generate PostgreSQL SELECT query via Ollama. Returns (sql, model_name)."""
        model_name = self.resolve_model()
        if not model_name:
            raise RuntimeError("Ollama service is not available.")

        schema_prompt = self.get_live_schema_prompt()
        system_prompt = (
            "You are a precise PostgreSQL NL2SQL translator.\n"
            "Convert the user's question into ONE valid, read-only PostgreSQL SELECT query.\n"
            "Rules:\n"
            "1. Output ONLY the raw SQL query with no markdown fences and no commentary.\n"
            "2. Use ONLY tables and columns defined in the schema below.\n"
            "3. When joining tables, use the exact foreign key relationships listed.\n"
            "4. Use ILIKE for partial text matching when appropriate, and explicit table aliases when joining.\n"
            "5. If the question asks for a column, attribute, or entity that does not exist in the schema "
            "(for example salary, age, email, phone, employees), output ONLY:\n"
            "   UNSUPPORTED: <explain which requested field is missing from the schema>\n\n"
            f"{schema_prompt}"
        )

        num_gpu = int(os.getenv("OLLAMA_NUM_GPU", "0"))
        resp = requests.post(
            f"{self.base_url}/api/chat",
            json={
                "model": model_name,
                "stream": False,
                "keep_alive": "30m",
                "options": {
                    "temperature": 0.0,
                    "num_gpu": num_gpu,
                    "num_ctx": 1024,
                    "num_predict": 140,
                },
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": question.strip()},
                ],
            },
            timeout=self.timeout_seconds,
        )
        resp.raise_for_status()
        payload = resp.json()
        raw_content = payload.get("message", {}).get("content", "")
        if not raw_content:
            raise RuntimeError(f"Empty response from Ollama: {payload}")

        sql = self._clean_sql_output(raw_content)
        return sql, model_name


_ollama_predictor: Optional[OllamaSQLPredictor] = None
_ollama_lock = threading.Lock()


def get_ollama_predictor() -> OllamaSQLPredictor:
    global _ollama_predictor
    if _ollama_predictor is None:
        with _ollama_lock:
            if _ollama_predictor is None:
                _ollama_predictor = OllamaSQLPredictor()
    return _ollama_predictor
