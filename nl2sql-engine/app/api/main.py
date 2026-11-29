"""
NL2SQL FastAPI backend.

Endpoints:
  POST /query   – run the full NLP → match → plan → generate → validate → execute pipeline
  GET  /schema  – return the DB schema (tables and columns)
  GET  /health  – liveness check
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import text

# ── pipeline imports ──────────────────────────────────────────────────────────
from app.nlp.processor import NLPProcessor
from app.matching.schema_matcher import SchemaMatcher
from app.planning.query_planner import QueryPlanner
from app.generation.sql_generator import SQLGenerator
from app.validation.sql_validator import SQLValidator
from app.database.connection import get_database_engine
from app.ml.predictor import get_predictor

logger = logging.getLogger(__name__)

# ── app ───────────────────────────────────────────────────────────────────────
app = FastAPI(
    title="NL2SQL Engine",
    description="Natural language to SQL query pipeline",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── lazy singletons (initialised on first request, not at import time) ────────
_nlp: NLPProcessor | None = None
_planner: QueryPlanner | None = None
_generator: SQLGenerator | None = None
_validator: SQLValidator | None = None


def _get_pipeline():
    global _nlp, _planner, _generator, _validator
    if _nlp is None:
        _nlp = NLPProcessor()
    if _planner is None:
        _planner = QueryPlanner()
    if _generator is None:
        _generator = SQLGenerator()
    if _validator is None:
        _validator = SQLValidator()
    return _nlp, _planner, _generator, _validator


# ── request / response models ─────────────────────────────────────────────────
class QueryRequest(BaseModel):
    question: str
    mode: str = "genai"  # "genai" (trained model) or "rule_based"


class QueryResponse(BaseModel):
    sql: str
    results: list[dict[str, Any]]
    tokens: list[dict[str, Any]]
    tables: list[dict[str, Any]]
    columns: list[dict[str, Any]]
    model_used: str = "Gen AI (T5-Small)"


# ── helpers ───────────────────────────────────────────────────────────────────
def _load_static_schema() -> dict:
    """
    Fall back to the checked-in schema.json when the DB is unreachable.
    Returns a dict keyed by table name with a list of column names.
    """
    schema_path = Path(__file__).resolve().parents[2] / "schema.json"
    if schema_path.exists():
        raw = json.loads(schema_path.read_text(encoding="utf-8"))
        return {
            table: [col["name"] for col in info["columns"]]
            for table, info in raw.get("tables", {}).items()
        }
    return {}


def _compile_sql(statement, engine) -> str:
    """Return the rendered SQL string from a SQLAlchemy statement."""
    compiled = statement.compile(
        engine,
        compile_kwargs={"render_postcompile": True},
    )
    return str(compiled)


# ── routes ────────────────────────────────────────────────────────────────────
@app.get("/")
@app.get("/dashboard")
def serve_dashboard():
    dashboard_path = Path(__file__).resolve().parents[2] / "dashboard.html"
    if not dashboard_path.exists():
        raise HTTPException(status_code=404, detail="dashboard.html not found")
    return FileResponse(dashboard_path, media_type="text/html")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/schema")
def get_schema():
    """Return the live DB schema, falling back to schema.json on error."""
    try:
        matcher = SchemaMatcher()
        schema = matcher.get_schema()
        matcher.engine.dispose()
        # Reshape to {tables: [{name, columns: [str]}]}
        tables = [
            {"name": table, "columns": columns}
            for table, columns in schema.items()
        ]
        return {"tables": tables}
    except Exception as exc:
        logger.warning("Live schema unavailable (%s), using static file.", exc)
        static = _load_static_schema()
        tables = [
            {"name": table, "columns": columns}
            for table, columns in static.items()
        ]
        return {"tables": tables}


@app.post("/query", response_model=QueryResponse)
def run_query(body: QueryRequest):
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question must not be empty.")

    try:
        nlp, planner, generator, validator = _get_pipeline()

        # 1. NLP processing
        nlp_result = nlp.process(question)
        tokens = nlp_result.get("tokens", [])

        # Schema matching
        schema_matches = planner.matcher.match(question)
        matched_tables = [
            {"table": m["table"], "matched_phrase": m.get("matched_phrase", ""), "score": m.get("score", 0)}
            for m in schema_matches.get("tables", [])
        ]
        matched_columns = [
            {
                "table": m["table"],
                "column": m["column"],
                "matched_phrase": m.get("matched_phrase", ""),
                "score": m.get("score", 0),
            }
            for m in schema_matches.get("columns", [])
        ]

        final_sql = ""
        results: list[dict[str, Any]] = []
        model_used = "Rule-based Engine"

        # Try Gen AI model if requested
        predictor = get_predictor()
        use_genai = body.mode == "genai" and predictor.is_trained()

        if use_genai:
            try:
                gen_sql = predictor.generate_sql(question)
                logger.info("Gen AI predicted SQL: %s", gen_sql)
                validation = validator.validate(gen_sql)

                if validation["valid"]:
                    final_sql = validation.get("sql", gen_sql)
                    engine = get_database_engine()
                    try:
                        with engine.connect() as conn:
                            result_proxy = conn.execute(text(final_sql))
                            cols = list(result_proxy.keys())
                            for row in result_proxy:
                                results.append(
                                    {col: (str(val) if val is not None else None) for col, val in zip(cols, row)}
                                )
                        model_used = "Fine-tuned Gen AI (T5-Small)"
                    finally:
                        engine.dispose()
                else:
                    logger.warning("Gen AI SQL failed validation (%s), falling back to rule planner", validation["message"])
                    use_genai = False
            except Exception as exc:
                logger.warning("Gen AI generation failed (%s), falling back to rule planner", exc)
                use_genai = False

        # Fallback to rule-based planner if Gen AI was not used or failed
        if not use_genai:
            query_plan = planner.build_plan(question)
            statement, parameters = generator.build_query(query_plan)
            raw_sql = _compile_sql(statement, generator.engine)

            validation = validator.validate(raw_sql)
            if not validation["valid"]:
                raise HTTPException(
                    status_code=422,
                    detail=f"SQL validation failed: {validation['message']}",
                )

            final_sql = validation.get("sql", raw_sql)

            engine = get_database_engine()
            try:
                with engine.connect() as conn:
                    result_proxy = conn.execute(statement, parameters)
                    cols = list(result_proxy.keys())
                    for row in result_proxy:
                        results.append(
                            {col: (str(val) if val is not None else None) for col, val in zip(cols, row)}
                        )
            finally:
                engine.dispose()
            model_used = "Rule-based Engine"

        return QueryResponse(
            sql=final_sql,
            results=results,
            tokens=tokens,
            tables=matched_tables,
            columns=matched_columns,
            model_used=model_used,
        )

    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:
        logger.exception("Pipeline error for question %r", question)
        raise HTTPException(status_code=500, detail=str(exc))
