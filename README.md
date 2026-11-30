# NL2SQL Engine

A Natural Language to PostgreSQL query engine combining a locally fine-tuned **T5-Small** Generative AI model, a deterministic rule-based SQL planning fallback, AST-level query safety validation, and a standalone web dashboard.

---

## Architecture

```text
User Question
   │
   ├──► NLPProcessor (spaCy `en_core_web_sm`) ──► Tokens, POS tags, NER, Dependencies
   │
   ├──► SchemaMatcher (RapidFuzz + Aliases) ────► Matched Tables & Columns
   │
   ├──► [Primary] GenAISQLPredictor (`t5-small`) ──► Generated SQL
   │         │ (falls back if untrained or validation fails)
   │         ▼
   └──► [Fallback] QueryPlanner + SQLGenerator ───► Parameterized SQLAlchemy Query
                                                          │
                                                          ▼
                                             SQLValidator (`sqlglot` AST)
                                                          │
                                                          ▼
                                             PostgreSQL Execution ──► JSON & Dashboard UI
```

---

## Features

- **Local Gen AI Model (`app/ml/`)**: Fine-tunes `t5-small` (PyTorch + Hugging Face Transformers) on schema-aware English-to-SQL pairs with beam search decoding (`GenAISQLPredictor`).
- **Rule-Based Fallback (`app/matching/`, `app/planning/`, `app/generation/`)**: Fuzzy schema matching with `rapidfuzz`, automatic foreign-key join discovery, filter extraction, and parameterized SQLAlchemy query generation.
- **NLP Analysis (`app/nlp/`)**: Tokenization, lemmatization, POS tagging, dependency parsing, and named-entity recognition via spaCy (`en_core_web_sm`).
- **SQL Safety Validation (`app/validation/`)**: Parses generated SQL with `sqlglot` (Postgres dialect) to enforce single `SELECT` queries only and verify all referenced tables and columns exist in the database schema.
- **Schema Inspection (`app/database/`)**: Connects via SQLAlchemy + `psycopg` and exports live table, column, primary key, foreign key, constraint, and index metadata to `schema.json`.
- **Web Dashboard (`dashboard.html`) & FastAPI Backend (`app/api/main.py`)**: Self-contained dark-themed UI served directly by FastAPI with schema browsing (with offline `schema.json` fallback), syntax-highlighted SQL output, POS-tagged token chips, and live tabular query results.

---

## Project Structure

```text
NL2SQL/
├── .gitignore
├── README.md
└── nl2sql-engine/
    ├── app/
    │   ├── __init__.py
    │   ├── api/
    │   │   ├── __init__.py
    │   │   └── main.py              # FastAPI server & dashboard routes
    │   ├── database/
    │   │   ├── __init__.py
    │   │   ├── connection.py        # PostgreSQL SQLAlchemy engine loader
    │   │   └── inspector.py         # Live schema inspector -> schema.json
    │   ├── generation/
    │   │   ├── __init__.py
    │   │   └── sql_generator.py     # Parameterized SQLAlchemy query builder
    │   ├── matching/
    │   │   ├── __init__.py
    │   │   └── schema_matcher.py    # Fuzzy + rule-based schema matcher
    │   ├── ml/
    │   │   ├── __init__.py
    │   │   ├── dataset.py           # Schema prompt & training query pairs
    │   │   ├── predictor.py         # T5-Small inference wrapper
    │   │   └── trainer.py           # PyTorch training & checkpoint script
    │   ├── nlp/
    │   │   ├── __init__.py
    │   │   └── processor.py         # spaCy NLP processor
    │   ├── planning/
    │   │   ├── __init__.py
    │   │   └── query_planner.py     # Intermediate representation & FK join planner
    │   └── validation/
    │       ├── __init__.py
    │       └── sql_validator.py     # sqlglot SQL & schema validator
    ├── dashboard.html               # Standalone web dashboard UI
    ├── schema.json                  # Exported database schema metadata
    ├── requirements.txt             # Pinned Python dependencies
    └── .env.example                 # Database environment template
```

---

## Database Schema

The default schema (`schema.json`) targets a PostgreSQL `public` schema with three tables:

| Table | Columns | Relationships |
|---|---|---|
| `customers` | `id`, `name`, `city` | Primary key: `id` |
| `products` | `id`, `name`, `category`, `price` | Primary key: `id` |
| `orders` | `id`, `customer_id`, `product_id`, `amount`, `order_date` | FKs: `customer_id -> customers.id`, `product_id -> products.id` |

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

### 3. Configure PostgreSQL environment variables

Create `.env` inside `nl2sql-engine/` based on `.env.example`:

```powershell
copy .env.example .env
```

```env
DB_USER=postgres
DB_PASSWORD=your_password
DB_HOST=localhost
DB_PORT=5432
DB_NAME=nl2sql_db
```

### 4. Train the Gen AI model

Train the local `t5-small` model (saves checkpoints to `nl2sql-engine/models/t5_nl2sql/`):

```powershell
python -m app.ml.trainer
```

You can also pass a custom epoch count as an argument:

```powershell
python -m app.ml.trainer 14
```

### 5. Run the API server & Web Dashboard

```powershell
uvicorn app.api.main:app --reload --host 0.0.0.0 --port 8000
```

Open **[http://localhost:8000](http://localhost:8000)** (or **[http://localhost:8000/dashboard](http://localhost:8000/dashboard)**) in your browser.  
Interactive API docs are available at **[http://localhost:8000/docs](http://localhost:8000/docs)**.

---

## API Reference

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/` or `/dashboard` | Serves `dashboard.html` |
| `GET` | `/health` | Health check (`{"status": "ok"}`) |
| `GET` | `/schema` | Returns live PostgreSQL schema (falls back to `schema.json` if DB is unreachable) |
| `POST` | `/query` | Translates a natural language question into validated SQL and executes it |

### Example `POST /query` Request

```json
{
  "question": "Show all customers from Mumbai",
  "mode": "genai"
}
```

Set `"mode": "rule_based"` to force the deterministic `QueryPlanner` + `SQLGenerator` pipeline instead of the fine-tuned `t5-small` model.

### Example `POST /query` Response Fields

- `sql`: Validated PostgreSQL query string
- `results`: Array of executed result rows as column-value maps
- `tokens`: spaCy token breakdown (`text`, `lemma`, `pos`, `tag`, `is_stop`)
- `tables`: Matched schema tables and match scores
- `columns`: Matched schema columns and match scores
- `model_used`: `"Fine-tuned Gen AI (T5-Small)"` or `"Rule-based Engine"`

---

## Running Individual Pipeline Modules

All modules can be run standalone from `nl2sql-engine/`:

```powershell
python -m app.database.inspector      # Inspect PostgreSQL & save schema.json
python -m app.nlp.processor           # Test spaCy tokenization, NER & dependencies
python -m app.matching.schema_matcher # Test fuzzy schema matching
python -m app.planning.query_planner  # Test intermediate query plan + FK joins
python -m app.generation.sql_generator# Test SQLAlchemy query building
python -m app.validation.sql_validator# Test sqlglot SQL validation
python -m app.ml.predictor            # Test trained T5-Small SQL predictions
```
