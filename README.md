# NL2SQL Engine

Production-hardened **Natural Language & Direct SQL to PostgreSQL** engine combining a local LLM (**Ollama `qwen2.5-coder:1.5b`**) with schema-aware live prompting, a locally fine-tuned **T5-Small** fallback, a dynamic **BFS multi-table rule-based planner**, strict **AST SQL safety validation**, and a standalone web landing page + dashboard.

---

## Demo & Screenshots

### Product Walkthrough Video
- **[Watch Demo Recording (`demo.mp4`)](nl2sql-engine/assets/demo.mp4)** — Live Chrome walkthrough showing the landing page live preview, pipeline & security overview, schema explorer, **Gen AI** multi-table join via Ollama, **Rule-based Engine** `SUM`/`GROUP BY` aggregation, and **Direct SQL** read-only validation.

### Landing Page & Architecture Overview
| Hero & Live SQL Preview (`/`)| Pipeline & Security Architecture (`/#pipeline`) |
|---|---|
| ![Landing Page Hero & Live SQL Preview](nl2sql-engine/assets/landing_hero.png) | ![Pipeline & Security Architecture](nl2sql-engine/assets/landing_architecture.png) |

### Interactive Dashboard (`/dashboard`)
**Gen AI Mode (`Ollama qwen2.5-coder:1.5b`) — Dynamic 3-Table Join (`Customers who bought Clothing`)**
![Dashboard Gen AI Mode](nl2sql-engine/assets/dashboard_live.png)

| Rule-Based Engine (`SUM` + `GROUP BY` + BFS Join) | Direct SQL Mode (AST-Validated Read-Only) |
|---|---|
| ![Dashboard Rule-based Mode](nl2sql-engine/assets/dashboard_rule_based.png) | ![Dashboard Direct SQL Mode](nl2sql-engine/assets/dashboard_sql_mode.png) |

---

## Architecture

```text
User Input (Plain English or Direct SELECT SQL)
   │
   ├──► Security Middleware (`app/api/main.py`, `app/api/security.py`)
   │      ├── X-Request-ID, CSP, Security Headers, Optional X-API-Key
   │      └── Sliding-Window Rate Limiter (60 req/60s) + Bounded TTL Cache (30s)
   │
   ├──► NLPProcessor (`app/nlp/processor.py`) ──► spaCy Tokens, POS Tags, NER
   │
   ├──► Mode Selection (`mode`: "genai" | "rule_based" | "sql")
   │      ├── [Direct SQL]   ──► AST Validation (`sqlglot`)
   │      ├── [Gen AI 1st]   ──► Ollama (`qwen2.5-coder:1.5b`) w/ Live Schema, FKs & Sample Values
   │      ├── [Gen AI 2nd]   ──► Fine-tuned `t5-small` Checkpoint (`app/ml/predictor.py`)
   │      └── [Fallback/Rule]──► SchemaMatcher (`RapidFuzz`) + BFS QueryPlanner + SQLGenerator
   │
   ├──► SQLValidator (`app/validation/sql_validator.py`)
   │      └── `sqlglot` Postgres AST Gatekeeper (SELECT-only, Blocks Mutating CTEs/pg_sleep, Caps LIMIT 500)
   │
   └──► PostgreSQL Pool (`app/database/connection.py`)
          └── `SET LOCAL TRANSACTION READ ONLY` + `SET LOCAL statement_timeout = 5000`
```

---

## Key Features

- **Multi-Engine SQL Translation (`app/ml/`, `app/planning/`)**:
  - **Local LLM (`app/ml/llm_predictor.py`)**: Integrates with local Ollama (`qwen2.5-coder:1.5b`) using dynamically inspected tables, columns, foreign-key relationships, and live categorical sample values.
  - **Fine-Tuned Seq2Seq Fallback (`app/ml/trainer.py`, `predictor.py`)**: Fine-tunes `t5-small` (PyTorch + Hugging Face Transformers) with custom operator tokens (`<`, `<=`, `<>`) and beam search decoding.
  - **Dynamic Rule-Based Engine (`app/matching/`, `app/planning/`, `app/generation/`)**: Fuzzy schema + live value matching via `RapidFuzz`, shortest-path BFS foreign-key join discovery, `SUM`/`COUNT`/`AVG` aggregations with `GROUP BY`/`ORDER BY`/`LIMIT`, and `422` validation errors for unsupported concepts.
  - **Direct SQL Mode**: Lets users run ad-hoc `SELECT` / `WITH` SQL queries through the same AST security validator and read-only execution sandbox.
