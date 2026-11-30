"""
NL2SQL FastAPI backend — production-hardened API & dashboard server.

Supports:
  - Direct PostgreSQL SELECT / WITH queries (AST-validated & read-only)
  - Local LLM Text-to-SQL via Ollama (dynamic live schema + FK + sample values)
  - Fine-tuned T5-Small fallback
  - Dynamic rule-based BFS join + aggregation QueryPlanner fallback
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import json
import logging
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Literal
import uuid

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.api.security import (
    SlidingWindowRateLimiter,
    TTLCache,
    get_client_ip,
    verify_api_key,
)
from app.database.connection import dispose_database_engine, get_database_engine
from app.generation.sql_generator import SQLGenerator
from app.ml.llm_predictor import SchemaUnsupportedError, get_ollama_predictor
from app.ml.predictor import get_predictor
from app.nlp.processor import NLPProcessor
from app.planning.query_planner import QueryPlanner
from app.validation.sql_validator import SQLValidator

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)

# ── configuration ─────────────────────────────────────────────────────────────
MAX_RESULT_ROWS = int(os.getenv("MAX_RESULT_ROWS", "500"))
DB_STATEMENT_TIMEOUT_MS = int(os.getenv("DB_STATEMENT_TIMEOUT_MS", "5000"))
RATE_LIMIT_REQUESTS = int(os.getenv("RATE_LIMIT_REQUESTS", "60"))
RATE_LIMIT_WINDOW_SECONDS = int(os.getenv("RATE_LIMIT_WINDOW_SECONDS", "60"))
QUERY_CACHE_TTL_SECONDS = int(os.getenv("QUERY_CACHE_TTL_SECONDS", "30"))
_DEFAULT_CORS = "http://localhost:8000,http://127.0.0.1:8000"
ALLOWED_ORIGINS = [
    o.strip()
    for o in os.getenv("CORS_ORIGINS", _DEFAULT_CORS).split(",")
    if o.strip()
]

_rate_limiter = SlidingWindowRateLimiter(
    max_requests=RATE_LIMIT_REQUESTS,
    window_seconds=RATE_LIMIT_WINDOW_SECONDS,
)
_query_cache = TTLCache(max_size=256, ttl_seconds=QUERY_CACHE_TTL_SECONDS)

# ── thread-safe lazy singletons ───────────────────────────────────────────────
_pipeline_lock = threading.Lock()
_nlp: NLPProcessor | None = None
_planner: QueryPlanner | None = None
_generator: SQLGenerator | None = None
_validator: SQLValidator | None = None


def _get_pipeline():
    global _nlp, _planner, _generator, _validator
    if _nlp is None or _planner is None or _generator is None or _validator is None:
        with _pipeline_lock:
            if _nlp is None:
                _nlp = NLPProcessor()
            if _planner is None:
                _planner = QueryPlanner()
            if _generator is None:
                _generator = SQLGenerator()
            if _validator is None:
                _validator = SQLValidator(max_limit=MAX_RESULT_ROWS)
    return _nlp, _planner, _generator, _validator


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logger.info("NL2SQL API starting up (max_rows=%d, timeout_ms=%d)", MAX_RESULT_ROWS, DB_STATEMENT_TIMEOUT_MS)
    yield
    dispose_database_engine()
    logger.info("NL2SQL API shutdown complete; DB pool disposed.")


# ── app & middleware ──────────────────────────────────────────────────────────
app = FastAPI(
    title="NL2SQL Engine",
    description="Natural language and safe SQL query pipeline for PostgreSQL",
    version="2.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-API-Key", "X-Request-ID"],
)

_DASHBOARD_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; "
    "connect-src 'self' http://localhost:* http://127.0.0.1:*; "
    "img-src 'self' data:; "
    "media-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'"
)


@app.middleware("http")
async def security_and_observability_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
    request.state.request_id = request_id
    start = time.perf_counter()

    response = await call_next(request)

    elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Process-Time-Ms"] = str(elapsed_ms)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"

    if request.url.path in ("/", "/landing", "/dashboard"):
        response.headers["Content-Security-Policy"] = _DASHBOARD_CSP
    elif not request.url.path.startswith("/assets/"):
        response.headers["Cache-Control"] = "no-store"

    return response


# ── request / response models ─────────────────────────────────────────────────
class QueryRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)
    mode: Literal["genai", "rule_based", "sql"] = "genai"


class QueryResponse(BaseModel):
    sql: str
    results: list[dict[str, Any]]
    tokens: list[dict[str, Any]]
    tables: list[dict[str, Any]]
    columns: list[dict[str, Any]]
    model_used: str = "Ollama LLM"
    execution_ms: float = 0.0
    cached: bool = False
    truncated: bool = False


# ── helpers ───────────────────────────────────────────────────────────────────
_DIRECT_SQL_RE = re.compile(
    r"^\s*(?:SELECT|WITH|INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|GRANT|COPY)\b",
    re.IGNORECASE,
)


def _looks_like_sql(text_val: str) -> bool:
    return bool(_DIRECT_SQL_RE.match(text_val))


def _load_static_schema() -> dict[str, list[str]]:
    schema_path = Path(__file__).resolve().parents[2] / "schema.json"
    if schema_path.exists():
        raw = json.loads(schema_path.read_text(encoding="utf-8"))
        return {
            table: [col["name"] for col in info["columns"]]
            for table, info in raw.get("tables", {}).items()
        }
    return {}


def _compile_sql(statement, engine) -> str:
    compiled = statement.compile(
        engine,
        compile_kwargs={"render_postcompile": True},
    )
    return str(compiled)


def _execute_readonly(statement, parameters: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], bool]:
    engine = get_database_engine()
    results: list[dict[str, Any]] = []
    truncated = False

    with engine.connect() as conn:
        with conn.begin():
            conn.execute(text("SET LOCAL TRANSACTION READ ONLY"))
            conn.execute(text(f"SET LOCAL statement_timeout = {DB_STATEMENT_TIMEOUT_MS}"))
            result_proxy = (
                conn.execute(statement, parameters)
                if parameters is not None
                else conn.execute(statement)
            )
            cols = list(result_proxy.keys())
            rows = result_proxy.fetchmany(MAX_RESULT_ROWS + 1)
            if len(rows) > MAX_RESULT_ROWS:
                truncated = True
                rows = rows[:MAX_RESULT_ROWS]
            for row in rows:
                results.append(
                    {col: (str(val) if val is not None else None) for col, val in zip(cols, row)}
                )

    return results, truncated


def _enforce_rate_limit(request: Request) -> None:
    client_ip = get_client_ip(request)
    allowed, _remaining, retry_after = _rate_limiter.check(client_ip)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded. Please try again shortly.",
            headers={"Retry-After": str(retry_after)},
        )


# ── routes ────────────────────────────────────────────────────────────────────
@app.get("/")
@app.get("/landing")
def serve_landing():
    landing_path = Path(__file__).resolve().parents[2] / "landing.html"
    if not landing_path.exists():
        raise HTTPException(status_code=404, detail="landing.html not found")
    return FileResponse(landing_path, media_type="text/html")


@app.get("/dashboard")
def serve_dashboard():
    dashboard_path = Path(__file__).resolve().parents[2] / "dashboard.html"
    if not dashboard_path.exists():
        raise HTTPException(status_code=404, detail="dashboard.html not found")
    return FileResponse(dashboard_path, media_type="text/html")


@app.get("/assets/{filename}")
def serve_asset(filename: str):
    assets_dir = (Path(__file__).resolve().parents[2] / "assets").resolve()
    target = (assets_dir / Path(filename).name).resolve()
    if target.parent != assets_dir or not target.is_file():
        raise HTTPException(status_code=404, detail="Asset not found")
    return FileResponse(target)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/health/ready")
def readiness():
    predictor = get_predictor()
    ollama = get_ollama_predictor()
    db_ok = False
    try:
        engine = get_database_engine()
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        db_ok = True
    except Exception as exc:
        logger.warning("Readiness DB check failed: %s", exc)

    payload = {
        "status": "ready" if db_ok else "degraded",
        "database": "connected" if db_ok else "unreachable",
        "ollama_model": ollama.resolve_model(),
        "t5_model_available": predictor.is_trained(),
    }
    if not db_ok:
        return JSONResponse(status_code=503, content=payload)
    return payload


@app.get("/schema", dependencies=[Depends(verify_api_key)])
def get_schema(refresh: bool = Query(default=False)):
    try:
        matcher = _get_pipeline()[1].matcher
        schema = matcher.get_schema(force_refresh=refresh)
        tables = [{"name": table, "columns": columns} for table, columns in schema.items()]
        return {"tables": tables}
    except Exception as exc:
        logger.warning("Live schema unavailable (%s), using static file.", exc)
        static = _load_static_schema()
        tables = [{"name": table, "columns": columns} for table, columns in static.items()]
        return {"tables": tables}


@app.post("/query", response_model=QueryResponse, dependencies=[Depends(verify_api_key)])
def run_query(request: Request, body: QueryRequest):
    _enforce_rate_limit(request)

    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question must not be empty.")

    req_start = time.perf_counter()
    is_direct_sql = body.mode == "sql" or _looks_like_sql(question)
    effective_mode = "sql" if is_direct_sql else body.mode
    cache_key = (question.lower(), effective_mode)

    cached_payload = _query_cache.get(cache_key)
    if cached_payload is not None:
        return QueryResponse(
            **cached_payload,
            execution_ms=round((time.perf_counter() - req_start) * 1000, 2),
            cached=True,
        )

    try:
        nlp, planner, generator, validator = _get_pipeline()

        nlp_result = nlp.process(question)
        tokens = nlp_result.get("tokens", [])

        final_sql = ""
        results: list[dict[str, Any]] = []
        truncated = False
        matched_tables: list[dict[str, Any]] = []
        matched_columns: list[dict[str, Any]] = []
        model_used = "Rule-based Engine"

        # ── Mode 1: Direct SQL execution (AST-validated read-only) ────────────
        if is_direct_sql:
            validation = validator.validate(question)
            if not validation["valid"]:
                raise HTTPException(
                    status_code=422,
                    detail=f"SQL validation failed: {validation['message']}",
                )
            final_sql = validation.get("sql", question)
            results, truncated = _execute_readonly(text(final_sql))
            model_used = "Direct SQL (Validated)"
        else:
            schema_matches = planner.matcher.match(question)
            matched_tables = [
                {
                    "table": m["table"],
                    "matched_phrase": m.get("matched_phrase", ""),
                    "score": m.get("score", 0),
                }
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

            executed = False

            # ── Mode 2a: Local LLM via Ollama (preferred Gen AI engine) ───────
            if body.mode == "genai":
                ollama = get_ollama_predictor()
                if ollama.is_available():
                    try:
                        gen_sql, ollama_model = ollama.generate_sql(question)
                        logger.info("[%s] Ollama (%s) predicted SQL: %s", request.state.request_id, ollama_model, gen_sql)
                        validation = validator.validate(gen_sql)
                        if validation["valid"]:
                            final_sql = validation.get("sql", gen_sql)
                            results, truncated = _execute_readonly(text(final_sql))
                            model_used = f"Ollama ({ollama_model})"
                            executed = True
                        else:
                            logger.warning(
                                "[%s] Ollama SQL failed validation (%s); trying fallback",
                                request.state.request_id,
                                validation["message"],
                            )
                    except SchemaUnsupportedError as exc:
                        raise HTTPException(status_code=422, detail=str(exc))
                    except Exception as exc:
                        logger.warning("[%s] Ollama failed (%s); trying fallback", request.state.request_id, exc)

            # ── Mode 2b: Fine-tuned T5-Small fallback ─────────────────────────
            if body.mode == "genai" and not executed:
                predictor = get_predictor()
                if predictor.is_trained():
                    try:
                        gen_sql = predictor.generate_sql(question)
                        logger.info("[%s] T5-Small predicted SQL: %s", request.state.request_id, gen_sql)
                        validation = validator.validate(gen_sql)
                        if validation["valid"]:
                            final_sql = validation.get("sql", gen_sql)
                            results, truncated = _execute_readonly(text(final_sql))
                            model_used = "Fine-tuned T5-Small"
                            executed = True
                    except Exception as exc:
                        logger.warning("[%s] T5-Small failed (%s); trying rule planner", request.state.request_id, exc)

            # ── Mode 3: Dynamic Rule-based BFS Planner + SQLGenerator ─────────
            if not executed:
                query_plan, _ = planner.build_plan_with_matches(question)
                statement, parameters = generator.build_query(query_plan)
                raw_sql = _compile_sql(statement, generator.engine)

                validation = validator.validate(raw_sql)
                if not validation["valid"]:
                    raise HTTPException(
                        status_code=422,
                        detail=f"SQL validation failed: {validation['message']}",
                    )

                final_sql = validation.get("sql", raw_sql)
                results, truncated = _execute_readonly(statement, parameters)
                model_used = "Rule-based Engine"

        response_data = {
            "sql": final_sql,
            "results": results,
            "tokens": tokens,
            "tables": matched_tables,
            "columns": matched_columns,
            "model_used": model_used,
            "truncated": truncated,
        }
        _query_cache.set(cache_key, response_data)

        return QueryResponse(
            **response_data,
            execution_ms=round((time.perf_counter() - req_start) * 1000, 2),
            cached=False,
        )

    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception:
        req_id = getattr(request.state, "request_id", "unknown")
        logger.exception("[%s] Pipeline error for question %r", req_id, question)
        raise HTTPException(
            status_code=500,
            detail=f"Internal server error (reference: {req_id})",
        )