- **Production Security & Scalability (`app/api/security.py`, `sql_validator.py`, `connection.py`)**:
  - `sqlglot` AST verification rejects multi-statement queries, writes/DDL, mutating CTEs, system schemas (`pg_catalog`, `information_schema`), and dangerous PostgreSQL functions (`pg_sleep`, `pg_read_file`, `dblink`, etc.), while capping result rows (`MAX_RESULT_ROWS=500`).
  - Thread-safe SQLAlchemy + `psycopg` connection pool (`DB_POOL_SIZE=10`, `DB_MAX_OVERFLOW=20`, `pool_pre_ping=True`) executing inside `READ ONLY` transactions with `statement_timeout`.
  - Per-IP sliding-window rate limiting, bounded LRU TTL caching, optional constant-time `X-API-Key` enforcement, strict Content Security Policy (CSP), and request correlation IDs.
- **Standalone UI (`landing.html`, `dashboard.html`)**: Zero-build dark UI with offline inline SVG icons, XSS-safe rendering, collapsible live PostgreSQL schema sidebar, syntax-highlighted SQL output, spaCy POS chips, and fuzzy schema match scores.
- **Database Seeding & Tests (`app/database/seed.py`, `tests/test_production.py`)**: Idempotent PostgreSQL seeder (`10` customers, `10` products, `15` orders) and automated `unittest` suite covering AST safety, auth, rate limiting, CSP, caching, direct SQL, and end-to-end execution.

---

## Project Structure

```text
NL2SQL/
├── .gitignore
├── README.md
└── nl2sql-engine/
    ├── app/
    │   ├── api/
    │   │   ├── main.py              # FastAPI server, middleware & routes
    │   │   └── security.py          # Rate limiter, TTL cache, API key auth
    │   ├── database/
    │   │   ├── connection.py        # Pooled PostgreSQL SQLAlchemy engine
    │   │   ├── inspector.py         # Live schema inspector -> schema.json
    │   │   └── seed.py              # Idempotent PostgreSQL sample data seeder
    │   ├── generation/
    │   │   └── sql_generator.py     # Parameterized SQLAlchemy query builder
    │   ├── matching/
    │   │   └── schema_matcher.py    # Fuzzy schema & live categorical matcher
    │   ├── ml/
    │   │   ├── dataset.py           # Schema-aware T5 training query pairs
    │   │   ├── llm_predictor.py     # Local Ollama Text-to-SQL integration
    │   │   ├── predictor.py         # T5-Small beam-search inference wrapper
    │   │   └── trainer.py           # PyTorch T5-Small fine-tuning script
    │   ├── nlp/
    │   │   └── processor.py         # spaCy tokenizer, POS tagger & NER
    │   ├── planning/
    │   │   └── query_planner.py     # Dynamic BFS join & aggregation planner
    │   └── validation/
    │       └── sql_validator.py     # sqlglot Postgres AST safety validator
    ├── assets/
    │   ├── demo.mp4                 # Recorded product demo walkthrough
    │   ├── hero-scene.jpg           # Landing page studio hero artwork
    │   ├── landing_hero.png         # Landing page screenshot
    │   ├── landing_architecture.png # Pipeline & security screenshot
    │   ├── dashboard_live.png       # Dashboard Gen AI mode screenshot
    │   ├── dashboard_rule_based.png # Dashboard Rule-based mode screenshot
    │   └── dashboard_sql_mode.png   # Dashboard Direct SQL mode screenshot
    ├── tests/
    │   └── test_production.py       # Unit & integration test suite
    ├── landing.html                 # Overview landing page UI (`/`)
    ├── dashboard.html               # Interactive NL2SQL & SQL workspace (`/dashboard`)
    ├── schema.json                  # Exported database schema fallback
    ├── requirements.txt             # Pinned Python dependencies
    └── .env.example                 # Environment & security config template
```

---

## Database Schema

The default schema (`public`) uses three relational PostgreSQL tables (populated via `python -m app.database.seed`):

| Table | Columns | Relationships & Seeded Rows |
|---|---|---|
| `customers` | `id`, `name`, `city` | Primary key: `id` (`10` seeded rows) |
| `products` | `id`, `name`, `category`, `price` | Primary key: `id` (`10` seeded rows) |
| `orders` | `id`, `customer_id`, `product_id`, `amount`, `order_date` | FKs: `customer_id -> customers.id`, `product_id -> products.id` (`15` seeded rows) |

---

## Getting Started

### 1. Create and activate a virtual environment

```powershell
cd nl2sql-engine
python -m venv venv
venv\Scripts\Activate.ps1
```

### 2. Install dependencies

```powershell
pip install -r requirements.txt
```

### 3. Configure environment variables

Copy `.env.example` to `.env` inside `nl2sql-engine/` and update your PostgreSQL credentials:

```powershell
copy .env.example .env
```

Key settings in `.env.example`:
- **Database & Pool**: `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_STATEMENT_TIMEOUT_MS`, `MAX_RESULT_ROWS`
- **API Hardening**: `CORS_ORIGINS`, `RATE_LIMIT_REQUESTS`, `RATE_LIMIT_WINDOW_SECONDS`, `QUERY_CACHE_TTL_SECONDS`, `API_KEY` *(optional)*, `TRUST_PROXY`
- **Local LLM (Ollama)**: `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `OLLAMA_NUM_GPU`, `OLLAMA_TIMEOUT_SECONDS`

### 4. Seed sample PostgreSQL data

```powershell
python -m app.database.seed
```

*(Optional)* Export updated schema metadata to `schema.json`:

```powershell
python -m app.database.inspector
```

### 5. Set up local Gen AI models *(Optional)*

- **Ollama (Primary Gen AI)**: Install [Ollama](https://ollama.com/) and pull the configured coding model:
  ```powershell
  ollama pull qwen2.5-coder:1.5b
  ```
- **Fine-Tuned T5-Small (Fallback Gen AI)** *(writes checkpoint to `nl2sql-engine/models/t5_nl2sql/`)*:
  ```powershell
  python -m app.ml.trainer 16
  ```
*(If neither local model is running, `POST /query` automatically uses the deterministic Rule-based Engine.)*

### 6. Run the API server & Web UI

```powershell
uvicorn app.api.main:app --reload --host 0.0.0.0 --port 8000
```

- Landing Page: **[http://localhost:8000](http://localhost:8000)**
- Interactive Dashboard: **[http://localhost:8000/dashboard](http://localhost:8000/dashboard)**
- Swagger API Docs: **[http://localhost:8000/docs](http://localhost:8000/docs)**

---

## API Reference

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/` or `/landing` | Serves `landing.html` |
| `GET` | `/dashboard` | Serves `dashboard.html` |
| `GET` | `/assets/{filename}` | Serves local UI/demo assets safely |
| `GET` | `/health` | Liveness probe (`{"status": "ok"}`) |
| `GET` | `/health/ready` | Readiness check verifying PostgreSQL, Ollama, and `t5-small` status |
| `GET` | `/schema` | Returns live PostgreSQL schema (with `schema.json` fallback) |
| `POST` | `/query` | Executes NL2SQL (`genai` / `rule_based`) or AST-validated `sql` queries |

### Example `POST /query` Request

```json
{
  "question": "Customers who bought Clothing",
  "mode": "genai"
}
```

Available modes: `"genai"` (Ollama -> T5-Small -> Rule-based fallback), `"rule_based"`, or `"sql"` (direct AST-validated read-only PostgreSQL `SELECT`/`WITH`).

### Running Tests

```powershell
cd nl2sql-engine
python -m unittest discover -s tests -v
```
